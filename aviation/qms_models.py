"""
Quality Management System (QMS) and Safety Management System (SMS)
(Phase 2, Sprint 11 — blueprint Part III §3.2, §A4).

Four rows carry the sprint's first task and its acceptance criterion —
*a corrective action flows from finding → owner → evidence → closure*:

1. **ComplianceAudit** — a monitoring audit (Tier 1 internal, Tier 2
   external/authority) against ICAO / EASA / FAA / CAAC / Part-IS.
2. **ComplianceFinding** — what the audit found, with a severity that
   decides whether it must be actioned.
3. **CorrectiveAction** — the owned, dated, evidenced work that closes a
   finding. The state machine lives in ``aviation.services.qms``.
4. **SafetyRiskEntry** — the SMS risk register: hazard, likelihood ×
   severity, controls, residual risk and an owner.

Import wire-up lives in ``aviation.models``; every FK is a string
reference so this module stays import-cycle free.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

# ISO 9001:2015 clause traceability (T-ISO-01) — the Flow B RTM clause set.
# Every QMS entity must carry one of these; a test enumerates the entities and
# fails if any lacks a clause.
ISO_9001_CLAUSES = [
    "6.1",
    "6.2",
    "7.1.3",
    "8.4",
    "8.5",
    "8.7",
    "9.1",
    "9.2",
    "9.3",
    "10.1",
    "10.2",
]
ISO_9001_CLAUSE_CHOICES = [(c, c) for c in ISO_9001_CLAUSES]


def iso_clause_field(*, blank=True, default=""):
    """A reusable ISO 9001:2015 clause field."""
    return models.CharField(
        max_length=12,
        choices=ISO_9001_CLAUSE_CHOICES,
        blank=blank,
        default=default,
        help_text="ISO 9001:2015 clause this record traces to.",
    )


class ComplianceAudit(models.Model):
    """One compliance monitoring audit (QMS Tier 1/Tier 2)."""

    TIER_CHOICES = [
        ("tier1", "Tier 1 — internal"),
        ("tier2", "Tier 2 — external / authority"),
    ]
    STATUS_CHOICES = [
        ("planned", "Planned"),
        ("in_progress", "In progress"),
        ("closed", "Closed"),
        ("cancelled", "Cancelled"),
    ]
    STANDARD_CHOICES = [
        ("icao", "ICAO Annex 19"),
        ("easa", "EASA Part-ORA / Part-FCL"),
        ("faa", "FAA Part 141"),
        ("caac", "CAAC MH/T 2016"),
        ("part_is", "EASA Part-IS (information security)"),
        ("internal", "Internal QMS standard"),
    ]

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="compliance_audits",
    )
    reference = models.CharField(
        max_length=40,
        blank=True,
        help_text="Audit reference, e.g. QMS-2026-014.",
    )
    title = models.CharField(max_length=200)
    tier = models.CharField(max_length=6, choices=TIER_CHOICES, default="tier1")
    standard = models.CharField(
        max_length=10,
        choices=STANDARD_CHOICES,
        default="internal",
    )
    iso_9001_clause = iso_clause_field(default="9.2")
    status = models.CharField(
        max_length=12,
        choices=STATUS_CHOICES,
        default="planned",
    )
    scheduled_for = models.DateField(null=True, blank=True)
    conducted_on = models.DateField(null=True, blank=True)
    conducted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="compliance_audits_conducted",
    )
    summary = models.TextField(blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="compliance_audits_closed",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="compliance_audits_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_compliance_audit"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "reference"],
                name="uniq_audit_reference",
                condition=~models.Q(reference=""),
            ),
        ]

    def __str__(self):
        return f"{self.reference or self.pk} · {self.title}"

    def open_findings(self):
        return self.findings.exclude(status="closed")

    def clean(self):
        from django.utils import timezone

        if self.conducted_on and self.conducted_on > timezone.localdate():
            raise ValidationError("An audit cannot be conducted in the future.")
        if self.scheduled_for and self.conducted_on:
            if self.conducted_on < self.scheduled_for:
                raise ValidationError("The conducted date cannot precede the scheduled date.")
        if self.status == "closed" and not self.conducted_on:
            raise ValidationError("A closed audit needs the date it was conducted.")


class ComplianceFinding(models.Model):
    """One finding inside an audit. Severity drives the clock."""

    SEVERITY_CHOICES = [
        ("major", "Major — must be actioned"),
        ("minor", "Minor — should be actioned"),
        ("observation", "Observation — noted"),
    ]
    STATUS_CHOICES = [
        ("open", "Open"),
        ("actioned", "Corrective action in progress"),
        ("closed", "Closed"),
    ]

    audit = models.ForeignKey(
        ComplianceAudit,
        on_delete=models.CASCADE,
        related_name="findings",
    )
    code = models.CharField(
        max_length=40,
        blank=True,
        help_text="Finding code, e.g. F-01.",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    severity = models.CharField(
        max_length=12,
        choices=SEVERITY_CHOICES,
        default="minor",
    )
    category = models.CharField(
        max_length=60,
        blank=True,
        help_text="Area, e.g. 'Training records' or 'Information security'.",
    )
    iso_9001_clause = iso_clause_field(default="10.2")
    due_on = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="open",
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="compliance_findings_closed",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="compliance_findings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "aviation_compliance_finding"
        ordering = ["audit_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["audit", "code"],
                name="uniq_finding_code_per_audit",
                condition=~models.Q(code=""),
            ),
        ]

    def __str__(self):
        return f"{self.code or self.pk} · {self.title} ({self.severity})"

    def clean(self):
        from django.utils import timezone

        if self.due_on and self.due_on < timezone.localdate():
            # A back-dated due date is legitimate when an audit is
            # reconstructed, but it must be in the future once the finding
            # is raised in real time.
            raise ValidationError("A new finding cannot be raised with a due date in the past.")


class CorrectiveAction(models.Model):
    """The owned, dated, evidenced work that closes a finding.

    Legal progression (enforced in ``aviation.services.qms``):
    ``open → in_progress → evidence_submitted → verified → closed``,
    with ``cancelled`` reachable from the first two. Closure without
    evidence is impossible; verification is somebody else's job.
    """

    STATUS_CHOICES = [
        ("open", "Open"),
        ("in_progress", "In progress"),
        ("evidence_submitted", "Evidence submitted"),
        ("verified", "Verified"),
        ("closed", "Closed"),
        ("cancelled", "Cancelled"),
    ]

    finding = models.ForeignKey(
        ComplianceFinding,
        on_delete=models.CASCADE,
        related_name="corrective_actions",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corrective_actions_owned",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    iso_9001_clause = iso_clause_field(default="8.5")
    due_on = models.DateField()
    status = models.CharField(
        max_length=18,
        choices=STATUS_CHOICES,
        default="open",
    )
    #: List of {"note", "recorded_by", "recorded_at"} entries — the
    #: evidence trail an auditor asks for first.
    evidence = models.JSONField(default=list, blank=True)
    verification_notes = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corrective_actions_verified",
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corrective_actions_closed",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corrective_actions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_corrective_action"
        ordering = ["due_on", "id"]
        indexes = [
            models.Index(fields=["status", "due_on"], name="ca_status_due"),
        ]

    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"

    @property
    def is_overdue(self) -> bool:
        from django.utils import timezone

        return self.status not in ("closed", "cancelled") and (self.due_on < timezone.localdate())

    def clean(self):
        if self.evidence is None:
            self.evidence = []


class SafetyRiskEntry(models.Model):
    """One row of the SMS risk register.

    Risk is likelihood × severity on a 1–5 scale each (ICAO/EASA practice),
    with a residual rating after the controls are in place. The band is
    derived, never stored — two auditors must not disagree about a number
    that the arithmetic already fixes.
    """

    LIKELIHOOD_CHOICES = [
        (1, "1 — Improbable"),
        (2, "2 — Remote"),
        (3, "3 — Occasional"),
        (4, "4 — Frequent"),
        (5, "5 — Almost certain"),
    ]
    SEVERITY_CHOICES = [
        (1, "1 — Negligible"),
        (2, "2 — Minor"),
        (3, "3 — Moderate"),
        (4, "4 — Major"),
        (5, "5 — Catastrophic"),
    ]
    STATUS_CHOICES = [
        ("open", "Open"),
        ("mitigated", "Mitigated"),
        ("accepted", "Risk accepted"),
        ("closed", "Closed"),
    ]

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="safety_risks",
    )
    reference = models.CharField(max_length=40, blank=True)
    hazard = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    area = models.CharField(
        max_length=60,
        blank=True,
        help_text="Operational area, e.g. 'Simulator ops'.",
    )
    iso_9001_clause = iso_clause_field(default="6.1")
    initial_likelihood = models.PositiveSmallIntegerField(default=3)
    initial_severity = models.PositiveSmallIntegerField(default=3)
    residual_likelihood = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="After controls; falls back to the initial rating.",
    )
    residual_severity = models.PositiveSmallIntegerField(null=True, blank=True)
    controls = models.TextField(
        blank=True,
        help_text="Mitigation in place or planned.",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_risks_owned",
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="open",
    )
    identified_on = models.DateField()
    review_due = models.DateField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_risks_accepted",
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_risks_closed",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_risks_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "aviation_safety_risk_entry"
        ordering = ["-identified_on", "id"]

    def __str__(self):
        return f"{self.reference or self.pk} · {self.hazard}"

    @property
    def initial_risk(self) -> int:
        return self.initial_likelihood * self.initial_severity

    @property
    def residual_risk(self) -> int:
        likelihood = self.residual_likelihood or self.initial_likelihood
        severity = self.residual_severity or self.initial_severity
        return likelihood * severity

    @staticmethod
    def band(score: int) -> str:
        """ICAO/EASA-style 1–25 matrix bands."""
        if score >= 15:
            return "critical"
        if score >= 10:
            return "high"
        if score >= 5:
            return "medium"
        return "low"

    @property
    def risk_band(self) -> str:
        return self.band(self.initial_risk)

    @property
    def residual_band(self) -> str:
        return self.band(self.residual_risk)

    def clean(self):
        from django.utils import timezone

        for f in (
            "initial_likelihood",
            "initial_severity",
            "residual_likelihood",
            "residual_severity",
        ):
            value = getattr(self, f)
            if value is None:
                continue
            if not 1 <= value <= 5:
                raise ValidationError(f"{f.replace('_', ' ')} must be 1–5.")
        if self.identified_on and self.identified_on > timezone.localdate():
            raise ValidationError("A risk cannot be identified in the future.")
        if self.review_due and self.identified_on and self.review_due < self.identified_on:
            raise ValidationError("The review date cannot precede the identification date.")
        if self.status == "accepted" and not self.accepted_by_id:
            raise ValidationError(
                "Risk acceptance must name the person accepting it — an "
                "unowned acceptance is not a decision."
            )


class SecurityIncident(models.Model):
    """Security-incident workflow (T-ISO-02) — detection → containment → notification.

    ISO 27001 aligned: every incident is written to the audit log on creation,
    escalates through the QMS NCR/CAPA machinery, and tracks detection →
    containment → notification → closure. Notification timelines and the
    authority to notify are configuration (settings.SECURITY_INCIDENT_*), not
    hard-coded — the D6/D7 rulings plug in there.
    """

    STAGE_CHOICES = [
        ("detected", "Detected"),
        ("contained", "Contained"),
        ("notified", "Notified"),
        ("closed", "Closed"),
    ]
    SEVERITY_CHOICES = [
        ("low", "Low"),
        ("medium", "Medium"),
        ("high", "High"),
        ("critical", "Critical"),
    ]

    reference = models.CharField(max_length=40, blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    severity = models.CharField(
        max_length=10,
        choices=SEVERITY_CHOICES,
        default="medium",
    )
    stage = models.CharField(
        max_length=12,
        choices=STAGE_CHOICES,
        default="detected",
    )
    detected_at = models.DateTimeField(auto_now_add=True)
    contained_at = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    # Optional link to the CAPA/CorrectiveAction opened for this incident.
    corrective_action = models.ForeignKey(
        "CorrectiveAction",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="security_incidents",
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="security_incidents_reported",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_security_incident"
        ordering = ["-detected_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["reference"],
                name="uniq_security_incident_reference",
                condition=~models.Q(reference=""),
            ),
        ]

    def __str__(self):
        return f"{self.reference or self.pk} · {self.title} ({self.get_stage_display()})"

    def transition(self, new_stage: str, *, actor, notify_authority: bool = False):
        """Advance the workflow. Each transition is audited by the service."""
        from django.core.exceptions import ValidationError as VE
        from django.utils import timezone

        order = [s for s, _ in self.STAGE_CHOICES]
        if new_stage not in order:
            raise VE("Unknown incident stage.")
        current_index = order.index(self.stage)
        new_index = order.index(new_stage)
        if new_index <= current_index:
            raise VE("Incident stages may only move forward.")

        self.stage = new_stage
        if new_stage == "contained":
            self.contained_at = timezone.now()
        elif new_stage == "notified":
            self.notified_at = timezone.now()
        elif new_stage == "closed":
            self.closed_at = timezone.now()
        self.save()
        return self
