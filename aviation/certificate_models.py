"""
Certificate lifecycle (Phase 3, Sprint 16 — Part III §3.4, stories S7 / I7 / A7).

The blueprint's strictest module: a certificate is not a file you attach to a
student, it is a six-stage workflow that a regulator can be asked to defend
stage by stage. The model here is deliberately boring — a run, its stage
history, the examiner's result, and the released artefact — because the
guarantee that matters is that **nothing skips a stage and nobody can move a
stage they do not own**.

- :class:`CertificateTemplate` — the branded body, with ``{{field}}``
  placeholders and the branding (colours, logo, seal, background, font).
  Scoped to a course, a training program, a regulatory authority, or the
  institution as a whole, so one school can issue an EASA-form certificate and
  a CAA-form certificate from the same run.
- :class:`CertificateRun` — one student's walk through the six stages for one
  attempt. ``attempt`` exists because a failed run is not deleted: the next
  attempt is a *new run* and the old one stays on the record.
- :class:`ExaminerResult` — the examiner's verdict for an attempt. One per
  run, so a result cannot be quietly rewritten.
- :class:`CertificateStageEvent` — one row per transition. Append-only: there
  is no update path in the service layer, and the table is what "immutable
  audit trail" means concretely here.
- :class:`Certificate` — the released artefact: a public certificate number, a
  QR verification code, the rendered PDF and DOCX, and a detached signature.

Why a run links :class:`~academic.models.enrollment.Enrollment` rather than a
student and a course separately: the enrollment is what already proves this
student took this course with this instructor, and re-deriving it here would
be a second, weaker claim about the same fact.
"""

from __future__ import annotations

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from core.constants import DEFAULT_PASS_MARK


class CertificateTemplate(models.Model):
    """
    A branded certificate body.

    ``body_template`` is plain text with ``{{placeholder}}`` tokens; the
    renderer resolves them against the released run. Keeping the body as text
    (rather than a stored HTML blob) is what lets the same template render to
    both PDF and Word without an intermediate format nobody can audit.
    """

    SCOPE_COURSE = "course"
    SCOPE_PROGRAM = "program"
    SCOPE_AUTHORITY = "authority"
    SCOPE_TENANT = "tenant"
    SCOPE_CHOICES = [
        (SCOPE_COURSE, "Course"),
        (SCOPE_PROGRAM, "Training program"),
        (SCOPE_AUTHORITY, "Regulatory authority"),
        (SCOPE_TENANT, "Institution default"),
    ]

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="certificate_templates",
    )
    course = models.ForeignKey(
        "academic.Course",
        on_delete=models.CASCADE,
        related_name="certificate_templates",
        null=True,
        blank=True,
        help_text="Required when scope is 'course'.",
    )
    name = models.CharField(max_length=120)
    scope = models.CharField(
        max_length=20,
        choices=SCOPE_CHOICES,
        default=SCOPE_COURSE,
    )
    authority = models.CharField(
        max_length=12,
        blank=True,
        help_text="e.g. 'easa'. Required when scope is 'authority'.",
    )

    body_template = models.TextField(
        default=(
            "This is to certify that\n\n{{student_name}}\n\n"
            "has satisfied the requirements of {{course_name}}\n"
            "and is awarded the {{qualification}}.\n\n"
            "Score {{score}} · Examiner {{examiner}} · {{issued_date}}"
        ),
        help_text="Free text with {{field}} placeholders.",
    )

    # Branding — every one optional, so an unbranded template is valid.
    primary_color = models.CharField(max_length=9, default="#1e3a8a")
    accent_color = models.CharField(max_length=9, default="#b8860b")
    background_color = models.CharField(max_length=9, default="#ffffff")
    font_family = models.CharField(max_length=60, default="Helvetica")
    logo = models.ImageField(upload_to="certificates/logo/", null=True, blank=True)
    seal = models.ImageField(upload_to="certificates/seal/", null=True, blank=True)

    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificate_templates_created",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["institution", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "name"],
                name="cert_template_name_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_scope_display()})"


