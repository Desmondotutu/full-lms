"""
Aviation training management (Phases 2 Sprints 7-9 — blueprint Part III §3.2).

One module, four capability groups that all hang off the progression spine:

1. **Syllabus & versions** (Sprint 7) — versioned, approved training program
   documents; publishing supersedes rather than mutates.
2. **Stages, progression, waivers** (Sprint 7) — prerequisite-enforced
   advancement; the only override is an audited StageWaiver.
3. **Aircraft type certificates** (Sprint 7) + **flight/simulator training
   records** (Sprint 8) — the digital, legally defensible log with
   e-signed instructor endorsements and idempotent offline sync.
4. **CBTA** (Sprint 9) — versioned competency frameworks (EASA Area 100
   KSA reference), observable behaviours, grading scales and session
   assessments anchored to training events.

Services live in ``aviation.services.*``: progression enforcement,
type-certificate gates, the training-record assembly and the CBTA
import/grading/progress logic.
"""

import hashlib
import hmac
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

# ---------------------------------------------------------------------------
# 1. Syllabus & versions (Sprint 7)
# ---------------------------------------------------------------------------


class Syllabus(models.Model):
    """A versioned training program document (Part III §3.2 program mgmt)."""

    institution = models.ForeignKey(
        "academic.Institution", on_delete=models.CASCADE, related_name="syllabi"
    )
    program = models.ForeignKey(
        "academic.Program",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="syllabi",
        help_text="Academic program this syllabus feeds, when one exists.",
    )
    code = models.CharField(max_length=30)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    # Regulatory footprint — which authority's requirements this syllabus
    # satisfies. Sprint 12's report plugins key off this.
    authority = models.CharField(
        max_length=20,
        choices=[
            ("none", "Not authority-regulated"),
            ("icao", "ICAO"),
            ("easa", "EASA"),
            ("faa", "FAA"),
            ("caac", "CAAC"),
            ("casa", "CASA"),
            ("tcca", "TCCA"),
        ],
        default="none",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="syllabi_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_syllabus"
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "code"], name="uniq_syllabus_code_per_inst"
            )
        ]
        ordering = ["institution_id", "code"]

    def __str__(self):
        return f"{self.code} — {self.title}"

    @property
    def current_version(self):
        """The version in force right now, if any."""
        today = timezone.localdate()
        return (
            self.versions.filter(state="published", effective_from__lte=today)
            .order_by("-effective_from")
            .first()
        )


class SyllabusVersion(models.Model):
    """One immutable-at-publish revision of a syllabus.

    Lifecycle: draft → submitted → approved → published → retired.
    Edits after publication require a NEW version; publishing supersedes
    the previously published one (never deleted, so historical audits
    resolve).
    """

    STATE_CHOICES = [
        ("draft", "Draft"),
        ("submitted", "Submitted for approval"),
        ("approved", "Approved"),
        ("published", "Published"),
        ("retired", "Retired"),
    ]

    syllabus = models.ForeignKey(Syllabus, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    state = models.CharField(max_length=20, choices=STATE_CHOICES, default="draft")

    effective_from = models.DateField(null=True, blank=True)
    effective_to = models.DateField(null=True, blank=True)

    content = models.JSONField(default=dict, blank=True)

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="syllabus_versions_submitted",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="syllabus_versions_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "aviation_syllabus_version"
        constraints = [
            models.UniqueConstraint(
                fields=["syllabus", "version_number"],
                name="uniq_syllabus_version_number",
            )
        ]
        ordering = ["syllabus_id", "-version_number"]

    def __str__(self):
        return f"{self.syllabus.code} v{self.version_number} ({self.state})"

    def clean(self):
        if self.pk and self.state == "published":
            original = SyllabusVersion.objects.get(pk=self.pk)
            if original.state == "published" and original.content != self.content:
                raise ValidationError(
                    "A published syllabus version cannot be edited. Create a "
                    "new version and publish it instead."
                )


# ---------------------------------------------------------------------------
# 2. Stages, prerequisites, progression, waivers (Sprint 7)
# ---------------------------------------------------------------------------


class TrainingStage(models.Model):
    """A named rung on a syllabus (Part III §3.2 stage progression)."""

    syllabus = models.ForeignKey(Syllabus, on_delete=models.CASCADE, related_name="stages")
    code = models.CharField(max_length=30)
    title = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True)

    prerequisites = models.ManyToManyField(
        "self", symmetrical=False, blank=True, related_name="unlocks"
    )
    courses = models.ManyToManyField("academic.Course", blank=True, related_name="training_stages")

    class Meta:
        db_table = "aviation_training_stage"
        constraints = [
            models.UniqueConstraint(
                fields=["syllabus", "code"], name="uniq_stage_code_per_syllabus"
            )
        ]
        ordering = ["syllabus_id", "order"]

    def __str__(self):
        return f"{self.syllabus.code} · {self.order}. {self.title}"


