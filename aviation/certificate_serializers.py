"""
Certificate lifecycle serializers (Phase 3, Sprint 16).

Presentation only. Two rules the serializers enforce on their own because
DRF will not do it for us:

1. **A non-nullable FK to ``settings.AUTH_USER_MODEL`` is inferred
   ``required=True``.** Every actor field here is server-filled (the request's
   user), so it must declare ``required=False`` or the client is asked to send
   the actor it is being told not to choose.
2. **``Model.clean()`` is never called by DRF**, so an invariant enforced only
   there is enforced nowhere over the API. The scope/field coherence rule
   (a "course" template must name a course) is mirrored in ``validate``.
"""

from __future__ import annotations

from rest_framework import serializers

from aviation.certificate_models import (
    Certificate,
    CertificateRun,
    CertificateStageEvent,
    CertificateTemplate,
    ExaminerResult,
)


def _hex_colour(value: str) -> str:
    value = (value or "").strip()
    if not value.startswith("#") or len(value) not in (4, 7, 9):
        raise serializers.ValidationError("Use a hex colour such as #1e3a8a.")
    try:
        int(value[1:], 16)
    except ValueError:
        raise serializers.ValidationError("Use a hex colour such as #1e3a8a.")
    return value


class CertificateTemplateSerializer(serializers.ModelSerializer):
    """The branded body. Course-scoped templates must name their course."""

    created_by = serializers.PrimaryKeyRelatedField(
        read_only=True,
        required=False,
    )
    scope_display = serializers.CharField(source="get_scope_display", read_only=True)
    logo_url = serializers.SerializerMethodField()
    seal_url = serializers.SerializerMethodField()

    class Meta:
        model = CertificateTemplate
        fields = [
            "id",
            "institution",
            "course",
            "name",
            "scope",
            "scope_display",
            "authority",
            "body_template",
            "primary_color",
            "accent_color",
            "background_color",
            "font_family",
            "logo",
            "seal",
            "logo_url",
            "seal_url",
            "is_default",
            "is_active",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_logo_url(self, obj):
        return obj.logo.url if obj.logo else None

    def get_seal_url(self, obj):
        return obj.seal.url if obj.seal else None

    def validate(self, attrs):
        scope = attrs.get("scope", getattr(self.instance, "scope", None))
        course = attrs.get("course", getattr(self.instance, "course", None))
        authority = attrs.get(
            "authority",
            getattr(self.instance, "authority", "") or "",
        )
        # DRF never calls Model.clean(), so a scope/field mismatch would
        # otherwise save happily and produce an unusable template.
        if scope == CertificateTemplate.SCOPE_COURSE and course is None:
            raise serializers.ValidationError(
                {"course": "A course-scoped template must name its course."}
            )
        if scope == CertificateTemplate.SCOPE_PROGRAM and course is None:
            raise serializers.ValidationError(
                {"course": "A program-scoped template must name its program."}
            )
        if scope == CertificateTemplate.SCOPE_AUTHORITY and not authority:
            raise serializers.ValidationError(
                {"authority": "An authority-scoped template must name an authority."}
            )
        return attrs

    def validate_primary_color(self, value):
        return _hex_colour(value)

    def validate_accent_color(self, value):
        return _hex_colour(value)

    def validate_background_color(self, value):
        return _hex_colour(value)


class ExaminerResultSerializer(serializers.ModelSerializer):
    examiner = serializers.PrimaryKeyRelatedField(read_only=True, required=False)
    examiner_name = serializers.SerializerMethodField()

    class Meta:
        model = ExaminerResult
        fields = [
            "id",
            "run",
            "examiner",
            "examiner_name",
            "outcome",
            "score",
            "notes",
            "recorded_at",
        ]
        read_only_fields = ["run", "recorded_at"]

    def get_examiner_name(self, obj):
        return (obj.examiner.get_full_name() or obj.examiner.email) if obj.examiner else None


class CertificateStageEventSerializer(serializers.ModelSerializer):
    actor = serializers.PrimaryKeyRelatedField(read_only=True, required=False)
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = CertificateStageEvent
        fields = [
            "id",
            "run",
            "from_stage",
            "to_stage",
            "action",
            "actor",
            "actor_name",
            "note",
            "created_at",
        ]
        read_only_fields = ["run", "created_at"]

    def get_actor_name(self, obj):
        return (obj.actor.get_full_name() or obj.actor.email) if obj.actor else None


class CertificateRunSerializer(serializers.ModelSerializer):
    """A run, as the workflow desk sees it."""

    enrollment = serializers.PrimaryKeyRelatedField(read_only=True)
    template = serializers.PrimaryKeyRelatedField(
        read_only=True,
        required=False,
    )
    results = ExaminerResultSerializer(many=True, read_only=True)
    events = CertificateStageEventSerializer(many=True, read_only=True)
    student_name = serializers.SerializerMethodField()
    course_title = serializers.SerializerMethodField()
    stage_display = serializers.CharField(source="get_stage_display", read_only=True)
    state_display = serializers.CharField(source="get_state_display", read_only=True)

    class Meta:
        model = CertificateRun
        fields = [
            "id",
            "enrollment",
            "student_name",
            "course_title",
            "template",
            "stage",
            "stage_display",
            "stage_index",
            "state",
            "state_display",
            "attempt",
            "pass_threshold",
            "final_score",
            "blocked_reason",
            "remediation_of",
            "requested_by",
            "approved_by",
            "approved_at",
            "completed_at",
            "created_at",
            "results",
            "events",
        ]
        read_only_fields = [
            "enrollment",
            "stage",
            "state",
            "attempt",
            "final_score",
            "blocked_reason",
            "remediation_of",
            "requested_by",
            "approved_by",
            "approved_at",
            "completed_at",
            "created_at",
        ]

    def get_student_name(self, obj):
        student = obj.enrollment.student
        return student.get_full_name() or student.email

    def get_course_title(self, obj):
        return obj.enrollment.course_offering.course.title


class CertificateRunRequestSerializer(serializers.Serializer):
    """Open a run: enrollment, optional template, optional threshold."""

    enrollment = serializers.IntegerField()
    template = serializers.IntegerField(required=False, allow_null=True)
    pass_threshold = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        default="70",
        min_value=0,
        max_value=100,
    )