class CertificateRun(models.Model):
    """
    One attempt at a certificate, walking the six stages in order.

    The stage is the single source of truth for *where this run is*; there is
    no second boolean per stage, because two answers to one question is how a
    workflow starts letting people skip.
    """

    STAGE_COMPLETION = "course_completion"
    STAGE_EXAMINER = "examiner_assessment"
    STAGE_VERIFICATION = "pass_mark_verification"
    STAGE_APPROVAL = "admin_approval"
    STAGE_GENERATION = "certificate_generation"
    STAGE_RELEASE = "student_release"
    STAGE_CHOICES = [
        (STAGE_COMPLETION, "Course Completion"),
        (STAGE_EXAMINER, "Examiner Assessment"),
        (STAGE_VERIFICATION, "Pass Mark Verification"),
        (STAGE_APPROVAL, "Admin Approval"),
        (STAGE_GENERATION, "Certificate Generation"),
        (STAGE_RELEASE, "Student Dashboard Release"),
    ]
    #: The order is the rule. `services.certificates` walks this list; nothing
    #: else may move a run.
    STAGE_ORDER = [
        STAGE_COMPLETION,
        STAGE_EXAMINER,
        STAGE_VERIFICATION,
        STAGE_APPROVAL,
        STAGE_GENERATION,
        STAGE_RELEASE,
    ]

    STATE_IN_PROGRESS = "in_progress"
    STATE_BLOCKED = "blocked"
    STATE_COMPLETED = "completed"
    STATE_CANCELLED = "cancelled"
    STATE_CHOICES = [
        (STATE_IN_PROGRESS, "In progress"),
        (STATE_BLOCKED, "Blocked"),
        (STATE_COMPLETED, "Completed"),
        (STATE_CANCELLED, "Cancelled"),
    ]

    enrollment = models.ForeignKey(
        "academic.Enrollment",
        on_delete=models.CASCADE,
        related_name="certificate_runs",
    )
    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="certificate_runs",
    )
    template = models.ForeignKey(
        CertificateTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="runs",
    )

    stage = models.CharField(
        max_length=32,
        choices=STAGE_CHOICES,
        default=STAGE_COMPLETION,
    )
    state = models.CharField(
        max_length=16,
        choices=STATE_CHOICES,
        default=STATE_IN_PROGRESS,
    )
    attempt = models.PositiveIntegerField(default=1)

    pass_threshold = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=DEFAULT_PASS_MARK,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    final_score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificate_runs_requested",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificate_runs_approved",
    )
    blocked_reason = models.CharField(max_length=255, blank=True)
    remediation_of = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="remediations",
        help_text="The blocked run this attempt is the remediation of.",
    )

    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["enrollment", "attempt"],
                name="cert_run_enrollment_attempt_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.enrollment.student} · attempt {self.attempt} · {self.get_stage_display()}"

    @property
    def student(self):
        return self.enrollment.student

    @property
    def course(self):
        return self.enrollment.course_offering.course

    @property
    def stage_index(self) -> int:
        return self.STAGE_ORDER.index(self.stage)


class ExaminerResult(models.Model):
    """The examiner's verdict for one attempt. Written once."""

    OUTCOME_PASS = "pass"
    OUTCOME_FAIL = "fail"
    OUTCOME_PENDING = "pending"
    OUTCOME_CHOICES = [
        (OUTCOME_PASS, "Pass"),
        (OUTCOME_FAIL, "Fail"),
        (OUTCOME_PENDING, "Pending"),
    ]

    run = models.ForeignKey(
        CertificateRun,
        on_delete=models.CASCADE,
        related_name="results",
    )
    examiner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="examiner_results",
    )
    outcome = models.CharField(
        max_length=12,
        choices=OUTCOME_CHOICES,
        default=OUTCOME_PENDING,
    )
    score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    notes = models.TextField(blank=True)
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-recorded_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["run"],
                name="cert_result_one_per_run",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.run} · {self.outcome} ({self.score or '—'})"