class ProgressionRecord(models.Model):
    """A student's movement into a training stage.

    ``entered_via='enforced'`` means every prerequisite was verified at
    entry; ``'waived'`` means a StageWaiver row authorized it (mandatory in
    that case, enforced in the service layer).
    """

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="training_progression",
    )
    stage = models.ForeignKey(TrainingStage, on_delete=models.CASCADE, related_name="progressions")
    entered_via = models.CharField(
        max_length=10,
        choices=[("enforced", "Prerequisites enforced"), ("waived", "Waived")],
        default="enforced",
    )
    waiver = models.ForeignKey(
        "StageWaiver",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="progressions",
    )
    entered_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="progressions_granted",
    )

    class Meta:
        db_table = "aviation_progression_record"
        constraints = [
            models.UniqueConstraint(
                fields=["student", "stage"], name="uniq_stage_entry_per_student"
            )
        ]
        ordering = ["student_id", "entered_at"]

    def __str__(self):
        return f"{self.student} → {self.stage} ({self.entered_via})"

    def clean(self):
        if self.entered_via == "waived" and self.waiver_id is None:
            raise ValidationError(
                "A waived entry must reference the StageWaiver that authorized it."
            )
        if self.entered_via == "enforced" and self.waiver_id is not None:
            raise ValidationError("An enforced entry must not carry a waiver reference.")


class StageWaiver(models.Model):
    """An audited manual override of prerequisite enforcement."""

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="stage_waivers",
    )
    stage = models.ForeignKey(TrainingStage, on_delete=models.CASCADE, related_name="waivers")
    reason = models.TextField(help_text="Why the prerequisite is waived.")
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="stage_waivers_approved",
    )
    approved_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "aviation_stage_waiver"
        ordering = ["-approved_at"]

    def __str__(self):
        return f"Waiver: {self.student} → {self.stage} (by {self.approved_by})"

    def clean(self):
        from aviation.services.progression import APPROVER_ROLES

        if self.approved_by_id and getattr(self.approved_by, "role", None) not in APPROVER_ROLES:
            raise ValidationError(
                f"Only training staff ({', '.join(APPROVER_ROLES)}) may "
                f"approve a prerequisite waiver."
            )
        if self.expires_at and self.expires_at < timezone.localdate():
            raise ValidationError("A waiver cannot expire in the past.")


# ---------------------------------------------------------------------------
# 3. Aircraft types & type certificates (Sprint 7)
# ---------------------------------------------------------------------------


class AircraftType(models.Model):
    """An aircraft model a training operator flies (e.g. C172, PA28, DA42)."""

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="aircraft_types",
    )
    code = models.CharField(max_length=20, help_text="Type designation, e.g. C172.")
    manufacturer = models.CharField(max_length=100, blank=True)
    model = models.CharField(max_length=100, blank=True)
    simulator_only = models.BooleanField(
        default=False,
        help_text="FNPT/simulator-only types are schedulable but never fly.",
    )

    class Meta:
        db_table = "aviation_aircraft_type"
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "code"], name="uniq_aircraft_type_per_inst"
            )
        ]
        ordering = ["institution_id", "code"]

    def __str__(self):
        return self.code


