"""Serializers for the Phase 1 question bank and question engine."""
from rest_framework import serializers

from assessment.models import (
    QuestionAnswer,
    QuestionAttempt,
    QuestionAttemptStep,
    QuestionAttemptStepData,
    QuestionBankEntry,
    QuestionHint,
    QuestionReference,
    QuestionSetReference,
    QuestionUsage,
)


class QuestionBankEntrySerializer(serializers.ModelSerializer):
    question_title = serializers.CharField(source="question.title", read_only=True)
    question_type = serializers.CharField(
        source="question.question_type", read_only=True,
    )

    class Meta:
        model = QuestionBankEntry
        fields = [
            "id", "category", "idnumber", "question", "question_title",
            "question_type", "owner", "next_version", "status",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "owner", "next_version", "created_at", "updated_at"]


class QuestionAnswerSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionAnswer
        fields = [
            "id", "question_version", "answer", "answer_format",
            "fraction", "feedback", "feedback_format", "sort_order",
        ]


class QuestionHintSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionHint
        fields = [
            "id", "question_version", "order", "text", "text_format",
            "show_num_correct", "clear_wrong", "options",
        ]


class QuestionReferenceSerializer(serializers.ModelSerializer):
    resolved_version = serializers.SerializerMethodField()

    class Meta:
        model = QuestionReference
        fields = [
            "id", "using_context_type", "using_context_id", "component",
            "area", "item_id", "bank_entry", "version_policy",
            "question_version", "resolved_version", "sort_order",
            "created_at",
        ]
        read_only_fields = ["id", "resolved_version", "created_at"]

    def get_resolved_version(self, obj) -> int | None:
        version = obj.resolve_version()
        return version.id if version is not None else None


class QuestionSetReferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionSetReference
        fields = [
            "id", "using_context_type", "using_context_id", "component",
            "area", "item_id", "source_category", "filter_condition",
            "count", "sort_order", "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class QuestionAttemptStepDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionAttemptStepData
        fields = ["id", "name", "value"]


class QuestionAttemptStepSerializer(serializers.ModelSerializer):
    data = QuestionAttemptStepDataSerializer(many=True, read_only=True)

    class Meta:
        model = QuestionAttemptStep
        fields = [
            "id", "attempt", "sequence_number", "state", "action",
            "fraction", "user", "time_created", "response", "data",
        ]
        read_only_fields = fields


class QuestionAttemptSerializer(serializers.ModelSerializer):
    steps = QuestionAttemptStepSerializer(many=True, read_only=True)

    class Meta:
        model = QuestionAttempt
        fields = [
            "id", "usage", "slot", "question_version", "variant",
            "behaviour", "max_mark", "min_fraction", "max_fraction",
            "flagged", "current_state", "final_fraction", "steps",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "current_state", "final_fraction", "created_at", "updated_at",
        ]


class QuestionUsageSerializer(serializers.ModelSerializer):
    question_attempts = QuestionAttemptSerializer(many=True, read_only=True)

    class Meta:
        model = QuestionUsage
        fields = [
            "id", "context_type", "context_id", "component", "behaviour",
            "created_by", "question_attempts", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]
