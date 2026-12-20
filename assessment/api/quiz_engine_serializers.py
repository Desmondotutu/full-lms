"""Serializers for Phase 2 quiz slot, override, rule and attempt-slot APIs."""
from rest_framework import serializers

from assessment.models import (
    AssessmentAccessRule,
    AssessmentAttemptSlot,
    AssessmentFeedbackBand,
    AssessmentOverride,
    AssessmentSlot,
)


class AssessmentSlotSerializer(serializers.ModelSerializer):
    question_title = serializers.CharField(
        source="question_version.question.title", read_only=True,
    )
    question_type = serializers.CharField(
        source="question_version.question.question_type", read_only=True,
    )

    class Meta:
        model = AssessmentSlot
        fields = [
            "id", "assessment", "section", "slot_number", "page",
            "display_number", "require_previous", "max_mark",
            "reference_mode", "question_version", "bank_entry",
            "set_reference", "random_count", "sort_order",
            "question_title", "question_type", "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def validate(self, attrs):
        from django.core.exceptions import ValidationError as DjangoValidationError
        instance = self.instance or AssessmentSlot()
        for attr, value in attrs.items():
            setattr(instance, attr, value)
        try:
            instance.full_clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs


class AssessmentFeedbackBandSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentFeedbackBand
        fields = [
            "id", "assessment", "min_grade_pct", "max_grade_pct",
            "feedback", "feedback_format", "sort_order",
        ]
        read_only_fields = ["id"]


class AssessmentOverrideSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentOverride
        fields = [
            "id", "assessment", "user", "group", "open_at", "close_at",
            "due_date", "time_limit_minutes", "max_attempts", "access_code",
            "reason", "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def validate(self, attrs):
        user = attrs.get("user", getattr(self.instance, "user", None))
        group = attrs.get("group", getattr(self.instance, "group", None))
        if not user and not group:
            raise serializers.ValidationError("An override needs a user or a group.")
        if user and group:
            raise serializers.ValidationError(
                "An override applies to a user or a group, not both."
            )
        return attrs


class AssessmentAccessRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentAccessRule
        fields = [
            "id", "assessment", "rule_type", "config", "enabled",
            "reason", "sort_order",
        ]
        read_only_fields = ["id"]


class AssessmentAttemptSlotSerializer(serializers.ModelSerializer):
    question_type = serializers.CharField(
        source="question_version.question.question_type", read_only=True,
    )

    class Meta:
        model = AssessmentAttemptSlot
        fields = [
            "id", "attempt", "slot_number", "page", "question_version",
            "question_type", "max_mark", "question_attempt", "sort_order",
            "created_at",
        ]
        read_only_fields = fields
