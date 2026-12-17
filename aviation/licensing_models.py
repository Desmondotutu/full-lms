"""
Licensing, currency and Part-IS compliance mapping
(Phase 2, Sprint 11 — Part III §3.2 certification/licensing, §A4).

Sprint 11 task 2 — *pilot license tracking, medical certificate
management with expiry alerts, type rating records, currency tracking,
recertification alerts* — plus task 3, the Part-IS information-security
requirements map an organisation evidences rather than claims:

- :class:`PilotLicense` — the licence itself (PPL/CPL/ATPL/instructor/
  instrument rating…), expiry-aware exactly like the Sprint 7 type
  certificate: a lapsed licence is as good as no licence.
- :class:`MedicalCertificate` — the expiry the sprint's acceptance
  criterion hangs on ("an expiring medical certificate triggers alerts to
  the student, instructor, and coordinator").
- :class:`TypeRating` — type rating + proficiency-check currency, i.e.
  "may this pilot fly this type *today*".
- :class:`ComplianceRequirement` / :class:`RequirementEvidence` — the
  requirement catalogue (EASA Part-IS, ICAO Annex 19, FAA Part 141, …) and
  the evidence an operator attaches to each requirement.

All expiry arithmetic lives in ``aviation.services.licensing`` so the
API, the management command and the UI agree on one answer.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class LicenceRecordBase(models.Model):
    """Shared expiry semantics for licence / medical / rating rows.

    Subclasses get ``expires_on`` handling (validity window, days left,
    state) for free so "expired on the flight day" is computed the same
    way everywhere.
    """

    pilot = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="%(class)ss",
    )
    issued_on = models.DateField()
    expires_on = models.DateField(
        null=True,
        blank=True,
        help_text="Leave empty when the credential does not expire.",
    )
    authority = models.CharField(
        max_length=30,
        blank=True,
        help_text="Issuing authority, e.g. EASA, FAA, CAAC.",
    )
    reference = models.CharField(max_length=60, blank=True)
    notes = models.TextField(blank=True)
    revoked = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="%(class)ss_recorded",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ["-expires_on", "-issued_on"]

    def __str__(self):
        return f"{self.pilot} · {self.reference or self.pk}"

    def is_valid_on(self, when=None) -> bool:
        from django.utils import timezone

        when = when or timezone.localdate()
        if self.revoked:
            return False
        if self.issued_on > when:
            return False
        return self.expires_on is None or self.expires_on >= when

    def days_until_expiry(self, when=None):
        """Days until expiry (negative once lapsed); None when perpetual."""
        from django.utils import timezone

        if self.expires_on is None:
            return None
        when = when or timezone.localdate()
        return (self.expires_on - when).days

    def expiry_state(self, horizon_days: int = 30, when=None) -> str:
        """``expired`` | ``expiring`` | ``current`` — one definition."""
        from django.utils import timezone

        when = when or timezone.localdate()
        if self.revoked:
            return "revoked"
        if self.issued_on > when:
            return "not_yet_valid"
        days = self.days_until_expiry(when)
        if days is None:
            return "current"
        if days < 0:
            return "expired"
        if days <= horizon_days:
            return "expiring"
        return "current"

    def clean(self):
        if self.expires_on and self.expires_on < self.issued_on:
            raise ValidationError("Expiry cannot precede the issue date.")


class PilotLicense(LicenceRecordBase):
    """A pilot licence or rating (PPL, CPL, ATPL, IR, instructor rating…)."""

    LICENCE_TYPE_CHOICES = [
        ("ppl", "PPL"),
        ("cpl", "CPL"),
        ("atpl", "ATPL"),
        ("ir", "Instrument rating"),
        ("instructor", "Instructor rating"),
        ("mia", "Multi-crew / type instructor"),
        ("other", "Other"),
    ]

    pilot = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pilot_licences",
    )
    licence_number = models.CharField(max_length=60)
    licence_type = models.CharField(
        max_length=12,
        choices=LICENCE_TYPE_CHOICES,
        default="ppl",
    )
    country_issued = models.CharField(max_length=2, blank=True)

    class Meta(LicenceRecordBase.Meta):
        abstract = False
        db_table = "aviation_pilot_licence"
        constraints = [
            models.UniqueConstraint(
                fields=["licence_number"],
                name="uniq_licence_number",
            ),
        ]

    def __str__(self):
        return f"{self.pilot} · {self.get_licence_type_display()} {self.licence_number}"


class MedicalCertificate(LicenceRecordBase):
    """A medical — the record whose expiry alerts fan out."""

    MEDICAL_CLASS_CHOICES = [
        ("l1mc", "Light aircraft — 1st medical"),
        ("l2mc", "Light aircraft — 2nd medical"),
        ("class1", "Class 1 (ATPL/CCAR)"),
        ("class2", "Class 2 (CPL/PPL)"),
        ("other", "Other"),
    ]

    pilot = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="medical_certificates",
    )
    certificate_number = models.CharField(max_length=60)
    medical_class = models.CharField(
        max_length=8,
        choices=MEDICAL_CLASS_CHOICES,
        default="l2mc",
    )
    restrictions = models.TextField(
        blank=True,
        help_text="Operational limitations on the certificate.",
    )

    class Meta(LicenceRecordBase.Meta):
        abstract = False
        db_table = "aviation_medical_certificate"
        constraints = [
            models.UniqueConstraint(
                fields=["certificate_number"],
                name="uniq_medical_certificate_number",
            ),
        ]

    def __str__(self):
        return f"{self.pilot} · {self.get_medical_class_display()} {self.certificate_number}"


class TypeRating(LicenceRecordBase):
    """A type rating plus proficiency-check currency for one aircraft type."""

    pilot = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="type_ratings",
    )
    aircraft_type = models.ForeignKey(
        "aviation.AircraftType",
        on_delete=models.PROTECT,
        related_name="ratings",
    )
    rating_reference = models.CharField(max_length=60, blank=True)
    proficiency_check_due = models.DateField(
        null=True,
        blank=True,
        help_text="Next proficiency check — currency lapses even when the rating itself has not.",
    )
    check_reference = models.CharField(max_length=60, blank=True)

    class Meta(LicenceRecordBase.Meta):
        abstract = False
        db_table = "aviation_type_rating"
        constraints = [
            models.UniqueConstraint(
                fields=["pilot", "aircraft_type"],
                name="uniq_type_rating_per_pilot_type",
            ),
        ]

    def __str__(self):
        return f"{self.pilot} · {self.aircraft_type.code}"

    def proficiency_state(self, horizon_days: int = 30, when=None) -> str:
        from django.utils import timezone

        when = when or timezone.localdate()
        if self.proficiency_check_due is None:
            return "current"
        days = (self.proficiency_check_due - when).days
        if days < 0:
            return "expired"
        if days <= horizon_days:
            return "expiring"
        return "current"

    def clean(self):
        super().clean()
        if self.proficiency_check_due and self.proficiency_check_due < self.issued_on:
            raise ValidationError("A proficiency check cannot be due before the rating was issued.")


class ComplianceRequirement(models.Model):
    """A requirement an operator must evidence (Part-IS, Part-FCL, …)."""

    AUTHORITY_CHOICES = [
        ("part_is", "EASA Part-IS"),
        ("part_fcl", "EASA Part-FCL"),
        ("part_ora", "EASA Part-ORA"),
        ("icao", "ICAO Annex 19"),
        ("faa", "FAA Part 141"),
        ("caac", "CAAC MH/T 2016"),
        ("nist", "NIST CSF"),
    ]
    CATEGORY_CHOICES = [
        ("information_security", "Information security"),
        ("training", "Training"),
        ("operations", "Operations"),
        ("safety_management", "Safety management"),
        ("records", "Records & traceability"),
        ("continuity", "Continuity & recovery"),
    ]

    code = models.CharField(
        max_length=30,
        help_text="e.g. IS.A.2.1, ORO.FC.115.",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    authority = models.CharField(
        max_length=10,
        choices=AUTHORITY_CHOICES,
        default="part_is",
    )
    category = models.CharField(
        max_length=24,
        choices=CATEGORY_CHOICES,
        default="operations",
    )
    mandatory = models.BooleanField(default=True)

    class Meta:
        db_table = "aviation_compliance_requirement"
        ordering = ["authority", "code"]
        constraints = [
            models.UniqueConstraint(
                fields=["authority", "code"],
                name="uniq_requirement_code_per_authority",
            ),
        ]

    def __str__(self):
        return f"{self.authority}:{self.code} · {self.title}"

    @property
    def coverage_state(self) -> str:
        """derived: met (verified evidence) / partial / gap."""
        evidence = list(self.evidence.all())
        if any(e.verified_on for e in evidence):
            return "met"
        return "partial" if evidence else "gap"


class RequirementEvidence(models.Model):
    """Evidence attached to a requirement — what an auditor asks for."""

    SOURCE_TYPE_CHOICES = [
        ("audit", "Compliance audit"),
        ("policy", "Policy / procedure"),
        ("training_record", "Training record"),
        ("training", "Training activity"),
        ("system", "System control"),
        ("document", "Document"),
    ]

    requirement = models.ForeignKey(
        ComplianceRequirement,
        on_delete=models.CASCADE,
        related_name="evidence",
    )
    source_type = models.CharField(
        max_length=16,
        choices=SOURCE_TYPE_CHOICES,
        default="document",
    )
    source_id = models.CharField(
        max_length=60,
        blank=True,
        help_text="Reference to the underlying record (audit id, doc number).",
    )
    note = models.TextField(blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="requirement_evidence_verified",
    )
    verified_on = models.DateField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="requirement_evidence_recorded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "aviation_requirement_evidence"
        ordering = ["requirement_id", "-created_at"]

    def __str__(self):
        return f"{self.requirement.code} ← {self.source_type} {self.source_id}".strip()
