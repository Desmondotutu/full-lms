"""API views for cloud-storage picker (C4) and mashups (C10).

Endpoints (mounted under /api/ in academic/api/urls.py):
  GET  cloud-storage/providers/  configured state per provider
  POST cloud-storage/attach/     attach a cloud file link to a module
                                 (creates a link ContentItem) or to an
                                 assignment submission (files JSON entry)
  GET  mashups/youtube/search/   YouTube search (503 when unconfigured)
  GET  mashups/oembed/           allowlisted oEmbed preview (cached)
  POST mashups/embed/            create a video_embed/link ContentItem
                                 from an allowlisted embed URL

Module writes reuse the same course-permission gate as ContentItem
creation (require_course_perm resolves the course from ``module_id``).
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import AssignmentSubmission, ContentItem, CourseModule
from academic.services import external_content_service as svc
from core_platform.rbac import Permission

from .course_access_permissions import require_course_perm
from .course_serializers import ContentItemSerializer

STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")


def _next_order(module):
    last = module.content_items.order_by("-order", "-id").first()
    return (last.order + 1) if last else 0


class CloudProvidersView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({"providers": svc.cloud_provider_status()})


class CloudAttachView(APIView):
    """Attach a cloud file link as course content or a submission file.

    Body: {provider, url, name, mime_type?, module_id? | submission_id?,
           is_published?}. Exactly one target is required. Provider may be
    omitted when it can be detected from the URL host.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        url = str(data.get("url") or "").strip()
        provider = str(data.get("provider") or "").strip() \
            or svc.detect_cloud_provider(url)
        name = str(data.get("name") or data.get("title") or "").strip()
        mime_type = str(data.get("mime_type") or "").strip()[:120]
        if not provider:
            return Response(
                {"detail": "provider is required (could not detect it "
                           "from the URL)."},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            url = svc.validate_cloud_link(provider, url)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        if not name:
            name = url.rstrip("/").rsplit("/", 1)[-1] or "Cloud file"

        module_id = data.get("module_id") or data.get("module")
        submission_id = data.get("submission_id") or data.get("submission")
        if bool(module_id) == bool(submission_id):
            return Response(
                {"detail": "Give exactly one of module_id or submission_id."},
                status=status.HTTP_400_BAD_REQUEST)

        if module_id:
            return self._attach_to_module(
                request, module_id, provider, url, name, mime_type, data)
        return self._attach_to_submission(
            request, submission_id, provider, url, name, mime_type)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def _attach_to_module(self, request, module_id, provider, url, name,
                          mime_type, data):
        # require_course_perm reads module_id from the request body.
        module = CourseModule.objects.filter(id=module_id).first()
        if module is None:
            return Response({"detail": "Module not found."},
                            status=status.HTTP_404_NOT_FOUND)
        item = ContentItem.objects.create(
            module=module,
            title=name[:255],
            content_type="link",
            external_url=url,
            source_provider=provider,
            source_mime_type=mime_type,
            order=_next_order(module),
            is_published=bool(data.get("is_published", True)),
        )
        return Response(ContentItemSerializer(item).data,
                        status=status.HTTP_201_CREATED)

    def _attach_to_submission(self, request, submission_id, provider, url,
                              name, mime_type):
        submission = AssignmentSubmission.objects.filter(
            id=submission_id).select_related("assignment").first()
        if submission is None:
            return Response({"detail": "Submission not found."},
                            status=status.HTTP_404_NOT_FOUND)
        if (submission.student_id != request.user.id
                and request.user.role not in STAFF_ROLES):
            return Response(
                {"detail": "Only the submitting student or course staff "
                           "can attach files to this submission."},
                status=status.HTTP_403_FORBIDDEN)
        entry = {
            "name": name,
            "url": url,
            "provider": provider,
            "mime_type": mime_type,
            "source": "cloud",
        }
        files = list(submission.files or [])
        files.append(entry)
        submission.files = files
        submission.save(update_fields=["files", "updated_at"])
        return Response(
            {"submission": submission.id, "attachment": entry,
             "files": files},
            status=status.HTTP_201_CREATED)


class YouTubeSearchView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        query = request.query_params.get("q", "")
        try:
            results = svc.youtube_search(
                query, request.query_params.get("max_results", 10))
        except svc.NotConfiguredError as exc:
            return Response(
                {"detail": str(exc), "configured": False,
                 "provider": "youtube", "missing_env": exc.missing_env,
                 "results": []},
                status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response({"configured": True, "provider": "youtube",
                         "query": query, "results": results})


class OEmbedPreviewView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        url = request.query_params.get("url", "")
        if not url:
            return Response({"detail": "url query parameter is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            return Response(svc.oembed_preview(url))
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)


class MashupEmbedView(APIView):
    """Create a content item from an allowlisted embed URL.

    Body: {module_id, url, title?}. YouTube/Vimeo become video_embed
    items (video_url = canonical watch/page URL; the viewer derives the
    player iframe); other allowlisted providers become link items with
    source_provider set, previewed via the oEmbed endpoint.
    """

    permission_classes = [IsAuthenticated]

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        url = str(data.get("url") or "").strip()
        provider = svc.detect_oembed_provider(url)
        if provider is None or not url.startswith("https://"):
            return Response(
                {"detail": "That URL is not from an allowed embed "
                           "provider ("
                           + ", ".join(sorted(svc.OEMBED_PROVIDERS))
                           + ")."},
                status=status.HTTP_400_BAD_REQUEST)
        module = CourseModule.objects.filter(
            id=data.get("module_id") or data.get("module")).first()
        if module is None:
            return Response({"detail": "Module not found."},
                            status=status.HTTP_404_NOT_FOUND)
        title = str(data.get("title") or "").strip()[:255] \
            or f"{provider.title()} embed"
        is_video = provider in ("youtube", "vimeo")
        item = ContentItem.objects.create(
            module=module,
            title=title,
            content_type="video_embed" if is_video else "link",
            video_url=url if is_video else "",
            external_url="" if is_video else url,
            source_provider=provider,
            order=_next_order(module),
            is_published=bool(data.get("is_published", True)),
        )
        return Response(ContentItemSerializer(item).data,
                        status=status.HTTP_201_CREATED)
