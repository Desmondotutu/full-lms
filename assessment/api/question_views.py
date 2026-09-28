"""
API views for TG-3.1: Question Bank.
"""
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.shortcuts import get_object_or_404

from assessment.models import (
    QuestionCategory,
    Question,
    QuestionVersion,
    QuestionMedia,
    ObjectiveAnswerKey,
)
from assessment.api.question_serializers import (
    QuestionCategorySerializer,
    QuestionCategoryTreeSerializer,
    QuestionSerializer,
    QuestionListSerializer,
    QuestionVersionSerializer,
    QuestionMediaSerializer,
    ObjectiveAnswerKeySerializer,
)
from core_platform.rbac import require_perm, Permission


class QuestionCategoryViewSet(viewsets.ModelViewSet):
    """CRUD + tree view for question categories."""
    queryset = QuestionCategory.objects.all()
    serializer_class = QuestionCategorySerializer

    @action(detail=False, methods=["get"])
    def tree(self, request):
        """GET /api/question-categories/tree/ — hierarchical tree."""
        roots = QuestionCategory.objects.filter(parent__isnull=True, is_active=True)
        return Response(QuestionCategoryTreeSerializer(roots, many=True).data)


class QuestionViewSet(viewsets.ModelViewSet):
    """
    Question CRUD with version management.

    Published questions cannot be directly edited — use new_version() to
    create a draft for editing, which creates a new version on publish.
    """
    queryset = Question.objects.prefetch_related("versions", "media", "categories")
    serializer_class = QuestionSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return QuestionListSerializer
        return QuestionSerializer

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def publish(self, request, pk=None):
        """POST /api/questions/{id}/publish/ — publish the current draft."""
        question = self.get_object()
        try:
            question.publish(published_by=request.user)
            return Response({"status": "published", "version": question.current_version_number})
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def retire(self, request, pk=None):
        """POST /api/questions/{id}/retire/ — retire a question."""
        question = self.get_object()
        question.retire(retired_by=request.user)
        return Response({"status": "retired"})

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_CREATE)
    def new_version(self, request, pk=None):
        """POST /api/questions/{id}/new-version/ — create a new draft version."""
        question = self.get_object()
        question.new_version()
        return Response({"status": "draft", "version": question.current_version_number})


class QuestionVersionViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only access to question versions. No deletion."""
    queryset = QuestionVersion.objects.select_related("published_by")
    serializer_class = QuestionVersionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        question_id = self.request.query_params.get("question_id")
        if question_id:
            qs = qs.filter(question_id=question_id)
        return qs


class QuestionMediaViewSet(viewsets.ModelViewSet):
    queryset = QuestionMedia.objects.all()
    serializer_class = QuestionMediaSerializer
