"""P2 document experience APIs: Ultra Documents + Knowledge Checks (C1/C2/C14),
Learning Object Repository (B14) and Content Collection (B13).

Endpoints (mounted in academic/api/urls.py):
  POST   /documents/                       create block document item
  PUT    /documents/{item_id}/             replace title/blocks/published
  POST   /knowledge-checks/{block_id}/answer/   grade + record attempt
  GET    /knowledge-checks/item/{item_id}/status/  caller's KC status
  GET    /knowledge-checks/{block_id}/stats/    instructor completion counts
  CRUD   /learning-objects/  (+ POST /{id}/insert/)
  CRUD   /content-collection/ (+ GET /folders/, POST /{id}/insert/)
"""
import copy

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models.course import (
    ContentBlock,
    ContentCollectionFile,
    ContentItem,
    Course,
    CourseModule,
    KnowledgeCheckAttempt,
    LearningObject,
)
from academic.services import content_delivery_service as cds
from academic.services.html_sanitize import sanitize_block_content, sanitize_html

from .course_serializers import ContentItemSerializer

BLOCK_TYPES = {choice[0] for choice in ContentBlock.BLOCK_TYPE_CHOICES}


def _is_staff(user, course) -> bool:
    return bool(user and user.is_authenticated and cds.is_course_staff(user, course))


def _can_view_course(user, course) -> bool:
    return _is_staff(user, course) or cds._active_enrollment(user, course) is not None


def _validate_upload_or_400(upload, course=None):
    """Quota gate (P3 H10): per-file max + per-course storage quota.

    Returns an error Response, or None when the upload may proceed.
    """
    from core_platform.quotas import QuotaExceeded, validate_upload_size

    try:
        validate_upload_size(upload)
        if course is not None:
            from academic.services.storage_quota import check_course_quota

            check_course_quota(course, upload.size or 0)
    except QuotaExceeded as exc:
        return Response({"file": [str(exc)]}, status=400)
    return None