class AircraftTypeCertificate(models.Model):
    """A pilot's qualification to act on an aircraft type (expiry-aware)."""

    pilot = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="type_certificates",
    )
    aircraft_type = models.ForeignKey(
        AircraftType, on_delete=models.CASCADE, related_name="certificates"
    )
    issued_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True)
    revoked = models.BooleanField(default=False)
    reference = models.CharField(
        max_length=100,
        blank=True,
        help_text="Certificate/endorsement reference (e.g. licence no.).",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="type_certificates_recorded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "aviation_type_certificate"
        constraints = [
            models.UniqueConstraint(
                fields=["pilot", "aircraft_type"],
                name="uniq_type_certificate_per_pilot_type",
            )
        ]
        ordering = ["pilot_id", "aircraft_type_id"]

    def __str__(self):
        return f"{self.pilot} · {self.aircraft_type.code}"

    def is_valid_on(self, when=None) -> bool:
        """Certificate good for scheduling on `when` (default: today)."""
        when = when or timezone.localdate()
        if self.revoked:
            return False
        if self.issued_on > when:
            return False
        return self.expires_on is None or self.expires_on >= when


# ---------------------------------------------------------------------------
# 4. Flight & simulator training records (Sprint 8)
# ---------------------------------------------------------------------------


class FlightLogEntry(models.Model):
    """One flown or simulated session in a student's digital flight log.

    Hours by type, scenario, conditions. Two fields make it auditable:
    ``client_uuid`` (the offline-capture key — sync is idempotent on it) and
    the endorsement lock: an entry referenced by a signed endorsement can
    no longer have its facts edited (``SIGNED_FIELDS``).
    """

    KIND_CHOICES = [
        ("flight", "Flight"),
        ("simulator", "Simulator session"),
    ]
    ROLE_CHOICES = [
        ("dual", "Dual (instruction received)"),
        ("pic", "Solo / pilot in command"),
        ("instruction", "Giving instruction"),
        ("other", "Other"),
    ]
    TIME_CHOICES = [("day", "Day"), ("night", "Night")]
    CONDITION_CHOICES = [("vfr", "VFR"), ("imc", "IMC")]
    SOURCE_CHOICES = [
        ("manual", "Entered manually"),
        ("offline", "Offline capture, synced"),
        ("simulator_session", "From a simulator session"),
    ]

    #: Fields an endorsement signature covers (also the lock set).
    SIGNED_FIELDS = (
        "student_id",
        "aircraft_type_id",
        "kind",
        "date",
        "duration_minutes",
        "role",
        "time_of_day",
        "conditions",
        "scenario",
        "stage_id",
    )

    client_uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        help_text="Offline capture key — sync is idempotent on it.",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="flight_log_entries",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="flight_log_entries_taught",
    )
    aircraft_type = models.ForeignKey(
        "aviation.AircraftType",
        on_delete=models.PROTECT,
        related_name="flight_log_entries",
    )
    stage = models.ForeignKey(
        "aviation.TrainingStage",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="flight_log_entries",
    )

    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default="flight")
    date = models.DateField()
    duration_minutes = models.PositiveIntegerField(
        help_text="Block time in minutes (hours are derived, never stored twice)."
    )
    role = models.CharField(max_length=12, choices=ROLE_CHOICES, default="dual")
    time_of_day = models.CharField(max_length=5, choices=TIME_CHOICES, default="day")
    conditions = models.CharField(max_length=5, choices=CONDITION_CHOICES, default="vfr")
    scenario = models.CharField(max_length=100, blank=True)
    remarks = models.TextField(blank=True)

    source = models.CharField(max_length=18, choices=SOURCE_CHOICES, default="manual")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="flight_log_entries_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_flight_log_entry"
        ordering = ["-date", "-created_at"]
        indexes = [
            models.Index(fields=["student", "date"], name="fle_student_date"),
            models.Index(fields=["aircraft_type", "date"], name="fle_type_date"),
        ]

    def __str__(self):
        return (
            f"{self.student} · {self.date} · {self.aircraft_type.code} · {self.duration_minutes}m"
        )

    @property
    def hours(self) -> float:
        """Block hours, the unit regulators quote."""
        return round(self.duration_minutes / 60.0, 2)

    def is_signed_off(self) -> bool:
        """True once an instructor has attested to this entry."""
        return InstructorEndorsement.objects.filter(flight_log=self).exists()

    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError("A flight log entry cannot be dated in the future.")
        if self.duration_minutes == 0:
            raise ValidationError("Duration must be greater than zero minutes.")
        if (
            self.aircraft_type_id
            and self.kind == "flight"
            and getattr(self.aircraft_type, "simulator_only", False)
        ):
            raise ValidationError(
                f"{self.aircraft_type.code} is a simulator-only type; it "
                "cannot appear on a flight entry."
            )
        if self.pk and self.is_signed_off():
            original = FlightLogEntry.objects.get(pk=self.pk)
            changed = [f for f in self.SIGNED_FIELDS if getattr(original, f) != getattr(self, f)]
            if changed:
                raise ValidationError(
                    "This entry is covered by an instructor endorsement and "
                    f"cannot be edited ({', '.join(changed)})."
                )