class CertificateSigningIdentity(models.Model):
    """
    An institution's X.509 key pair, used to sign released certificates.

    One per institution and label. The private key is encrypted with a
    Fernet key derived from ``SECRET_KEY`` before it is stored: a signing key
    sitting in a database column in the clear would be the single most
    valuable secret in the deployment, and "we'll encrypt it in the
    infrastructure layer" is exactly the argument that makes it sit there.
    """

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="signing_identities",
    )
    label = models.CharField(max_length=60, default="default")
    private_key = models.TextField(help_text="Fernet-encrypted PEM.")
    certificate = models.TextField(help_text="PEM X.509 certificate.")
    common_name = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "label"],
                name="cert_signing_identity_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.institution_id}:{self.label}"


class CertificateStageEvent(models.Model):
    """
    One transition, appended.

    There is deliberately no service function that updates a row here. The
    immutability the blueprint asks for is not a policy statement in a
    docstring; it is the absence of the code that could break it.
    """

    run = models.ForeignKey(
        CertificateRun,
        on_delete=models.CASCADE,
        related_name="events",
    )
    from_stage = models.CharField(max_length=32, blank=True)
    to_stage = models.CharField(max_length=32)
    action = models.CharField(max_length=32)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificate_stage_events",
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"{self.run_id}: {self.action} {self.from_stage or '—'} → {self.to_stage}"


class Certificate(models.Model):
    """
    The released artefact.

    Exists only after approval. ``verification_code`` is what the QR encodes;
    it is a separate random value rather than the certificate number so that
    knowing a sequential number does not let anyone enumerate the rest.
    """

    SIGNATURE_INTERNAL_PKI = "internal_pki"
    SIGNATURE_ESIGN_BRIDGE = "esign_bridge"
    SIGNATURE_NONE = "none"
    SIGNATURE_CHOICES = [
        (SIGNATURE_INTERNAL_PKI, "Internal PKI (X.509)"),
        (SIGNATURE_ESIGN_BRIDGE, "E-signature bridge (DocuSign / Adobe Sign)"),
        (SIGNATURE_NONE, "Unsigned"),
    ]

    run = models.OneToOneField(
        CertificateRun,
        on_delete=models.CASCADE,
        related_name="certificate",
    )
    certificate_number = models.CharField(max_length=32, unique=True)
    verification_code = models.CharField(max_length=64, unique=True)

    pdf = models.BinaryField(null=True, blank=True)
    docx = models.BinaryField(null=True, blank=True)

    signature_method = models.CharField(
        max_length=20,
        choices=SIGNATURE_CHOICES,
        default=SIGNATURE_NONE,
    )
    signature = models.TextField(
        blank=True,
        help_text="Base64 detached signature over the PDF bytes.",
    )
    signing_identity = models.CharField(max_length=255, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)

    issued_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revocation_reason = models.CharField(max_length=255, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="certificates_revoked",
    )

    # Sprint 24 — content anchoring. ``anchor_hash`` is a SHA-256 over the
    # certificate face (see aviation/services/certificate_anchor.py); the
    # chain names where the hash is witnessed. An empty hash means the
    # certificate is issued but not yet anchored.
    anchor_hash = models.CharField(
        max_length=64,
        blank=True,
        editable=False,
        help_text="SHA-256 over the canonical certificate payload.",
    )
    anchor_chain = models.CharField(
        max_length=20,
        blank=True,
        editable=False,
        help_text="Where the hash is witnessed: internal_ledger, clr, sepolia.",
    )
    anchor_tx_ref = models.CharField(
        max_length=255,
        blank=True,
        editable=False,
        help_text="Ledger/chain transaction reference, when one exists.",
    )
    anchored_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-issued_at"]

    def __str__(self) -> str:
        return self.certificate_number

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None
