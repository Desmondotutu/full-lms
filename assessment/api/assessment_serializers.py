"""
Serializers for TG-3.2: Assessment Delivery API.
"""
from rest_framework import serializers
from assessment.models import (
    Assessment,
    AssessmentSection,
    AssessmentSectionQuestion,
    AssessmentAccommodation,
    AssessmentAttempt,
    AttemptSnapshot,
    AttemptAnswer,
    AttemptAutosave,
    SubmissionReceipt,
)


# ── Assessment ─────────────────────────────────────────────────────────────────

class AssessmentSectionQuestionSerializer(serializers.ModelSerializer):
    question_title = serializers.CharField(source="question_version.question.title", read_only=True)
    question_type = serializers.CharField(source="question_version.question.question_type", read_only=True)
    effective_points = serializers.DecimalField(max_digits=7, decimal_places=2, read_only=True)

    class Meta:
        model = AssessmentSectionQuestion
        fields = [
            "id", "section", "question_version", "order",
            "override_points", "effective_points",
            "question_title", "question_type",
        ]
        read_only_fields = ["id"]


class AssessmentSectionSerializer(serializers.ModelSerializer):
    assigned_questions = AssessmentSectionQuestionSerializer(many=True, read_only=True)
    question_count = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentSection
        fields = [
            "id", "assessment", "title", "description", "instructions",
            "order", "time_limit_minutes", "randomize_questions",
            "pool_count", "page_breaks", "assigned_questions", "question_count",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_question_count(self, obj) -> int:
        return obj.assigned_questions.count()


class AssessmentListSerializer(serializers.ModelSerializer):
    section_count = serializers.SerializerMethodField()

    class Meta:
        model = Assessment
        fields = [
            "id", "course_offering", "title", "description",
            "time_limit_minutes", "navigation_mode", "max_attempts",
            "total_points", "passing_score_pct", "status",
            "section_count", "deadline", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_section_count(self, obj) -> int:
        return obj.sections.count()


class AssessmentSerializer(serializers.ModelSerializer):
    sections = AssessmentSectionSerializer(many=True, read_only=True)
    created_by_name = serializers.CharField(source="created_by.get_full_name", read_only=True)
    # Access code (row #29): write-only — never leaked to any client
    access_code = serializers.CharField(
        write_only=True, required=False, allow_blank=True, max_length=32,
    )
    requires_access_code = serializers.SerializerMethodField()

    class Meta:
        model = Assessment
        fields = [
            "id", "course_offering", "title", "description", "instructions",
            "time_limit_minutes", "navigation_mode", "allow_backtracking",
            "max_attempts", "cooldown_minutes", "deadline",
            "total_points", "passing_score_pct",
            "show_results_after", "show_correct_answers",
            "shuffle_questions", "shuffle_options",
            "access_code", "requires_access_code",
            "anonymous_grading", "peer_review_enabled", "peer_review_count",
            "status", "sections",
            "created_by", "created_by_name",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "total_points", "created_by", "created_by_name",
            "created_at", "updated_at",
        ]

    def get_requires_access_code(self, obj) -> bool:
        return bool((obj.access_code or "").strip())


# ── Accommodations ────────────────────────────────────────────────────────────

class AssessmentAccommodationSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    approved_by_name = serializers.CharField(source="approved_by.get_full_name", read_only=True)

    class Meta:
        model = AssessmentAccommodation
        fields = [
            "id", "assessment", "student", "student_name",
            "accommodation_type", "value", "reason",
            "approved_by", "approved_by_name", "approved_at",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


# ── Attempt ────────────────────────────────────────────────────────────────────

class AttemptAnswerSerializer(serializers.ModelSerializer):
    question_stem = serializers.SerializerMethodField()

    class Meta:
        model = AttemptAnswer
        fields = [
            "id", "attempt", "question_version",
            "section_order", "question_order",
            "answer_data", "status",
            "time_spent_seconds", "save_version",
            "last_saved_at", "question_stem",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "save_version", "last_saved_at", "created_at", "updated_at"]

    def get_question_stem(self, obj) -> str | None:
        if obj.question_version and obj.question_version.content:
            return obj.question_version.content.get("stem", "")
        return None


class AttemptSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptSnapshot
        fields = [
            "id", "attempt", "assessment_data", "randomization_seed",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class SubmissionReceiptSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubmissionReceipt
        fields = [
            "id", "attempt", "receipt_id", "submitted_at",
            "sections_completed", "total_questions",
            "questions_answered", "questions_flagged",
            "time_spent_total_seconds",
            "email_sent", "email_sent_at",
        ]
        read_only_fields = ["id", "receipt_id", "submitted_at"]


class AssessmentAttemptListSerializer(serializers.ModelSerializer):
    assessment_title = serializers.CharField(source="assessment.title", read_only=True)
    answers_count = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentAttempt
        fields = [
            "id", "assessment", "assessment_title", "student",
            "attempt_number", "status",
            "started_at", "deadline_at", "last_activity_at",
            "total_score", "percentage", "passed",
            "answers_count", "submitted_at",
        ]
        read_only_fields = ["id"]

    def get_answers_count(self, obj) -> int:
        return obj.answers.count()


class AssessmentAttemptSerializer(serializers.ModelSerializer):
    answers = AttemptAnswerSerializer(many=True, read_only=True)
    snapshot = AttemptSnapshotSerializer(read_only=True)
    receipt = SubmissionReceiptSerializer(read_only=True)
    remaining_seconds = serializers.IntegerField(read_only=True)
    is_timed_out = serializers.BooleanField(read_only=True)

    class Meta:
        model = AssessmentAttempt
        fields = [
            "id", "assessment", "student", "attempt_number",
            "started_at", "deadline_at", "last_activity_at",
            "accumulated_time_seconds", "grace_period_minutes",
            "current_section_order", "current_question_order",
            "status", "submitted_at", "idempotency_key",
            "total_score", "percentage", "passed",
            "remaining_seconds", "is_timed_out",
            "answers", "snapshot", "receipt",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "started_at", "submitted_at", "idempotency_key",
            "total_score", "percentage", "passed",
            "remaining_seconds", "is_timed_out",
            "created_at", "updated_at",
        ]


class AttemptAutosaveSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttemptAutosave
        fields = [
            "id", "attempt", "idempotency_key",
            "saved_state", "answers_saved",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]
