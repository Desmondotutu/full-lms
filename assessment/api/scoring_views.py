"""
API views for TG-3.3: Scoring, Marking, and Appeals.

Rubric management, manual marking queues, moderation workflow, and grade appeals.
"""
from django.utils import timezone
from django.db import transaction
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated, BasePermission
from rest_framework.response import Response
from django.shortcuts import get_object_or_404

from assessment.models import (
    ObjectiveAnswerKey,
    Rubric,
    RubricCriterion,
    ManualMarking,
    ManualMarkingQueue,
    ModerationAction,
    GradeAppeal,
)
from assessment.api.scoring_serializers import (
    ObjectiveAnswerKeySerializer,
    RubricSerializer,
    RubricListSerializer,
    RubricCriterionSerializer,
    ManualMarkingSerializer,
    ManualMarkingListSerializer,
    ManualMarkingQueueSerializer,
    ModerationActionSerializer,
    GradeAppealSerializer,
    GradeAppealListSerializer,
)
from core_platform.audit import AuditEventAction, AuditLogger
from core_platform.rbac import require_perm, Permission


def _audit_marking_change(marking, action, score_before, request) -> None:
    """Write the moderation edit to the audit trail (row #3).

    Swallows failures on purpose: the grade change itself is already
    committed, and losing the trail must not roll back the correction.
    The identity of the *student* is recorded here even under blind
    marking — an audit trail that cannot say whose mark moved is not an
    audit trail — so this event is staff-only data.
    """
    try:
        attempt = marking.attempt_answer.attempt if marking.attempt_answer else None
        AuditLogger().log(
            actor=request.user,
            action=AuditEventAction.GRADE_CHANGED,
            target_type="manual_marking",
            target_id=marking.id,
            before_state={"score": str(score_before) if score_before is not None else None},
            after_state={
                "score": str(marking.score) if marking.score is not None else None,
                "moderation_action": getattr(action, "action", ""),
                "reason": getattr(action, "reason", ""),
            },
            metadata={
                "assessment_id": attempt.assessment_id if attempt else None,
                "attempt_id": attempt.id if attempt else None,
                "student_id": attempt.student_id if attempt else None,
                "was_blind": bool(marking.is_blind),
                "marker_id": marking.marker_id,
            },
            request=request,
        )
    except Exception:  # pragma: no cover - audit must never break grading
        import logging

        logging.getLogger(__name__).exception(
            "Failed to audit moderation of marking %s", marking.id)


class CanManageAssessments(BasePermission):
    """QA-GATE-3.1: Only instructors/admins can access answer keys."""
    def has_permission(self, request, view):
        return (
            request.user and request.user.is_authenticated
            and request.user.role in ("instructor", "institution_admin", "platform_admin")
        )


# ── Answer Keys ─────────────────────────────────────────────────────────────

