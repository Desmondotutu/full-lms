"""
DRF serializers for Gradebook models (TG-2.4).
"""
from rest_framework import serializers

from accounts.api.serializers import avatar_url_for
from academic.models import (
    AssessmentComponent, GradeCategory, GradebookSettings, GradeHistory,
    ScoreEntry, GradeRecord, GradingScale, GradePoint,
)


class AssessmentComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentComponent
        fields = [
            "id", "course_offering", "name", "description",
            "max_score", "weight", "order",
            "category", "hidden", "is_extra_credit", "is_offline", "due_at",
            "scorm_package",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "scorm_package", "created_at", "updated_at"]


class ScoreEntrySerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    avatar_url = serializers.SerializerMethodField()
    component_name = serializers.CharField(
        source="component.name", read_only=True
    )

    class Meta:
        model = ScoreEntry
        fields = [
            "id", "student", "student_name", "avatar_url", "component", "component_name",
            "earned_score", "status", "notes",
            "raw_earned_score", "is_overridden", "override_reason",
            "is_excluded", "is_locked", "is_hidden",
            "is_posted", "posted_at",
            "is_moderated", "moderated_by", "moderated_at",
            "graded_by", "graded_at", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "moderated_at", "graded_at", "created_at", "updated_at",
            "posted_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)


class GradeCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = GradeCategory
        fields = [
            "id", "course_offering", "parent", "name", "aggregation",
            "weight", "keep_highest", "drop_lowest", "aggregate_only_graded",
            "hidden", "order", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class GradebookSettingsSerializer(serializers.ModelSerializer):
    """Gradebook settings plus the offering's overall-grade fields.

    ``overall_grade_mode`` / ``overall_grade_formula`` live on
    CourseOffering (E11) but are edited from the gradebook, so they are
    proxied here and validated on save — an Advanced Formula with
    unknown references is rejected.
    """

    overall_grade_mode = serializers.ChoiceField(
        choices=["weighted", "points", "advanced"], required=False,
    )
    overall_grade_formula = serializers.CharField(
        required=False, allow_blank=True,
    )
    show_overall_grade_to_students = serializers.BooleanField(required=False)

    class Meta:
        model = GradebookSettings
        fields = [
            "id", "course_offering", "aggregation", "auto_zero_enabled",
            "overall_grade_mode", "overall_grade_formula",
            "show_overall_grade_to_students", "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        offering = instance.course_offering
        data["overall_grade_mode"] = offering.overall_grade_mode
        data["overall_grade_formula"] = offering.overall_grade_formula
        data["show_overall_grade_to_students"] = (
            offering.show_overall_grade_to_students
        )
        return data

    def validate(self, attrs):
        offering = attrs.get("course_offering") or (
            self.instance.course_offering if self.instance else None
        )
        mode = attrs.get("overall_grade_mode") or (
            offering.overall_grade_mode if offering else "weighted"
        )
        formula = attrs.get("overall_grade_formula")
        if formula is None:
            formula = offering.overall_grade_formula if offering else ""
        if mode == "advanced":
            if not (formula or "").strip():
                raise serializers.ValidationError({
                    "overall_grade_formula":
                        "Advanced formula mode needs a formula.",
                })
            if offering is not None and offering.pk:
                from django.core.exceptions import ValidationError as DjangoVE

                from academic.services.gradebook_service import (
                    validate_overall_formula,
                )
                try:
                    validate_overall_formula(offering, formula)
                except DjangoVE as exc:
                    raise serializers.ValidationError({
                        "overall_grade_formula": exc.messages,
                    })
        return attrs

    def _save_offering_fields(self, offering, validated_data):
        changed = []
        for field in ("overall_grade_mode", "overall_grade_formula",
                      "show_overall_grade_to_students"):
            if field in validated_data:
                setattr(offering, field, validated_data.pop(field))
                changed.append(field)
        if changed:
            offering.full_clean()
            offering.save(update_fields=changed + ["updated_at"])

    def create(self, validated_data):
        offering = validated_data["course_offering"]
        self._save_offering_fields(offering, validated_data)
        instance, _created = GradebookSettings.objects.update_or_create(
            course_offering=offering, defaults=validated_data,
        )
        return instance

    def update(self, instance, validated_data):
        validated_data.pop("course_offering", None)
        self._save_offering_fields(instance.course_offering, validated_data)
        return super().update(instance, validated_data)


class GradeHistorySerializer(serializers.ModelSerializer):
    changed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = GradeHistory
        fields = [
            "id", "course_offering", "student", "component", "action",
            "old_score", "new_score", "old_status", "new_status",
            "reason", "changed_by", "changed_by_name", "created_at",
        ]
        read_only_fields = fields

    def get_changed_by_name(self, obj):
        return obj.changed_by.get_full_name() if obj.changed_by else None


class GradeRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    avatar_url = serializers.SerializerMethodField()
    course_code = serializers.CharField(
        source="course_offering.course.code", read_only=True
    )

    class Meta:
        model = GradeRecord
        fields = [
            "id", "student", "student_name", "avatar_url", "course_offering",
            "course_code", "total_score", "letter_grade",
            "grading_scale_name", "state", "version",
            "corrected_from", "correction_reason",
            "published_at", "published_by",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "published_at", "created_at", "updated_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)


class GradePointSerializer(serializers.ModelSerializer):
    class Meta:
        model = GradePoint
        fields = [
            "id", "grading_scale", "letter_grade", "grade_point",
            "min_percentage", "max_percentage", "is_passing", "sort_order",
        ]


class GradingScaleSerializer(serializers.ModelSerializer):
    grade_points = GradePointSerializer(many=True, read_only=True)

    class Meta:
        model = GradingScale
        fields = [
            "id", "institution", "name", "description",
            "scale_type", "is_default", "grade_points",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
