"""
DRF serializers for Sprint 11 — QMS/SMS + licensing/currency.

As in the scheduling sprint, DRF never calls ``Model.clean()``, so the
invariants each model states are mirrored in ``validate()``.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from aviation.models import (
    ComplianceAudit,
    ComplianceFinding,
    ComplianceRequirement,
    CorrectiveAction,
    MedicalCertificate,
    PilotLicense,
    RequirementEvidence,
    SafetyRiskEntry,
    TypeRating,
)


def _clean_mirror(instance, attrs, fields, model_cls):
    """Apply DRF attrs onto an instance and run its clean()."""
    candidate = instance or model_cls()
    for f in fields:
        if f in attrs:
            setattr(candidate, f, attrs[f])
        elif instance is not None:
            setattr(candidate, f, getattr(instance, f))
    try:
        candidate.clean()
    except DjangoValidationError as exc:
        raise serializers.ValidationError(exc.messages)
    return candidate


class ComplianceAuditSerializer(serializers.ModelSerializer):
    # Declared explicitly: the conditional unique constraint on
    # (institution, reference) makes DRF's auto-generated validator treat
    # the field as required, but a reference is genuinely optional.
    reference = serializers.CharField(
        max_length=40,
        required=False,
        allow_blank=True,
    )
    findings_count = serializers.SerializerMethodField()
    open_findings_count = serializers.SerializerMethodField()
    can_close = serializers.SerializerMethodField()

    class Meta:
        model = ComplianceAudit
        fields = [
            "id",
            "institution",
            "reference",
            "title",
            "tier",
            "standard",
            "status",
            "scheduled_for",
            "conducted_on",
            "conducted_by",
            "summary",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
            "updated_at",
            "findings_count",
            "open_findings_count",
            "can_close",
        ]
        read_only_fields = [
            "id",
            "institution",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def get_findings_count(self, obj) -> int:
        return obj.findings.count()

    def get_open_findings_count(self, obj) -> int:
        return obj.findings.exclude(status="closed").count()

    def get_can_close(self, obj) -> bool:
        return not obj.findings.exclude(status="closed").exists()

    def validate(self, attrs):
        if self.instance is not None and self.instance.status == "closed":
            raise serializers.ValidationError(
                "A closed audit is history — raise a new audit instead."
            )
        _clean_mirror(
            self.instance,
            attrs,
            ["reference", "title", "tier", "standard", "status", "scheduled_for", "conducted_on"],
            ComplianceAudit,
        )
        return attrs


class ComplianceFindingSerializer(serializers.ModelSerializer):
    # Same reason as the audit reference above: optional in the model,
    # "required" only because of the conditional unique constraint.
    code = serializers.CharField(
        max_length=40,
        required=False,
        allow_blank=True,
    )
    audit_reference = serializers.CharField(source="audit.reference", read_only=True, default="")
    actions_count = serializers.SerializerMethodField()
    live_actions = serializers.SerializerMethodField()

    class Meta:
        model = ComplianceFinding
        fields = [
            "id",
            "audit",
            "audit_reference",
            "code",
            "title",
            "description",
            "severity",
            "category",
            "due_on",
            "status",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
            "actions_count",
            "live_actions",
        ]
        read_only_fields = [
            "id",
            "status",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
        ]

    def get_actions_count(self, obj) -> int:
        return obj.corrective_actions.count()

    def get_live_actions(self, obj) -> int:
        return obj.corrective_actions.exclude(status__in=("closed", "cancelled")).count()

    def validate(self, attrs):
        _clean_mirror(
            self.instance,
            attrs,
            ["code", "title", "severity", "category", "due_on"],
            ComplianceFinding,
        )
        return attrs


class CorrectiveActionSerializer(serializers.ModelSerializer):
    finding_code = serializers.CharField(source="finding.code", read_only=True, default="")
    finding_title = serializers.CharField(source="finding.title", read_only=True)
    owner_name = serializers.SerializerMethodField()
    evidence_count = serializers.SerializerMethodField()
    is_overdue = serializers.BooleanField(read_only=True)
    allowed_transitions = serializers.SerializerMethodField()

    class Meta:
        model = CorrectiveAction
        fields = [
            "id",
            "finding",
            "finding_code",
            "finding_title",
            "owner",
            "owner_name",
            "title",
            "description",
            "due_on",
            "status",
            "evidence",
            "verification_notes",
            "started_at",
            "submitted_at",
            "verified_at",
            "verified_by",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
            "updated_at",
            "evidence_count",
            "is_overdue",
            "allowed_transitions",
        ]
        read_only_fields = [
            "id",
            "status",
            "evidence",
            "verification_notes",
            "started_at",
            "submitted_at",
            "verified_at",
            "verified_by",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def get_owner_name(self, obj) -> str:
        if obj.owner is None:
            return ""
        return obj.owner.get_full_name() or obj.owner.email

    def get_evidence_count(self, obj) -> int:
        return len(obj.evidence or [])

    def get_allowed_transitions(self, obj) -> list[str]:
        from aviation.services.qms import LEGAL_TRANSITIONS

        return sorted(LEGAL_TRANSITIONS.get(obj.status, set()))

    def validate(self, attrs):
        if not (attrs.get("title") or (self.instance and self.instance.title)):
            raise serializers.ValidationError({"title": "A corrective action needs a title."})
        _clean_mirror(
            self.instance,
            attrs,
            ["title", "description", "due_on"],
            CorrectiveAction,
        )
        return attrs


class SafetyRiskSerializer(serializers.ModelSerializer):
    owner_name = serializers.SerializerMethodField()
    initial_risk = serializers.IntegerField(read_only=True)
    residual_risk = serializers.IntegerField(read_only=True)
    risk_band = serializers.CharField(read_only=True)
    residual_band = serializers.CharField(read_only=True)
    review_overdue = serializers.SerializerMethodField()

    class Meta:
        model = SafetyRiskEntry
        fields = [
            "id",
            "institution",
            "reference",
            "hazard",
            "description",
            "area",
            "initial_likelihood",
            "initial_severity",
            "residual_likelihood",
            "residual_severity",
            "controls",
            "owner",
            "owner_name",
            "status",
            "identified_on",
            "review_due",
            "accepted_by",
            "accepted_at",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
            "initial_risk",
            "residual_risk",
            "risk_band",
            "residual_band",
            "review_overdue",
        ]
        read_only_fields = [
            "id",
            "institution",
            "accepted_by",
            "accepted_at",
            "closed_at",
            "closed_by",
            "created_by",
            "created_at",
        ]

    def get_owner_name(self, obj) -> str:
        if obj.owner is None:
            return ""
        return obj.owner.get_full_name() or obj.owner.email

    def get_review_overdue(self, obj) -> bool:
        from django.utils import timezone

        return bool(
            obj.review_due
            and obj.status in ("open", "accepted")
            and obj.review_due < timezone.localdate()
        )

    def validate(self, attrs):
        _clean_mirror(
            self.instance,
            attrs,
            [
                "reference",
                "hazard",
                "initial_likelihood",
                "initial_severity",
                "residual_likelihood",
                "residual_severity",
                "identified_on",
                "review_due",
            ],
            SafetyRiskEntry,
        )
        return attrs


class _CredentialSerializer(serializers.ModelSerializer):
    """Shared display fields for licence / medical / rating rows."""

    pilot_name = serializers.SerializerMethodField()
    pilot_email = serializers.EmailField(source="pilot.email", read_only=True)
    days_until_expiry = serializers.IntegerField(read_only=True)
    expiry_state = serializers.SerializerMethodField()

    def get_pilot_name(self, obj) -> str:
        return obj.pilot.get_full_name() or obj.pilot.email

    def get_expiry_state(self, obj) -> str:
        return obj.expiry_state()

    class Meta:
        model = PilotLicense
        fields = [
            "id",
            "pilot",
            "pilot_name",
            "pilot_email",
            "issued_on",
            "expires_on",
            "authority",
            "reference",
            "notes",
            "revoked",
            "recorded_by",
            "created_at",
            "updated_at",
            "days_until_expiry",
            "expiry_state",
        ]
        read_only_fields = ["id", "recorded_by", "created_at", "updated_at"]


class PilotLicenseSerializer(_CredentialSerializer):
    class Meta(_CredentialSerializer.Meta):
        model = PilotLicense
        fields = [
            "id",
            "pilot",
            "pilot_name",
            "pilot_email",
            "licence_number",
            "licence_type",
            "country_issued",
            "issued_on",
            "expires_on",
            "authority",
            "reference",
            "notes",
            "revoked",
            "recorded_by",
            "created_at",
            "updated_at",
            "days_until_expiry",
            "expiry_state",
        ]
        read_only_fields = ["id", "recorded_by", "created_at", "updated_at"]

    def validate(self, attrs):
        _clean_mirror(
            self.instance,
            attrs,
            ["licence_number", "licence_type", "issued_on", "expires_on"],
            PilotLicense,
        )
        return attrs


class MedicalCertificateSerializer(_CredentialSerializer):
    class Meta(_CredentialSerializer.Meta):
        model = MedicalCertificate
        fields = [
            "id",
            "pilot",
            "pilot_name",
            "pilot_email",
            "certificate_number",
            "medical_class",
            "restrictions",
            "issued_on",
            "expires_on",
            "authority",
            "reference",
            "notes",
            "revoked",
            "recorded_by",
            "created_at",
            "updated_at",
            "days_until_expiry",
            "expiry_state",
        ]
        read_only_fields = ["id", "recorded_by", "created_at", "updated_at"]

    def validate(self, attrs):
        _clean_mirror(
            self.instance,
            attrs,
            ["certificate_number", "medical_class", "restrictions", "issued_on", "expires_on"],
            MedicalCertificate,
        )
        return attrs


class TypeRatingSerializer(_CredentialSerializer):
    aircraft_type_code = serializers.CharField(source="aircraft_type.code", read_only=True)
    proficiency_state = serializers.SerializerMethodField()

    class Meta(_CredentialSerializer.Meta):
        model = TypeRating
        fields = [
            "id",
            "pilot",
            "pilot_name",
            "pilot_email",
            "aircraft_type",
            "aircraft_type_code",
            "rating_reference",
            "proficiency_check_due",
            "check_reference",
            "issued_on",
            "expires_on",
            "authority",
            "reference",
            "notes",
            "revoked",
            "recorded_by",
            "created_at",
            "updated_at",
            "days_until_expiry",
            "expiry_state",
            "proficiency_state",
        ]
        read_only_fields = ["id", "recorded_by", "created_at", "updated_at"]

    def get_proficiency_state(self, obj) -> str:
        return obj.proficiency_state()

    def validate(self, attrs):
        _clean_mirror(
            self.instance,
            attrs,
            ["aircraft_type", "proficiency_check_due", "issued_on", "expires_on"],
            TypeRating,
        )
        return attrs


class ComplianceRequirementSerializer(serializers.ModelSerializer):
    evidence_count = serializers.SerializerMethodField()
    coverage_state = serializers.CharField(read_only=True)

    class Meta:
        model = ComplianceRequirement
        fields = [
            "id",
            "code",
            "title",
            "description",
            "authority",
            "category",
            "mandatory",
            "evidence_count",
            "coverage_state",
        ]
        read_only_fields = ["id", "evidence_count", "coverage_state"]

    def get_evidence_count(self, obj) -> int:
        return obj.evidence.count()


class RequirementEvidenceSerializer(serializers.ModelSerializer):
    requirement_code = serializers.CharField(source="requirement.code", read_only=True)
    verified_by_name = serializers.SerializerMethodField()

    class Meta:
        model = RequirementEvidence
        fields = [
            "id",
            "requirement",
            "requirement_code",
            "source_type",
            "source_id",
            "note",
            "verified_by",
            "verified_by_name",
            "verified_on",
            "recorded_by",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "requirement_code",
            "verified_by_name",
            "recorded_by",
            "created_at",
        ]

    def get_verified_by_name(self, obj) -> str:
        if obj.verified_by is None:
            return ""
        return obj.verified_by.get_full_name() or obj.verified_by.email