class ObjectiveAnswerKeyViewSet(viewsets.ModelViewSet):
    """Answer key CRUD. Separated from question versions for security.

    ALL actions blocked for students via permission_classes.
    QA-GATE-3.1 enforced here.
    """

    queryset = ObjectiveAnswerKey.objects.select_related("question_version")
    serializer_class = ObjectiveAnswerKeySerializer
    permission_classes = [IsAuthenticated, CanManageAssessments]

    @action(detail=True, methods=["get"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def reveal(self, request, pk=None):
        """GET /api/answer-keys/{id}/reveal/ — explicit reveal for authorized users."""
        key = self.get_object()
        return Response(ObjectiveAnswerKeySerializer(key).data)


# ── Rubrics ─────────────────────────────────────────────────────────────────

class RubricViewSet(viewsets.ModelViewSet):
    """Full CRUD for scoring rubrics."""
    queryset = Rubric.objects.prefetch_related("criteria")
    serializer_class = RubricSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return RubricListSerializer
        return RubricSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        assignment_id = (
            self.request.query_params.get("assignment_id")
            or self.request.query_params.get("assignment")
        )
        if assignment_id:
            qs = qs.filter(assignment_id=assignment_id)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def add_criterion(self, request, pk=None):
        """POST /api/rubrics/{id}/add_criterion/"""
        rubric = self.get_object()
        serializer = RubricCriterionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(rubric=rubric)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class RubricCriterionViewSet(viewsets.ModelViewSet):
    """CRUD for individual rubric criteria."""
    queryset = RubricCriterion.objects.select_related("rubric")
    serializer_class = RubricCriterionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        rubric_id = self.request.query_params.get("rubric_id")
        if rubric_id:
            qs = qs.filter(rubric_id=rubric_id)
        return qs


# ── Manual Marking ──────────────────────────────────────────────────────────

class ManualMarkingViewSet(viewsets.ModelViewSet):
    """Manual marking of student answers."""
    queryset = ManualMarking.objects.select_related(
        "attempt_answer__attempt__student",
        "attempt_answer__attempt__assessment",
        "marker",
    ).prefetch_related("moderation_actions")
    serializer_class = ManualMarkingSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return ManualMarkingListSerializer
        return ManualMarkingSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        answer_id = self.request.query_params.get("attempt_answer_id")
        if answer_id:
            qs = qs.filter(attempt_answer_id=answer_id)
        # Markers only see their own markings
        if self.request.user.role not in ("institution_admin", "platform_admin"):
            qs = qs.filter(marker=self.request.user)
        return qs

    @transaction.atomic
    def perform_create(self, serializer):
        marking = serializer.save(marker=self.request.user)
        # If this is a secondary marking, check for discrepancy
        if marking.is_secondary:
            primary = ManualMarking.objects.filter(
                attempt_answer=marking.attempt_answer,
                is_secondary=False,
            ).first()
            if primary and primary.score is not None and marking.score is not None:
                if primary.score != 0:
                    diff_pct = abs(float(primary.score - marking.score)) / float(primary.score) * 100
                    if diff_pct > float(marking.discrepancy_threshold_pct):
                        primary.discrepancy_flagged = True
                        primary.save(update_fields=["discrepancy_flagged"])
                        marking.discrepancy_flagged = True
                        marking.save(update_fields=["discrepancy_flagged"])


# ── Manual Marking Queue ────────────────────────────────────────────────────

class ManualMarkingQueueViewSet(viewsets.ModelViewSet):
    """Queue management for manual marking assignments."""
    queryset = ManualMarkingQueue.objects.select_related("assessment", "section", "marker")
    serializer_class = ManualMarkingQueueSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def assign_marker(self, request, pk=None):
        """POST /api/marking-queues/{id}/assign_marker/"""
        queue = self.get_object()
        marker_id = request.data.get("marker_id")
        if not marker_id:
            return Response(
                {"error": "marker_id is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        queue.marker_id = marker_id
        queue.status = "assigned"
        queue.save(update_fields=["marker", "status"])
        return Response(ManualMarkingQueueSerializer(queue).data)


# ── Moderation ──────────────────────────────────────────────────────────────

class ModerationActionViewSet(viewsets.ModelViewSet):
    """Moderation actions on manual markings with full audit trail."""
    queryset = ModerationAction.objects.select_related("manual_marking", "moderator")
    serializer_class = ModerationActionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        marking_id = self.request.query_params.get("manual_marking_id")
        if marking_id:
            qs = qs.filter(manual_marking_id=marking_id)
        return qs

    @transaction.atomic
    def perform_create(self, serializer):
        marking_id = self.request.data.get("manual_marking")
        marking = get_object_or_404(ManualMarking, id=marking_id)
        action_value = serializer.validated_data.get("action", "approve")

        score_before = marking.score

        if action_value == "override":
            score_after = serializer.validated_data.get("score_after")
            marking.score = score_after
            marking.save(update_fields=["score"])
        elif action_value == "return":
            # Reset marking for re-evaluation
            marking.score = None
            marking.save(update_fields=["score"])

        action = serializer.save(
            moderator=self.request.user,
            score_before=score_before,
            score_after=marking.score,
        )

        # Update queue progress
        if marking.attempt_answer:
            ManualMarkingQueue.objects.filter(
                assessment=marking.attempt_answer.attempt.assessment,
                status="assigned",
            ).update(status="in_progress")

        # Mapping §15.1 row #3 — an anonymous mark may be edited, but the
        # edit leaves a full audit trail: who changed whose mark, from
        # what to what, and why. ModerationAction holds the workflow
        # record; the audit event is what an auditor greps.
        _audit_marking_change(marking, action, score_before, self.request)


# ── Grade Appeals ───────────────────────────────────────────────────────────

class GradeAppealViewSet(viewsets.ModelViewSet):
    """Grade appeal lifecycle: submit → review → uphold/deny/withdraw."""
    queryset = GradeAppeal.objects.select_related(
        "attempt__assessment", "student", "reviewed_by",
    ).prefetch_related("appealed_answers")
    serializer_class = GradeAppealSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return GradeAppealListSerializer
        return GradeAppealSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        # Students only see their own appeals
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        return qs

    def perform_create(self, serializer):
        attempt_id = self.request.data.get("attempt")
        attempt = get_object_or_404(
            AssessmentAttempt.objects.select_related("assessment"),
            id=attempt_id,
        )
        deadline = timezone.now() + timezone.timedelta(days=7)
        serializer.save(
            student=self.request.user,
            original_score=attempt.total_score,
            appeal_deadline=deadline,
        )

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def review(self, request, pk=None):
        """POST /api/appeals/{id}/review/ — reviewer upholds or denies the appeal.

        Body: {action: "uphold" | "deny", review_notes: "...", revised_score: 85.00 (if upheld)}
        """
        appeal = self.get_object()
        action_value = request.data.get("action")
        if action_value not in ("uphold", "deny"):
            return Response(
                {"error": "action must be 'uphold' or 'deny'"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        appeal.status = action_value
        appeal.reviewed_by = request.user
        appeal.review_notes = request.data.get("review_notes", "")
        appeal.reviewed_at = timezone.now()

        if action_value == "uphold":
            revised = request.data.get("revised_score")
            if revised is not None:
                appeal.revised_score = revised

        appeal.save()
        return Response(GradeAppealSerializer(appeal).data)

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        """POST /api/appeals/{id}/withdraw/ — student withdraws their appeal."""
        appeal = self.get_object()
        if appeal.student != request.user:
            return Response(
                {"error": "Only the student who filed the appeal can withdraw it."},
                status=status.HTTP_403_FORBIDDEN,
            )
        appeal.status = "withdrawn"
        appeal.save(update_fields=["status"])
        return Response(GradeAppealSerializer(appeal).data)
