"""Serializers for Phase 3 Assignment and Lesson activities."""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.urls import reverse
from rest_framework import serializers

from academic.models import (
    Assignment,
    AssignmentExtension,
    AssignmentFile,
    AssignmentGrade,
    AssignmentSubmission,
    Lesson,
    LessonAnswer,
    LessonAttempt,
    LessonOverride,
    LessonPage,
)
from academic.services.assignment_service import is_assignment_staff

STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")


def _run_model_clean(serializer, attrs):
    instance = serializer.instance or serializer.Meta.model()
    for attr, value in attrs.items():
        setattr(instance, attr, value)
    try:
        instance.clean()
    except DjangoValidationError as exc:
        raise serializers.ValidationError(exc.message_dict)


class AssignmentSerializer(serializers.ModelSerializer):
    # P0a: attached rubric(s) — ``rubric`` is the first attached rubric
    # ({"id", "title"} or null), ``rubrics`` lists all attached.
    rubric = serializers.SerializerMethodField()
    rubrics = serializers.SerializerMethodField()

    class Meta:
        model = Assignment
        fields = [
            "id", "offering", "title", "intro", "is_published",
            "open_at", "due_at", "cutoff_at", "grading_due_at",
            "max_grade", "pass_grade", "grade_component",
            "submission_drafts_allowed", "max_attempts", "allow_reopen",
            "submission_statement_enabled", "statement_text",
            "group_submission", "group_set", "require_all_members_submit",
            "originality_check_enabled",
            "blind_marking", "class_conversations_enabled",
            "hide_grader", "marking_workflow",
            "rubric", "rubrics",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def _attached_rubrics(self, obj):
        if obj.pk is None:
            return []
        return [
            {"id": r.id, "title": r.title}
            for r in obj.rubrics.filter(is_active=True).order_by("id")
        ]

    def get_rubric(self, obj):
        rubrics = self._attached_rubrics(obj)
        return rubrics[0] if rubrics else None

    def get_rubrics(self, obj):
        return self._attached_rubrics(obj)

    def validate(self, attrs):
        _run_model_clean(self, attrs)
        return attrs


class AssignmentFileSerializer(serializers.ModelSerializer):
    filename = serializers.CharField(source="original_name", read_only=True)
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = AssignmentFile
        fields = [
            "id", "kind", "filename", "content_type", "size",
            "download_url", "created_at",
        ]
        read_only_fields = fields

    def get_download_url(self, obj):
        return reverse("assignment-file-download", kwargs={"pk": obj.pk})


class AssignmentSubmissionSerializer(serializers.ModelSerializer):
    student = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    group = serializers.SerializerMethodField()
    awaiting_members = serializers.SerializerMethodField()
    anonymous_id = serializers.SerializerMethodField()
    attachments = AssignmentFileSerializer(many=True, read_only=True)
    receipt = serializers.SerializerMethodField()

    class Meta:
        model = AssignmentSubmission
        fields = [
            "id", "assignment", "student", "student_name", "group",
            "anonymous_id", "attempt_number", "status", "is_latest",
            "text_content", "files", "attachments", "submitted_at", "is_late",
            "receipt",
            "awaiting_members", "reopened_at",
            "created_at", "updated_at",
        ]
        read_only_fields = fields

    def _is_blind_for_request(self, obj):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        assignment = obj.assignment
        if not assignment.blind_marking:
            return False
        if user.role in ("institution_admin", "platform_admin"):
            return False
        if user.role == "student" or not is_assignment_staff(user, assignment):
            return False
        if assignment.grades.filter(
            submission=obj, workflow_state="released",
        ).exists():
            return False
        return True

    def get_student(self, obj):
        if self._is_blind_for_request(obj):
            return None
        return obj.student_id

    def get_student_name(self, obj):
        if self._is_blind_for_request(obj):
            return None
        return obj.student.get_full_name() or obj.student.email

    def get_group(self, obj):
        if self._is_blind_for_request(obj):
            return None
        return obj.group_id

    def get_anonymous_id(self, obj):
        return f"Anon #{obj.id}" if self._is_blind_for_request(obj) else None

    def get_receipt(self, obj):
        receipt = getattr(obj, "receipt", None)
        if receipt is None:
            return None
        return {
            "id": receipt.id,
            "receipt_id": receipt.receipt_id,
            "submitted_at": receipt.submitted_at,
        }

    def get_awaiting_members(self, obj):
        if obj.group_id:
            return obj.members.filter(submitted=False).count()
        return 0


class AssignmentGradeSerializer(serializers.ModelSerializer):
    student = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    grader = serializers.SerializerMethodField()
    grader_name = serializers.SerializerMethodField()
    feedback_attachments = AssignmentFileSerializer(many=True, read_only=True)

    class Meta:
        model = AssignmentGrade
        fields = [
            "id", "assignment", "submission", "student", "student_name",
            "grader", "grader_name", "raw_grade", "penalty_pct",
            "final_grade", "feedback_comment", "feedback_files",
            "rubric_scores",
            "feedback_attachments",
            "workflow_state", "marked_at", "released_at",
            "created_at", "updated_at",
        ]
        read_only_fields = fields

    def _requester(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    def _blind_for_request(self, obj):
        user = self._requester()
        if not user or not getattr(user, "is_authenticated", False):
            return False
        assignment = obj.assignment
        if not assignment.blind_marking:
            return False
        if user.role in ("institution_admin", "platform_admin"):
            return False
        if user.role == "student" or not is_assignment_staff(user, assignment):
            return False
        return obj.workflow_state != "released"

    def _hide_grader(self, obj):
        user = self._requester()
        if not user or not getattr(user, "is_authenticated", False):
            return False
        return bool(
            obj.assignment.hide_grader
            and (user.role == "student" or not is_assignment_staff(user, obj.assignment))
        )

    def get_student(self, obj):
        return None if self._blind_for_request(obj) else obj.student_id

    def get_student_name(self, obj):
        if self._blind_for_request(obj):
            return f"Anon #{obj.submission_id}"
        return obj.student.get_full_name() or obj.student.email

    def get_grader(self, obj):
        return None if self._hide_grader(obj) else obj.grader_id

    def get_grader_name(self, obj):
        if self._hide_grader(obj) or obj.grader is None:
            return None
        return obj.grader.get_full_name() or obj.grader.email


class AssignmentExtensionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssignmentExtension
        fields = [
            "id", "assignment", "student", "new_due_at", "reason",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]


class LessonSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    requires_password = serializers.SerializerMethodField()
    page_count = serializers.SerializerMethodField()

    class Meta:
        model = Lesson
        fields = [
            "id", "offering", "title", "intro", "status",
            "practice", "password", "requires_password", "depends_on",
            "grade_enabled", "max_grade", "pass_grade", "max_attempts",
            "use_max_grade", "time_limit_minutes",
            "available_at", "deadline_at", "allow_review", "progress_bar",
            "min_questions", "page_count", "created_by",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def get_requires_password(self, obj):
        return bool(obj.password)

    def get_page_count(self, obj):
        return obj.pages.count()

    def validate(self, attrs):
        _run_model_clean(self, attrs)
        return attrs


class LessonAnswerStaffSerializer(serializers.ModelSerializer):
    class Meta:
        model = LessonAnswer
        fields = [
            "id", "page", "answer", "response", "grade_fraction",
            "jump_type", "jump_to", "sort_order",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        page = attrs.get("page") or getattr(self.instance, "page", None)
        if page is None:
            raise serializers.ValidationError({"page": "This field is required."})
        _run_model_clean(self, attrs)
        return attrs


class LessonPageSerializer(serializers.ModelSerializer):
    answers = serializers.SerializerMethodField()

    class Meta:
        model = LessonPage
        fields = [
            "id", "lesson", "title", "page_type", "content", "order",
            "prev_page", "next_page", "points", "options", "answers",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def _is_staff(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        return user.role in STAFF_ROLES or (
            self.instance is not None
            and self.instance.lesson.offering.instructor_id == user.id
        )

    def get_answers(self, obj):
        if self._is_staff():
            return LessonAnswerStaffSerializer(obj.answers.all(), many=True).data
        return [
            {"id": a.id, "answer": a.answer, "sort_order": a.sort_order}
            for a in obj.answers.all()
        ]

    def validate(self, attrs):
        _run_model_clean(self, attrs)
        return attrs


class LessonAttemptSerializer(serializers.ModelSerializer):
    state = serializers.SerializerMethodField()

    class Meta:
        model = LessonAttempt
        fields = [
            "id", "lesson", "student", "attempt_number", "status",
            "current_page", "started_at", "deadline_at", "completed_at",
            "score", "max_score", "passed", "time_spent_seconds", "state",
        ]
        read_only_fields = fields

    def get_state(self, obj):
        from academic.services.lesson_service import lesson_attempt_state
        return lesson_attempt_state(obj)


class LessonOverrideSerializer(serializers.ModelSerializer):
    class Meta:
        model = LessonOverride
        fields = [
            "id", "lesson", "user", "time_limit_minutes", "max_attempts",
            "allow_review", "reason", "created_by", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]
