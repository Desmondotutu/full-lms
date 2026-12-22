"""API views for the Phase 1 question bank entries and question engine."""
from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from assessment.api.question_engine_serializers import (
    QuestionAnswerSerializer,
    QuestionAttemptSerializer,
    QuestionBankEntrySerializer,
    QuestionHintSerializer,
    QuestionReferenceSerializer,
    QuestionSetReferenceSerializer,
    QuestionUsageSerializer,
)
from assessment.models import (
    AssessmentAttempt,
    QuestionAnswer,
    QuestionAttempt,
    QuestionBankEntry,
    QuestionHint,
    QuestionReference,
    QuestionSetReference,
    QuestionUsage,
)
from assessment.services import question_engine
from core_platform.rbac import Permission, require_perm


class _AssessmentCreate(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user and request.user.is_authenticated
            and request.user.role in (
                "instructor", "institution_admin", "platform_admin",
            )
        )


class QuestionBankEntryViewSet(viewsets.ModelViewSet):
    queryset = QuestionBankEntry.objects.select_related("question", "category").all()
    serializer_class = QuestionBankEntrySerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    @action(detail=True, methods=["post"], url_path="new-version")
    @require_perm(Permission.ASSESSMENT_CREATE)
    def new_version(self, request, pk=None):
        entry = self.get_object()
        version = entry.new_version(
            content=request.data.get("content"),
            user=request.user,
            change_summary=request.data.get("change_summary", ""),
            question_type=request.data.get("question_type"),
        )
        return Response(
            {
                "id": version.id, "version_number": version.version_number,
                "status": version.status,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def publish(self, request, pk=None):
        entry = self.get_object()
        version_id = request.data.get("version")
        versions = entry.versions.all()
        version = (
            versions.filter(id=version_id).first()
            if version_id else versions.order_by("-version_number").first()
        )
        if version is None:
            return Response(
                {"error": "This bank entry has no version to publish."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        entry.publish_version(version, user=request.user)
        return Response({"status": entry.status, "version": version.version_number})

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def retire(self, request, pk=None):
        entry = self.get_object()
        entry.status = "hidden"
        entry.save(update_fields=["status", "updated_at"])
        entry.versions.filter(status="ready").update(status="hidden")
        return Response({"status": "hidden"})


class QuestionAnswerViewSet(viewsets.ModelViewSet):
    queryset = QuestionAnswer.objects.all()
    serializer_class = QuestionAnswerSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), _assessment_create()]
        return [IsAuthenticated()]


class QuestionHintViewSet(viewsets.ModelViewSet):
    queryset = QuestionHint.objects.all()
    serializer_class = QuestionHintSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), _assessment_create()]
        return [IsAuthenticated()]


class QuestionReferenceViewSet(viewsets.ModelViewSet):
    queryset = QuestionReference.objects.select_related("bank_entry").all()
    serializer_class = QuestionReferenceSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), _assessment_create()]
        return [IsAuthenticated()]


class QuestionSetReferenceViewSet(viewsets.ModelViewSet):
    queryset = QuestionSetReference.objects.select_related("source_category").all()
    serializer_class = QuestionSetReferenceSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), _assessment_create()]
        return [IsAuthenticated()]

    @action(detail=True, methods=["get"])
    def preview(self, request, pk=None):
        """Return count and sample titles only; never reveal answers."""
        ref = self.get_object()
        entries = list(ref.matching_entries()[: ref.count])
        return Response({
            "count": ref.matching_entries().count(),
            "sample": [
                {
                    "bank_entry": e.id,
                    "title": e.question.title if e.question else "",
                    "question_type": e.question.question_type if e.question else "",
                }
                for e in entries
            ],
        })


def _is_staff_role(user) -> bool:
    return bool(
        user and getattr(user, "is_authenticated", False)
        and user.role in ("instructor", "institution_admin", "platform_admin")
    )


def _student_attempt_ids(user):
    from assessment.services.group_attempt_service import member_group_ids
    return AssessmentAttempt.objects.filter(
        Q(student=user) | Q(group_id__in=member_group_ids(user)),
        is_preview=False,
    ).values_list("id", flat=True)


def _scope_engine_attempts(qs, user):
    if _is_staff_role(user):
        return qs
    attempt_ids = _student_attempt_ids(user)
    return qs.filter(
        Q(usage__context_type="assessment_attempt",
          usage__context_id__in=attempt_ids)
        | Q(usage__created_by=user)
    )


class QuestionUsageViewSet(viewsets.ModelViewSet):
    queryset = QuestionUsage.objects.prefetch_related("question_attempts").all()
    serializer_class = QuestionUsageSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if _is_staff_role(user):
            return qs
        attempt_ids = _student_attempt_ids(user)
        return qs.filter(
            Q(context_type="assessment_attempt", context_id__in=attempt_ids)
            | Q(created_by=user)
        )

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), _AssessmentCreate()]
        return [IsAuthenticated()]

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class QuestionAttemptViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = QuestionAttempt.objects.prefetch_related("steps__data").all()
    serializer_class = QuestionAttemptSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return _scope_engine_attempts(super().get_queryset(), self.request.user)

    @action(detail=True, methods=["post"])
    def step(self, request, pk=None):
        attempt = self.get_object()
        action_name = request.data.get("action", "submit")
        if action_name.lower() == "manualgrade" and not _is_staff_role(request.user):
            return Response(
                {"error": "Only staff can grade question attempts."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if action_name.lower() == "manualgrade":
            # P1 (E20): a raw engine step would set the final fraction
            # directly, bypassing parallel-grading reconciliation.
            # Double-mode marks go through the attempt manual-grade
            # endpoint, which records/reconciles both graders' marks.
            usage = attempt.usage
            if usage.context_type == "assessment_attempt":
                from assessment.models import AssessmentAttempt

                parent = AssessmentAttempt.objects.select_related(
                    "assessment").filter(pk=usage.context_id).first()
                if parent is not None and (
                        parent.assessment.anonymous_grading == "double"):
                    return Response(
                        {"error": "Parallel grading: record marks via "
                                  "the attempt manual-grade endpoint so "
                                  "both graders reconcile."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
        data = request.data.get("data") or {}
        seq = request.data.get("sequence_number")
        try:
            step = question_engine.process_step(
                attempt, action_name, data=data,
                sequence_number=seq, user=request.user,
            )
        except (ValueError, ArithmeticError) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        attempt.refresh_from_db()
        return Response({
            "step": {
                "id": step.id, "sequence_number": step.sequence_number,
                "state": step.state, "action": step.action,
                "fraction": str(step.fraction) if step.fraction is not None else None,
                "response": step.response,
            },
            "attempt": question_engine.attempt_summary(attempt),
        })


def _assessment_create():
    return _AssessmentCreate()