class ExaminerResultRequestSerializer(serializers.Serializer):
    """
    The examiner's verdict.

    Deliberately loose. The *vocabulary* of a result — is "maybe" an outcome, is
    150 a score, does a fail need a number — is owned by the service so that it
    refuses with a coded 409 the desk can act on. A DRF field error would be a
    bare 400 with a generic message and no ``code``.
    """

    outcome = serializers.CharField()
    score = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class CertificateApproveSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, default="")


class CertificateGenerateSerializer(serializers.Serializer):
    use_esign_bridge = serializers.BooleanField(required=False, default=False)


class RevokeSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class TemplatePreviewSerializer(serializers.Serializer):
    """Render a template's fields without issuing anything."""

    template = serializers.IntegerField()
    enrollment = serializers.IntegerField(required=False, allow_null=True)


class CertificateVerifySerializer(serializers.Serializer):
    """What a stranger is told about a certificate code."""

    found = serializers.BooleanField()
    valid = serializers.BooleanField()
    certificate_number = serializers.CharField(required=False)
    holder = serializers.CharField(required=False)
    course = serializers.CharField(required=False)
    institution = serializers.CharField(required=False)
    issued_at = serializers.CharField(required=False)
    signature_method = serializers.CharField(required=False)
    signing_identity = serializers.CharField(required=False)
    revoked = serializers.BooleanField(required=False)
    revocation_reason = serializers.CharField(required=False)
    # Sprint 24 — anchoring. Absent entirely for unanchored certificates.
    anchor = serializers.DictField(required=False)
    detail = serializers.CharField()


class CertificateSerializer(serializers.ModelSerializer):
    certificate_number = serializers.CharField(read_only=True)
    verification_code = serializers.CharField(read_only=True)
    verification_url = serializers.SerializerMethodField()
    signature_method_display = serializers.CharField(
        source="get_signature_method_display",
        read_only=True,
    )
    has_pdf = serializers.SerializerMethodField()
    has_docx = serializers.SerializerMethodField()

    class Meta:
        model = Certificate
        fields = [
            "id",
            "run",
            "certificate_number",
            "verification_code",
            "verification_url",
            "signature_method",
            "signature_method_display",
            "signing_identity",
            "signed_at",
            "issued_at",
            "revoked_at",
            "revocation_reason",
            "is_revoked",
            "has_pdf",
            "has_docx",
        ]
        read_only_fields = fields

    def get_verification_url(self, obj):
        from aviation.services.certificates import verification_url

        return verification_url(obj.verification_code)

    def get_has_pdf(self, obj):
        return bool(obj.pdf)

    def get_has_docx(self, obj):
        return bool(obj.docx)
