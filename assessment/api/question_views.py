"""
API views for TG-3.1: Question Bank.
"""
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from assessment.api.question_serializers import (
    QuestionCategorySerializer,
    QuestionCategoryTreeSerializer,
    QuestionListSerializer,
    QuestionMediaSerializer,
    QuestionSerializer,
    QuestionVersionSerializer,
)
from assessment.models import (
    Question,
    QuestionCategory,
    QuestionMedia,
    QuestionVersion,
)
from core_platform.rbac import Permission, require_perm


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

    def perform_content_negotiation(self, request, force=False):
        # ``?format=xml|gift`` on export is our payload switch, not DRF's
        # renderer override.  Ignore DRF negotiation for that action.
        if self.action == "export":
            renderer = self.get_renderers()[0]
            return (renderer, renderer.media_type)
        return super().perform_content_negotiation(request, force)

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

    @action(detail=True, methods=["get"])
    def preview(self, request, pk=None):
        """Question preview without answer leakage for non-staff roles."""
        from assessment.services.question_engine import render_question
        question = self.get_object()
        version = question.versions.order_by("-version_number").first()
        if version is None:
            return Response(
                {"error": "This question has no version."},
                status=status.HTTP_404_NOT_FOUND,
            )
        is_staff = request.user.role in (
            "instructor", "institution_admin", "platform_admin",
        )
        return Response(render_question(version, include_answers=is_staff))

    @action(detail=False, methods=["get"])
    def export(self, request):
        """GET /api/questions/export/?format=xml|gift&category=<id>."""
        from assessment.services.question_import_export import export_questions
        fmt = request.query_params.get("format", "xml")
        if fmt not in ("xml", "gift"):
            return Response(
                {"error": "format must be xml or gift."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        category_id = request.query_params.get("category")
        category = None
        if category_id:
            category = get_object_or_404(QuestionCategory, id=category_id)
        ids = request.query_params.get("ids")
        question_ids = [int(i) for i in ids.split(",") if i.strip().isdigit()] if ids else None
        payload = export_questions(
            fmt, category=category, question_ids=question_ids,
        )
        content_type = "application/xml" if fmt == "xml" else "text/plain"
        return HttpResponse(payload, content_type=content_type)

    @action(detail=False, methods=["post"], url_path="import-questions")
    @require_perm(Permission.ASSESSMENT_CREATE)
    def import_questions(self, request):
        """POST /api/questions/import-questions/ — import XML or GIFT."""
        from assessment.services.question_import_export import import_questions
        fmt = request.data.get("format", "xml")
        if fmt not in ("xml", "gift"):
            return Response(
                {"error": "format must be xml or gift."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        payload = request.data.get("payload") or request.data.get("text") or ""
        category_id = request.data.get("category")
        category = None
        if category_id:
            category = get_object_or_404(QuestionCategory, id=category_id)
        try:
            created = import_questions(
                payload, fmt, category=category, owner=request.user,
            )
        except Exception as exc:  # parse errors should be a 400, not a 500
            return Response(
                {"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {"count": len(created), "ids": [q.id for q in created]},
            status=status.HTTP_201_CREATED,
        )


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