class TrainingCheck(models.Model):
    """A stage, proficiency or line check with result and remarks."""

    TYPE_CHOICES = [
        ("stage", "Stage check"),
        ("proficiency", "Proficiency check"),
        ("line", "Line check"),
    ]
    RESULT_CHOICES = [
        ("pass", "Pass"),
        ("conditional", "Conditional / remedial"),
        ("fail", "Fail"),
    ]

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="training_checks",
    )
    check_type = models.CharField(max_length=12, choices=TYPE_CHOICES)
    stage = models.ForeignKey(
        "aviation.TrainingStage",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checks",
    )
    aircraft_type = models.ForeignKey(
        "aviation.AircraftType",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checks",
    )
    performed_on = models.DateField()
    examiner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="training_checks_conducted",
    )
    result = models.CharField(max_length=12, choices=RESULT_CHOICES)
    remarks = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="training_checks_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "aviation_training_check"
        ordering = ["-performed_on", "-created_at"]

    def __str__(self):
        return f"{self.student} · {self.get_check_type_display()} ({self.result})"

    def clean(self):
        if self.performed_on and self.performed_on > timezone.localdate():
            raise ValidationError("A check cannot be performed in the future.")
        if self.result in ("fail", "conditional") and not self.remarks.strip():
            raise ValidationError(
                "A failed or conditional check must record remarks — an "
                "authority reading the record needs to know what to remediate."
            )


class InstructorEndorsement(models.Model):
    """An instructor's electronically signed attestation.

    Signer identity (``instructor``), timestamp (``signed_at``) and
    tamper-evidence (``signature``): HMAC-SHA256 over a canonical positional
    payload of ``SIGNED_FIELDS``, keyed with ``settings.SECRET_KEY``. Anybody
    can ``verify()`` from the stored data; any edit to a signed fact breaks
    the digest.
    """

    TYPE_CHOICES = [
        ("solo", "Solo endorsement"),
        ("stage_completion", "Stage completion"),
        ("check_ready", "Ready for check ride"),
        ("flight_review", "Flight review"),
        ("currency", "Currency restored"),
        ("custom", "Custom endorsement"),
    ]

    SIGNED_FIELDS = (
        "student_id",
        "instructor_id",
        "endorsement_type",
        "statement",
        "flight_log_id",
        "training_check_id",
    )

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="endorsements_received",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="endorsements_signed",
        help_text="The signer — identity is part of the signature.",
    )
    endorsement_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    statement = models.TextField(help_text="What the instructor attests to, in full.")
    flight_log = models.ForeignKey(
        FlightLogEntry,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="endorsements",
    )
    # NB: named ``training_check`` — ``check`` would shadow Django's
    # Model.check() class method (models.E020).
    training_check = models.ForeignKey(
        TrainingCheck,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="endorsements",
    )

    signed_at = models.DateTimeField(default=timezone.now)
    signature = models.CharField(max_length=64, editable=False)
    signature_method = models.CharField(max_length=32, default="hmac-sha256-v1", editable=False)

    class Meta:
        db_table = "aviation_instructor_endorsement"
        ordering = ["-signed_at"]

    def __str__(self):
        return f"{self.get_endorsement_display()} — {self.student} signed by {self.instructor}"

    def canonical_payload(self) -> bytes:
        """The byte string the signature covers (positional, ordered)."""
        parts = []
        for field in self.SIGNED_FIELDS:
            value = getattr(self, field)
            parts.append("" if value is None else str(value))
        parts.append(self.signed_at.isoformat() if self.signed_at else "")
        return "\x1f".join(parts).encode("utf-8")

    def compute_signature(self) -> str:
        key = settings.SECRET_KEY.encode("utf-8")
        return hmac.new(key, self.canonical_payload(), hashlib.sha256).hexdigest()

    def sign(self) -> None:
        self.signature = self.compute_signature()

    def verify(self) -> bool:
        """True when nothing this signature covers has changed."""
        if not self.signature:
            return False
        return hmac.compare_digest(self.signature, self.compute_signature())

    def save(self, *args, **kwargs):
        if not self.signed_at:
            self.signed_at = timezone.now()
        if not self.signature:
            self.sign()
        super().save(*args, **kwargs)

    def clean(self):
        if self.student_id and self.student_id == self.instructor_id:
            raise ValidationError(
                "An instructor cannot endorse themselves — the signature "
                "must come from someone other than its subject."
            )
        if self.flight_log_id and self.training_check_id:
            raise ValidationError("An endorsement attests to a log entry or a check, not both.")
        if self.pk and self.signature:
            original = InstructorEndorsement.objects.get(pk=self.pk)
            changed = [f for f in self.SIGNED_FIELDS if getattr(original, f) != getattr(self, f)]
            if changed:
                raise ValidationError(
                    "A signed endorsement is immutable — create a new "
                    f"endorsement instead ({', '.join(changed)} changed)."
                )
            if self.signed_at != original.signed_at:
                raise ValidationError("A signed endorsement's timestamp cannot be changed.")