def _validate_blocks(raw) -> list[dict]:
    """Normalise + sanitise a client block list; raises ValueError on bad input."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("blocks must be a list.")
    blocks = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("Each block must be an object.")
        block_type = entry.get("block_type") or entry.get("type")
        if block_type not in BLOCK_TYPES:
            raise ValueError(f"Unknown block type: {block_type!r}")
        content = sanitize_block_content(block_type, entry.get("content_json") or {})
        if block_type == "knowledge-check":
            questions = content.get("questions") or []
            if not questions:
                raise ValueError("A knowledge check needs at least one question.")
            for index, question in enumerate(questions):
                options = question.get("options") or []
                if question.get("type") == "true_false":
                    options = ["True", "False"]
                    question["options"] = options
                if len(options) < 2:
                    raise ValueError("Each question needs at least two options.")
                correct = question.get("correct_index")
                if not isinstance(correct, int) or not 0 <= correct < len(options):
                    raise ValueError("Each question needs a valid correct answer.")
                question.setdefault("id", f"q{index + 1}")
                question.setdefault("type", "mcq")
        blocks.append({"block_type": block_type, "content_json": content})
    return blocks


def _replace_blocks(item: ContentItem, blocks: list[dict]):
    item.blocks.all().delete()
    ContentBlock.objects.bulk_create([
        ContentBlock(content_item=item, block_type=b["block_type"],
                     content_json=b["content_json"], order=index)
        for index, b in enumerate(blocks)
    ])


class DocumentViewSet(viewsets.ViewSet):
    """Create/edit Ultra Document items (block documents) atomically."""

    permission_classes = [IsAuthenticated]

    def create(self, request):
        module = get_object_or_404(CourseModule, pk=request.data.get("module_id")
                                   or request.data.get("module"))
        if not _is_staff(request.user, module.course):
            return Response({"detail": "Course staff only."}, status=403)
        title = (request.data.get("title") or "").strip()
        if not title:
            return Response({"detail": "title is required."}, status=400)
        try:
            blocks = _validate_blocks(request.data.get("blocks"))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        order = request.data.get("order")
        if order is None:
            order = (module.content_items.order_by("-order")
                     .values_list("order", flat=True).first() or 0) + 1
        with transaction.atomic():
            item = ContentItem.objects.create(
                module=module, title=title, content_type="ultra_document",
                order=order,
                is_published=bool(request.data.get("is_published", True)),
            )
            _replace_blocks(item, blocks)
        return Response(
            ContentItemSerializer(item, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, pk=None):
        item = get_object_or_404(ContentItem, pk=pk)
        if not _is_staff(request.user, item.module.course):
            return Response({"detail": "Course staff only."}, status=403)
        try:
            blocks = (_validate_blocks(request.data.get("blocks"))
                      if "blocks" in request.data else None)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        with transaction.atomic():
            if request.data.get("title"):
                item.title = request.data["title"].strip()
            if "is_published" in request.data:
                item.is_published = bool(request.data["is_published"])
            if item.content_type not in ("ultra_document",):
                item.content_type = "ultra_document"
            item.save()
            if blocks is not None:
                _replace_blocks(item, blocks)
        item.refresh_from_db()
        return Response(
            ContentItemSerializer(item, context={"request": request}).data)


class KnowledgeCheckViewSet(viewsets.ViewSet):
    """Answering, per-learner status and instructor counts for KC blocks."""

    permission_classes = [IsAuthenticated]

    @action(detail=True, methods=["post"], url_path="answer")
    def answer(self, request, pk=None):
        block = get_object_or_404(ContentBlock, pk=pk,
                                  block_type="knowledge-check")
        course = block.content_item.module.course
        if not _can_view_course(request.user, course):
            return Response({"detail": "Not enrolled in this course."}, status=403)
        questions = (block.content_json or {}).get("questions") or []
        answers = request.data.get("answers") or {}
        if not isinstance(answers, dict):
            return Response({"detail": "answers must be an object."}, status=400)
        results, score = [], 0
        for question in questions:
            qid = question.get("id")
            selected = answers.get(qid)
            correct = selected == question.get("correct_index")
            score += int(correct)
            results.append({
                "question_id": qid,
                "selected_index": selected,
                "correct": correct,
                "correct_index": question.get("correct_index"),
                "explanation": question.get("explanation", ""),
            })
        completed = bool(questions) and score == len(questions)
        attempt = KnowledgeCheckAttempt.objects.create(
            block=block, user=request.user, answers=answers,
            score=score, total=len(questions), completed=completed,
        )
        return Response({
            "attempt_id": attempt.id,
            "score": score,
            "total": len(questions),
            "completed": completed,
            "results": results,
            "attempts": KnowledgeCheckAttempt.objects.filter(
                block=block, user=request.user).count(),
        })

    @action(detail=False, methods=["get"],
            url_path=r"item/(?P<item_id>\d+)/status")
    def item_status(self, request, item_id=None):
        item = get_object_or_404(ContentItem, pk=item_id)
        if not _can_view_course(request.user, item.module.course):
            return Response({"detail": "Not enrolled in this course."}, status=403)
        status_by_block = {}
        for block in item.blocks.filter(block_type="knowledge-check"):
            attempts = KnowledgeCheckAttempt.objects.filter(
                block=block, user=request.user)
            latest = attempts.first()
            status_by_block[str(block.id)] = {
                "attempts": attempts.count(),
                "completed": attempts.filter(completed=True).exists(),
                "last_score": latest.score if latest else None,
                "last_total": latest.total if latest else None,
            }
        return Response({"content_item": item.id, "blocks": status_by_block})

    @action(detail=True, methods=["get"], url_path="stats")
    def stats(self, request, pk=None):
        block = get_object_or_404(ContentBlock, pk=pk,
                                  block_type="knowledge-check")
        if not _is_staff(request.user, block.content_item.module.course):
            return Response({"detail": "Course staff only."}, status=403)
        attempts = KnowledgeCheckAttempt.objects.filter(block=block)
        return Response({
            "block": block.id,
            "attempts": attempts.count(),
            "students_attempted": attempts.values("user").distinct().count(),
            "students_completed": attempts.filter(completed=True)
            .values("user").distinct().count(),
        })


# ---------------------------------------------------------------------------
# Learning Object Repository (B14)
# ---------------------------------------------------------------------------

class LearningObjectSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(
        source="owner.get_full_name", read_only=True, default="")
    file_url = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()

    class Meta:
        model = LearningObject
        fields = [
            "id", "title", "description", "body", "blocks", "external_url",
            "file", "file_url", "version", "owner", "owner_name", "is_owner",
            "institution", "tags", "visibility", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "version", "owner", "created_at", "updated_at"]

    def get_file_url(self, obj):
        try:
            return obj.file.url if obj.file else ""
        except Exception:
            return ""

    def get_is_owner(self, obj):
        request = self.context.get("request")
        return bool(request and request.user.id == obj.owner_id)

    def validate_body(self, value):
        return sanitize_html(value or "")

    def validate_file(self, upload):
        # Per-file quota (P3 H10); learning objects are institution-level,
        # so no per-course quota applies until inserted.
        from core_platform.quotas import QuotaExceeded, validate_upload_size

        if upload:
            try:
                validate_upload_size(upload)
            except QuotaExceeded as exc:
                raise serializers.ValidationError(str(exc))
        return upload

    def validate_blocks(self, value):
        try:
            return _validate_blocks(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))


class LearningObjectViewSet(viewsets.ModelViewSet):
    serializer_class = LearningObjectSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        user = self.request.user
        qs = LearningObject.objects.select_related("owner").filter(
            Q(owner=user) | Q(visibility="public")
            | Q(visibility="institution")
        )
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(Q(title__icontains=search)
                           | Q(description__icontains=search))
        return qs

    def list(self, request, *args, **kwargs):
        tag = request.query_params.get("tag")
        if tag:
            # JSON-list membership is not portable across SQLite/Postgres
            # here; filter the (already visibility-scoped) page in Python.
            rows = [obj for obj in self.get_queryset()
                    if tag in (obj.tags or [])]
            return Response(self.get_serializer(rows, many=True).data)
        return super().list(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    def _require_owner(self, obj):
        return obj.owner_id == self.request.user.id or \
            getattr(self.request.user, "role", "") in ("institution_admin", "platform_admin")

    def update(self, request, *args, **kwargs):
        obj = self.get_object()
        if not self._require_owner(obj):
            return Response({"detail": "Only the owner can edit this object."},
                            status=403)
        if request.method == "PATCH":
            kwargs["partial"] = True
        response = super().update(request, *args, **kwargs)
        if response.status_code >= 400:
            return response
        # Every edit is a new version; linked course items render the latest.
        LearningObject.objects.filter(pk=obj.pk).update(
            version=obj.version + 1)
        obj.refresh_from_db()
        return Response(self.get_serializer(obj).data, status=response.status_code)

    partial_update = update

    def destroy(self, request, *args, **kwargs):
        if not self._require_owner(self.get_object()):
            return Response({"detail": "Only the owner can delete this object."},
                            status=403)
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="insert")
    def insert(self, request, pk=None):
        """Insert into a course module as a copy (materialised, independent)
        or a link (renders live from this object)."""
        obj = self.get_object()
        module = get_object_or_404(
            CourseModule, pk=request.data.get("module_id")
            or request.data.get("module"))
        if not _is_staff(request.user, module.course):
            return Response({"detail": "Course staff only."}, status=403)
        mode = request.data.get("mode", "copy")
        if mode not in ("copy", "link"):
            return Response({"detail": "mode must be 'copy' or 'link'."},
                            status=400)
        order = request.data.get("order")
        if order is None:
            order = (module.content_items.order_by("-order")
                     .values_list("order", flat=True).first() or 0) + 1
        with transaction.atomic():
            if mode == "link":
                item = ContentItem.objects.create(
                    module=module, title=obj.title,
                    content_type="ultra_document", order=order,
                    is_published=True, learning_object=obj,
                )
            elif obj.blocks:
                item = ContentItem.objects.create(
                    module=module, title=obj.title,
                    content_type="ultra_document", order=order,
                    is_published=True, body=obj.body,
                )
                _replace_blocks(item, _validate_blocks(copy.deepcopy(obj.blocks)))
            elif obj.file:
                item = ContentItem.objects.create(
                    module=module, title=obj.title, content_type="document",
                    order=order, is_published=True, body=obj.body,
                    document=obj.file.name,
                )
            elif obj.external_url:
                item = ContentItem.objects.create(
                    module=module, title=obj.title, content_type="link",
                    order=order, is_published=True,
                    external_url=obj.external_url, body=obj.body,
                )
            else:
                item = ContentItem.objects.create(
                    module=module, title=obj.title, content_type="rich_text",
                    order=order, is_published=True, body=obj.body,
                )
        return Response(
            ContentItemSerializer(item, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


# ---------------------------------------------------------------------------
# Content Collection (B13)
# ---------------------------------------------------------------------------

class ContentCollectionFileSerializer(serializers.ModelSerializer):
    file_url = serializers.SerializerMethodField()
    uploaded_by_name = serializers.CharField(
        source="uploaded_by.get_full_name", read_only=True, default="")

    class Meta:
        model = ContentCollectionFile
        fields = [
            "id", "course", "file", "file_url", "original_name", "folder",
            "tags", "size_bytes", "uploaded_by", "uploaded_by_name",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "original_name", "size_bytes", "uploaded_by",
                            "created_at", "updated_at"]

    def get_file_url(self, obj):
        try:
            return obj.file.url if obj.file else ""
        except Exception:
            return ""

    def validate_file(self, upload):
        from core_platform.quotas import QuotaExceeded, validate_upload_size

        if upload:
            try:
                validate_upload_size(upload)
            except QuotaExceeded as exc:
                raise serializers.ValidationError(str(exc))
        return upload


class ContentCollectionViewSet(viewsets.ModelViewSet):
    serializer_class = ContentCollectionFileSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        qs = ContentCollectionFile.objects.select_related("course")
        course_id = self.request.query_params.get("course_id") \
            or self.request.query_params.get("course")
        if course_id:
            qs = qs.filter(course_id=course_id)
        folder = self.request.query_params.get("folder")
        if folder is not None:
            qs = qs.filter(folder=folder)
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(original_name__icontains=search)
        # Only courses the caller belongs to (staff or enrolled).
        from academic.services.course_access import accessible_course_ids

        course_ids = accessible_course_ids(self.request.user)
        if course_ids is not None:
            qs = qs.filter(course_id__in=course_ids)
        return qs

    def create(self, request, *args, **kwargs):
        course = get_object_or_404(
            Course, pk=request.data.get("course_id") or request.data.get("course"))
        if not _is_staff(request.user, course):
            return Response({"detail": "Course staff only."}, status=403)
        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "file is required."}, status=400)
        quota_error = _validate_upload_or_400(upload, course)
        if quota_error is not None:
            return quota_error
        tags = request.data.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        row = ContentCollectionFile.objects.create(
            course=course, file=upload, original_name=upload.name,
            folder=(request.data.get("folder") or "").strip().strip("/"),
            tags=tags, size_bytes=upload.size, uploaded_by=request.user,
        )
        return Response(self.get_serializer(row).data,
                        status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        row = self.get_object()
        if not _is_staff(request.user, row.course):
            return Response({"detail": "Course staff only."}, status=403)
        return super().update(request, *args, **kwargs)

    partial_update = update

    def destroy(self, request, *args, **kwargs):
        row = self.get_object()
        if not _is_staff(request.user, row.course):
            return Response({"detail": "Course staff only."}, status=403)
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=["get"], url_path="folders")
    def folders(self, request):
        course_id = request.query_params.get("course_id")
        folders = sorted(set(
            self.get_queryset().exclude(folder="")
            .values_list("folder", flat=True)))
        return Response({"course_id": course_id, "folders": folders})

    @action(detail=True, methods=["post"], url_path="insert")
    def insert(self, request, pk=None):
        row = self.get_object()
        module = get_object_or_404(
            CourseModule, pk=request.data.get("module_id")
            or request.data.get("module"))
        if module.course_id != row.course_id:
            return Response(
                {"detail": "Collection files insert into their own course."},
                status=400)
        if not _is_staff(request.user, module.course):
            return Response({"detail": "Course staff only."}, status=403)
        order = request.data.get("order")
        if order is None:
            order = (module.content_items.order_by("-order")
                     .values_list("order", flat=True).first() or 0) + 1
        item = ContentItem.objects.create(
            module=module,
            title=request.data.get("title") or row.original_name,
            content_type="document", order=order, is_published=True,
            document=row.file.name, source_collection_file=row,
        )
        return Response(
            ContentItemSerializer(item, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )
