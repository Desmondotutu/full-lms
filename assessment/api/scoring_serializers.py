"""
Serializers for TG-3.3: Scoring, Marking, and Appeals API.
"""
from rest_framework import serializers
from assessment.models import (
    ObjectiveAnswerKey,
    Rubric,
    RubricCriterion,
    ManualMarking,
    ManualMarkingQueue,
    ModerationAction,
    GradeAppeal,
)


# ── Answer Keys ───────────────────────────────────────────────────────────────

class ObjectiveAnswerKeySerializer(serializers.ModelSerializer):
    question_title = serializers.CharField(source="question_version.question.title", read_only=True)

    class Meta:
        model = ObjectiveAnswerKey
        fields = [
            "id", "question_version", "question_title",
            "correct_answer", "partial_credit_rules", "explanation",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


# ── Rubrics ────────────────────────────────────────────────────────────────────

class RubricCriterionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RubricCriterion
        fields = [
            "id", "rubric", "name", "description",
            "max_score", "weight", "sort_order", "levels",
        ]
        read_only_fields = ["id"]


class RubricListSerializer(serializers.ModelSerializer):
    criteria_count = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source="created_by.get_full_name", read_only=True)

    class Meta:
        model = Rubric
        fields = [
            "id", "title", "description", "assessment",
            "question_version", "assignment", "total_max_score", "is_active",
            "criteria_count", "created_by", "created_by_name",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_criteria_count(self, obj) -> int:
        return obj.criteria.count()


class RubricCriterionNestedSerializer(serializers.ModelSerializer):
    """Criterion as nested inside a rubric payload (writable).

    ``rubric`` is read-only here: the parent rubric owns the link, so a
    client creating a rubric with criteria does not (and cannot) point
    a criterion at a different rubric.
    """

    rubric = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = RubricCriterion
        fields = [
            "id", "rubric", "name", "description",
            "max_score", "weight", "sort_order", "levels",
        ]
        read_only_fields = ["id"]


class RubricSerializer(serializers.ModelSerializer):
    # Writable nested criteria (P0a): POST/PATCH a rubric together with
    # its criteria (incl. levels JSON) in one payload. On update, a
    # supplied ``criteria`` list is the full desired set: items with a
    # matching ``id`` are updated in place, new items are created, and
    # omitted existing criteria are deleted. Omitting ``criteria``
    # entirely leaves existing criteria untouched.
    criteria = RubricCriterionNestedSerializer(many=True, required=False)
    created_by_name = serializers.CharField(source="created_by.get_full_name", read_only=True)

    class Meta:
        model = Rubric
        fields = [
            "id", "title", "description", "assessment",
            "question_version", "assignment", "total_max_score", "is_active",
            "criteria",
            "created_by", "created_by_name",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def create(self, validated_data):
        criteria = validated_data.pop("criteria", [])
        rubric = Rubric.objects.create(**validated_data)
        for criterion in criteria:
            RubricCriterion.objects.create(rubric=rubric, **criterion)
        return rubric

    def update(self, instance, validated_data):
        criteria = validated_data.pop("criteria", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if criteria is not None:
            existing = {c.id: c for c in instance.criteria.all()}
            kept_ids = set()
            # Raw payload carries ids (nested serializer marks id
            # read-only, so validated_data drops them).
            raw_criteria = self.initial_data.get("criteria") or []
            for raw, criterion in zip(raw_criteria, criteria):
                criterion_id = raw.get("id") if isinstance(raw, dict) else None
                if criterion_id in existing:
                    obj = existing[criterion_id]
                    for attr, value in criterion.items():
                        setattr(obj, attr, value)
                    obj.save()
                    kept_ids.add(obj.id)
                else:
                    obj = RubricCriterion.objects.create(
                        rubric=instance, **criterion,
                    )
                    kept_ids.add(obj.id)
            instance.criteria.exclude(id__in=kept_ids).delete()
        return instance


# ── Manual Marking ────────────────────────────────────────────────────────────

class _MarkingIdentityMixin:
    """P1 (E18): a marking payload must not unmask the student.

    Masking follows the assessment's anonymous-grading mode and the
    release state (grading_modes.identity_masked), not just this row's
    is_blind flag — a marking recorded before blind mode was switched
    on is still blind once the mode is on.
    """

    def _identity(self, obj):
        from assessment.services.grading_modes import student_identity

        attempt = obj.attempt_answer.attempt
        request = self.context.get("request")
        viewer = getattr(request, "user", None)
        return student_identity(attempt.assessment, viewer, attempt)

    def get_student(self, obj):
        return self._identity(obj)["student"]

    def get_student_name(self, obj) -> str:
        return self._identity(obj)["student_name"]

    def get_anonymous(self, obj) -> bool:
        return self._identity(obj)["anonymous"]


class ManualMarkingListSerializer(
        _MarkingIdentityMixin, serializers.ModelSerializer):
    marker_name = serializers.CharField(source="marker.get_full_name", read_only=True)
    student = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    anonymous = serializers.SerializerMethodField()
    attempt = serializers.IntegerField(
        source="attempt_answer.attempt_id", read_only=True)
    assessment = serializers.IntegerField(
        source="attempt_answer.attempt.assessment_id", read_only=True)

    class Meta:
        model = ManualMarking
        fields = [
            "id", "attempt_answer", "attempt", "assessment",
            "marker", "marker_name",
            "student", "student_name", "anonymous",
            "score", "max_score",
            "is_blind", "is_secondary", "discrepancy_flagged",
            "reconciliation_status", "final_score",
            "marked_at",
        ]
        read_only_fields = ["id", "marked_at"]


class ManualMarkingSerializer(
        _MarkingIdentityMixin, serializers.ModelSerializer):
    marker_name = serializers.CharField(source="marker.get_full_name", read_only=True)
    moderation_actions = serializers.SerializerMethodField()
    student = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    anonymous = serializers.SerializerMethodField()
    attempt = serializers.IntegerField(
        source="attempt_answer.attempt_id", read_only=True)
    assessment = serializers.IntegerField(
        source="attempt_answer.attempt.assessment_id", read_only=True)

    class Meta:
        model = ManualMarking
        fields = [
            "id", "attempt_answer", "attempt", "assessment",
            "marker", "marker_name",
            "student", "student_name", "anonymous",
            "score", "max_score", "rubric_scores",
            "general_comment", "inline_comments",
            "is_blind", "is_secondary",
            "discrepancy_flagged", "discrepancy_threshold_pct",
            "reconciliation_status", "final_score",
            "moderation_actions",
            "marked_at", "created_at",
        ]
        read_only_fields = [
            "id", "marked_at", "created_at",
            "reconciliation_status", "final_score", "discrepancy_flagged",
        ]

    def get_moderation_actions(self, obj):
        return ModerationActionSerializer(
            obj.moderation_actions.all(), many=True,
        ).data


class ManualMarkingQueueSerializer(serializers.ModelSerializer):
    assessment_title = serializers.CharField(source="assessment.title", read_only=True)
    section_title = serializers.CharField(source="section.title", read_only=True)
    marker_name = serializers.CharField(source="marker.get_full_name", read_only=True)

    class Meta:
        model = ManualMarkingQueue
        fields = [
            "id", "assessment", "assessment_title",
            "section", "section_title",
            "marker", "marker_name",
            "status", "total_items", "completed_items",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


# ── Moderation ─────────────────────────────────────────────────────────────────

class ModerationActionSerializer(serializers.ModelSerializer):
    moderator_name = serializers.CharField(source="moderator.get_full_name", read_only=True)

    class Meta:
        model = ModerationAction
        fields = [
            "id", "manual_marking", "moderator", "moderator_name",
            "action", "reason",
            "score_before", "score_after",
            "taken_at",
        ]
        read_only_fields = ["id", "taken_at"]


# ── Grade Appeals ──────────────────────────────────────────────────────────────

class GradeAppealListSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    assessment_title = serializers.CharField(source="attempt.assessment.title", read_only=True)

    class Meta:
        model = GradeAppeal
        fields = [
            "id", "attempt", "assessment_title",
            "student", "student_name",
            "reason", "status",
            "original_score", "revised_score",
            "appeal_deadline", "reviewed_at",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class GradeAppealSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    assessment_title = serializers.CharField(source="attempt.assessment.title", read_only=True)
    reviewed_by_name = serializers.CharField(source="reviewed_by.get_full_name", read_only=True)

    class Meta:
        model = GradeAppeal
        fields = [
            "id", "attempt", "assessment_title",
            "student", "student_name",
            "reason", "appealed_answers",
            "status",
            "reviewed_by", "reviewed_by_name",
            "review_notes", "reviewed_at",
            "appeal_deadline",
            "original_score", "revised_score",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "original_score", "reviewed_by", "reviewed_by_name",
            "reviewed_at", "created_at", "updated_at",
        ]