# ---------------------------------------------------------------------------
# 5. CBTA — competency frameworks & assessments (Sprint 9)
# ---------------------------------------------------------------------------


class CompetencyFramework(models.Model):
    """A versioned authority document (e.g. EASA Area 100 KSA).

    Versioned like a syllabus: amending a framework publishes a new version
    derived from the old one (``based_on``); only one version is
    ``is_active`` per (institution, code) at a time, and the previous
    active one is superseded — never deleted — so the question "what
    competencies governed this student in March?" always resolves.
    """

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="competency_frameworks",
    )
    code = models.CharField(
        max_length=40,
        help_text="Framework code, e.g. EASA-100KSA.",
    )
    title = models.CharField(max_length=255)
    authority = models.CharField(
        max_length=20,
        choices=[
            ("easa", "EASA"),
            ("icao", "ICAO"),
            ("faa", "FAA"),
            ("caac", "CAAC"),
            ("custom", "Institution-defined"),
        ],
        default="easa",
    )
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=False)
    # Optional Sprint 7 hook: completing this framework's gate contributes
    # to entering this stage.
    stage_gate = models.ForeignKey(
        "aviation.TrainingStage",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="competency_frameworks",
    )
    description = models.TextField(blank=True)
    based_on = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derived_frameworks",
        help_text="Framework this version was derived from (amendment chain).",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="competency_frameworks_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "aviation_competency_framework"
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "code", "version"],
                name="uniq_framework_code_version_per_inst",
            ),
        ]
        ordering = ["institution_id", "code", "-version"]

    def __str__(self):
        return f"{self.code} v{self.version} ({self.get_authority_display()})"

    def clean(self):
        if self.is_active:
            clash = CompetencyFramework.objects.filter(
                institution=self.institution,
                code=self.code,
                is_active=True,
            ).exclude(pk=self.pk)
            if clash.exists():
                raise ValidationError(
                    "Only one active version of a framework is allowed per "
                    "institution — publish a new version to supersede it."
                )


class Competency(models.Model):
    """One competency in a framework (e.g. Communication)."""

    framework = models.ForeignKey(
        CompetencyFramework, on_delete=models.CASCADE, related_name="competencies"
    )
    code = models.CharField(max_length=20, help_text="e.g. COM, APP, KNO.")
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=1)
    # ICAO taxonomy: Knowledge / Skill / Attitude.
    cluster = models.CharField(
        max_length=1,
        choices=[("k", "Knowledge"), ("s", "Skill"), ("a", "Attitude")],
        default="s",
    )

    class Meta:
        db_table = "aviation_competency"
        constraints = [
            models.UniqueConstraint(fields=["framework", "code"], name="uniq_competency_code"),
        ]
        ordering = ["framework_id", "order"]

    def __str__(self):
        return f"{self.code} — {self.title}"


class ObservableBehaviour(models.Model):
    """A concrete, observable behaviour an instructor grades against."""

    competency = models.ForeignKey(
        Competency, on_delete=models.CASCADE, related_name="observable_behaviours"
    )
    code = models.CharField(max_length=40, help_text="e.g. APP.1a.")
    description = models.TextField()
    order = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "aviation_observable_behaviour"
        constraints = [
            models.UniqueConstraint(fields=["competency", "code"], name="uniq_ob_code"),
        ]
        ordering = ["competency_id", "order"]

    def __str__(self):
        return self.code


