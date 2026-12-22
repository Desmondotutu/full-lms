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
from django.db import transaction
from django.db.models import Max, Q

from assessment.models import (
    ObjectiveAnswerKey,
    Question,
    QuestionBankEntry,
    QuestionCategory,
    QuestionMedia,
    QuestionVersion,
)
from core_platform.rbac import Permission, require_perm


class QuestionCategoryViewSet(viewsets.ModelViewSet):
    """CRUD + tree view for question categories."""
    queryset = QuestionCategory.objects.all()
    serializer_class = QuestionCategorySerializer

    def get_queryset(self):
        qs = super().get_queryset()
        search = (self.request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search) | Q(description__icontains=search)
                | Q(code__icontains=search)
            )
        ordering = self.request.query_params.get("ordering") or ""
        if ordering.lstrip("-") in ("name", "created_at", "updated_at", "sort_order"):
            qs = qs.order_by(ordering)
        return qs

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

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        category = params.get("category") or params.get("category_id")
        if category:
            qs = qs.filter(categories__id=category)
        question_type = params.get("question_type") or params.get("type")
        if question_type:
            types = [v for v in question_type.split(",") if v]
            qs = qs.filter(question_type__in=types)
        if params.get("status"):
            qs = qs.filter(status=params["status"])
        if params.get("difficulty"):
            qs = qs.filter(difficulty=params["difficulty"])
        search = (params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(title__icontains=search)
                | Q(categories__name__icontains=search)
            )
        return qs.distinct()

    # -- P0b authoring -------------------------------------------------
    # The question row alone is not a usable question: delivery, pools
    # and grading all read QuestionVersion (+ ObjectiveAnswerKey, and
    # QuestionBankEntry for random set references). Authoring therefore
    # freezes a version in the same request that creates/edits the
    # question; editing content always creates a NEW version so attempts
    # already frozen on an older version are untouched.

    _AUTHORING_FIELDS = (
        "content", "points", "partial_credit", "correct_answer",
        "explanation", "change_summary", "publish_question",
    )

    def _pop_authoring(self, serializer):
        return {
            field: serializer.validated_data.pop(field, None)
            for field in self._AUTHORING_FIELDS
        }

    def _freeze_version(self, question, authoring):
        content = authoring.get("content")
        if content is None:
            return None
        publish = bool(authoring.get("publish_question"))
        categories = list(question.categories.all())
        entry = question.bank_entries.order_by("id").first()
        if entry is None:
            entry = QuestionBankEntry.objects.create(
                category=categories[0] if categories else None,
                question=question,
                owner=self.request.user,
            )
        elif categories and entry.category_id != categories[0].id:
            entry.category = categories[0]
            entry.save(update_fields=["category", "updated_at"])
        number = (
            question.versions.aggregate(m=Max("version_number"))["m"] or 0
        ) + 1
        previous = question.versions.order_by("-version_number").first()
        version = QuestionVersion.objects.create(
            question=question,
            bank_entry=entry,
            version_number=number,
            content=content,
            points=(
                authoring.get("points")
                if authoring.get("points") is not None
                else (previous.points if previous else 1)
            ),
            partial_credit=bool(authoring.get("partial_credit")),
            status="ready" if publish else "draft",
            published_by=self.request.user,
            change_summary=authoring.get("change_summary") or "",
        )
        if publish:
            entry.versions.filter(status="ready").exclude(
                pk=version.pk,
            ).update(status="hidden")
            entry.status = "ready"
        elif not entry.versions.filter(status="ready").exists():
            entry.status = "draft"
        entry.next_version = number + 1
        entry.save(update_fields=["next_version", "status", "updated_at"])
        if authoring.get("correct_answer") is not None:
            ObjectiveAnswerKey.objects.update_or_create(
                question_version=version,
                defaults={
                    "correct_answer": authoring["correct_answer"],
                    "explanation": authoring.get("explanation") or "",
                },
            )
        # P2 hotspot: the image was uploaded before the question
        # existed; link its QuestionMedia row now that it does.
        file_key = (content or {}).get("image_file_key")
        if file_key:
            import os

            QuestionMedia.objects.get_or_create(
                question=question, file_key=file_key,
                defaults={
                    "media_type": "image",
                    "original_filename": os.path.basename(file_key),
                    "alt_text": (content or {}).get("image_alt", ""),
                    "uploaded_by": self.request.user,
                },
            )
        question.current_version_number = number
        question.status = "published" if publish else "draft"
        question.save(update_fields=["current_version_number", "status", "updated_at"])
        return version

    def perform_create(self, serializer):
        authoring = self._pop_authoring(serializer)
        with transaction.atomic():
            question = serializer.save(owner=self.request.user)
            self._freeze_version(question, authoring)

    def perform_update(self, serializer):
        authoring = self._pop_authoring(serializer)
        with transaction.atomic():
            question = serializer.save()
            self._freeze_version(question, authoring)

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
            with transaction.atomic():
                question.publish(published_by=request.user)
                # Promote the newest version so pools (which resolve the
                # latest *ready* version) and direct slots serve the
                # content the instructor just published.
                version = question.versions.order_by("-version_number").first()
                if version is not None:
                    entry = version.bank_entry or question.bank_entries.order_by("id").first()
                    if entry is None:
                        categories = list(question.categories.all())
                        entry = QuestionBankEntry.objects.create(
                            category=categories[0] if categories else None,
                            question=question, owner=request.user,
                        )
                        version.bank_entry = entry
                        version.save(update_fields=["bank_entry"])
                    entry.publish_version(version, user=request.user)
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

    @action(detail=False, methods=["post"], url_path="upload")
    @require_perm(Permission.ASSESSMENT_CREATE)
    def upload(self, request):
        """POST /api/question-media/upload/ — hotspot image upload.

        The editor uploads before the question exists, so this stores
        the file (default storage, like every other upload) and
        returns its key + URL for the question content; the
        QuestionMedia row is linked when the question is saved (or
        immediately when ``question`` is supplied). Validation mirrors
        the assignment-file rules: image extensions only, 10 MB cap,
        and the bytes must actually decode as an image.
        """
        import os
        from uuid import uuid4

        from django.core.files.storage import default_storage

        upload = request.FILES.get("file")
        if upload is None:
            return Response(
                {"error": "A file is required."},
                status=status.HTTP_400_BAD_REQUEST)
        name = os.path.basename(upload.name or "")
        ext = os.path.splitext(name)[1].lower().lstrip(".")
        if ext not in ("jpg", "jpeg", "png", "gif", "webp"):
            return Response(
                {"error": f"File type '.{ext}' is not allowed; "
                          "upload a JPG, PNG, GIF or WebP image."},
                status=status.HTTP_400_BAD_REQUEST)
        if not (upload.content_type or "").startswith("image/"):
            return Response(
                {"error": "The uploaded file is not an image."},
                status=status.HTTP_400_BAD_REQUEST)
        if not upload.size or upload.size > 10 * 1024 * 1024:
            return Response(
                {"error": "File is empty or larger than 10 MB."},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            from PIL import Image

            Image.open(upload).verify()
            upload.seek(0)
        except Exception:
            return Response(
                {"error": "The uploaded file could not be read as an image."},
                status=status.HTTP_400_BAD_REQUEST)
        file_key = default_storage.save(
            f"question_media/{uuid4().hex}/{name}", upload)
        payload = {
            "file_key": file_key,
            "url": default_storage.url(file_key),
            "original_filename": name,
        }
        question_id = request.data.get("question")
        if question_id:
            question = get_object_or_404(Question, id=question_id)
            media = QuestionMedia.objects.create(
                question=question, media_type="image", file_key=file_key,
                original_filename=name,
                alt_text=request.data.get("alt_text", ""),
                uploaded_by=request.user,
            )
            payload["id"] = media.id
            payload["question"] = question.id
        return Response(payload, status=status.HTTP_201_CREATED)