class CompetencyScale(models.Model):
    """The scale a framework is graded on (default: 5-level KSA scale)."""

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="cbta_grading_scales",
    )
    code = models.CharField(max_length=40)
    title = models.CharField(max_length=255)
    is_default = models.BooleanField(default=False)

    class Meta:
        db_table = "aviation_competency_scale"
        constraints = [
            models.UniqueConstraint(fields=["institution", "code"], name="uniq_grading_scale_code"),
        ]
        ordering = ["institution_id", "code"]

    def __str__(self):
        return self.title


class CompetencyScaleLevel(models.Model):
    """One named level on a scale (e.g. 5 = Exemplary)."""

    scale = models.ForeignKey(CompetencyScale, on_delete=models.CASCADE, related_name="levels")
    value = models.PositiveIntegerField()
    label = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    class Meta:
        db_table = "aviation_grading_scale_level"
        constraints = [
            models.UniqueConstraint(fields=["scale", "value"], name="uniq_scale_level_value"),
        ]
        ordering = ["scale_id", "-value"]

    def __str__(self):
        return f"{self.value} — {self.label}"


class CompetencyAssessment(models.Model):
    """An instructor grades one observed behaviour for one student.

    One row per OB per session. The grade is anchored to a training event
    (``flight_log`` XOR ``training_check``) so the dashboard and the audit
    trail agree on *what was graded when*, and the level must belong to the
    institution's default grading scale so dashboards never mix scales.
    """

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="competency_assessments",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="competency_assessments_given",
    )
    observable_behaviour = models.ForeignKey(
        ObservableBehaviour,
        on_delete=models.PROTECT,
        related_name="assessments",
    )
    level = models.ForeignKey(
        CompetencyScaleLevel, on_delete=models.PROTECT, related_name="assessments"
    )
    flight_log = models.ForeignKey(
        "aviation.FlightLogEntry",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="competency_assessments",
    )
    training_check = models.ForeignKey(
        "aviation.TrainingCheck",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="competency_assessments",
    )
    comment = models.TextField(blank=True)
    assessed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "aviation_competency_assessment"
        ordering = ["-assessed_at"]
        indexes = [
            models.Index(fields=["student", "assessed_at"], name="ca_student_time"),
        ]

    def __str__(self):
        return f"{self.student} · {self.observable_behaviour.code} = {self.level.value}"

    def clean(self):
        if self.flight_log_id and self.training_check_id:
            raise ValidationError("An assessment grades a log entry or a check, not both.")
        if not self.flight_log_id and not self.training_check_id:
            raise ValidationError(
                "An assessment must be anchored to a flight log entry or a "
                "training check — a grade without an event is an opinion."
            )
        if (
            self.level_id
            and self.observable_behaviour_id
            and self.level.scale_id not in self._allowed_scale_ids()
        ):
            raise ValidationError(
                "The grading level must belong to the institution's default "
                "grading scale (import one via CBTA services)."
            )

    def _allowed_scale_ids(self):
        from aviation.models import CompetencyScale

        framework = self.observable_behaviour.competency.framework
        default = (
            CompetencyScale.objects.filter(institution=framework.institution, is_default=True)
            .values_list("id", flat=True)
            .first()
        )
        return {default} if default else {self.level.scale_id}


# 5. Scheduling & resource management (Sprint 10) — separate module for
# readability; imported here so the model registry and migrations see
# them as part of the aviation app (string FKs, no circular import).
# 8. Certificate lifecycle (Sprint 16) — the six-stage workflow. Imported here
# so Django's app registry sees the models; the module is imported through
# this path everywhere else.
from aviation.certificate_models import (  # noqa: E402,F401
    Certificate,
    CertificateRun,
    CertificateSigningIdentity,
    CertificateStageEvent,
    CertificateTemplate,
    ExaminerResult,
)

# 6. QMS/SMS + licensing/currency (Sprint 11) — same rationale.
from aviation.licensing_models import (  # noqa: E402,F401
    ComplianceRequirement,
    LicenceRecordBase,
    MedicalCertificate,
    PilotLicense,
    RequirementEvidence,
    TypeRating,
)
from aviation.qms_models import (  # noqa: E402,F401
    ComplianceAudit,
    ComplianceFinding,
    CorrectiveAction,
    SafetyRiskEntry,
    SecurityIncident,
)
from aviation.scheduling_models import (  # noqa: E402,F401
    DutyTimePolicy,
    ResourceBooking,
)

# 7. Simulator fleet (Sprint 15) — same rationale.
from aviation.simulator_models import (  # noqa: E402,F401
    Simulator,
    SimulatorMaintenance,
    SimulatorSession,
)
