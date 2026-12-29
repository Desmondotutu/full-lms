"""Admin platform settings API (P3 H6 branding + H10 quotas).

- GET/PATCH /api/admin/branding/ — the singleton PlatformBranding row
  (platform name, logo upload, brand colour, login heading/text).
  PATCH accepts multipart (logo file) or JSON; ``remove_logo=true``
  clears the uploaded logo back to the env THEME_LOGO_URL fallback.
- GET/PATCH /api/admin/quotas/ — max upload file size + per-course
  storage quota (AdminSetting ``upload_quotas``).
- GET /api/admin/quotas/courses/ — per-course storage usage vs quota
  for the admin display (``?search=`` filters by code/title).

Gated to institution/platform admins: TENANT_MANAGE (institution_admin)
or SYSTEM_SETTINGS_MANAGE / PLATFORM_MANAGE (platform_admin). Every
mutation is audit-logged.
"""
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core_platform.audit import AuditEventAction, AuditLogger
from core_platform.models import PlatformBranding
from core_platform.quotas import (
    QuotaExceeded,
    get_quota_settings,
    set_quota_settings,
    validate_upload_size,
)
from core_platform.rbac import Permission, require_any_perm

_ADMIN_PERMS = (
    Permission.TENANT_MANAGE,
    Permission.SYSTEM_SETTINGS_MANAGE,
    Permission.PLATFORM_MANAGE,
)

_LOGO_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "svg", "webp"}


def branding_payload(request, branding: PlatformBranding | None) -> dict:
    """Effective branding: DB values first, env fallback per field."""
    logo_url = None
    if branding is not None and branding.logo:
        try:
            # Serve the logo exactly like profile avatars
            # (accounts.api.serializers.avatar_url_for_profile): the
            # storage URL as-is — relative ``/media/branding/...`` for
            # local storage, absolute signed URL for S3. Do NOT wrap it
            # in build_absolute_uri: that pinned the <img> to the API
            # origin (e.g. http://localhost:8000) while the SPA runs on
            # another origin (Vite :3000 in dev), so the header logo
            # failed to load even though same-origin avatar images —
            # proxied /media in dev, reverse-proxied in production —
            # displayed fine (29 Dec 2026). Production must likewise
            # serve /media same-origin (reverse proxy) or use S3.
            logo_url = branding.logo.url
        except Exception:
            logo_url = None
        if logo_url and "?" not in logo_url and branding.updated_at:
            # Re-uploading a logo with the same filename reuses the same
            # URL; cache-bust so browsers drop the previous image.
            # Skipped when the URL already carries a query string
            # (signed S3 URLs must not be altered).
            logo_url = f"{logo_url}?v={int(branding.updated_at.timestamp())}"
    if not logo_url:
        logo_url = settings.THEME_LOGO_URL or None
    return {
        "platform_name": (
            (branding.platform_name if branding else "")
            or settings.PLATFORM_NAME
        ),
        "logo_url": logo_url,
        "has_uploaded_logo": bool(branding and branding.logo),
        "brand_color": (
            (branding.brand_color if branding else "")
            or settings.BRAND_COLOR
            or "#000000"
        ),
        "login_heading": branding.login_heading if branding else "",
        "login_text": branding.login_text if branding else "",
        "updated_at": branding.updated_at if branding else None,
    }


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser, JSONParser])
@require_any_perm(*_ADMIN_PERMS)
def admin_branding_view(request):
    """GET/PATCH /api/admin/branding/ — admin-editable branding (H6)."""
    branding = PlatformBranding.load()
    if request.method == "GET":
        return Response(branding_payload(request, branding))

    data = request.data
    for field, max_length in (
        ("platform_name", 120), ("brand_color", 7), ("login_heading", 160),
    ):
        if field in data:
            value = str(data.get(field) or "").strip()
            if len(value) > max_length:
                return Response(
                    {field: [f"Must be at most {max_length} characters."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            setattr(branding, field, value)
    if "login_text" in data:
        branding.login_text = str(data.get("login_text") or "").strip()

    logo = request.FILES.get("logo")
    if logo is not None:
        ext = (logo.name or "").rsplit(".", 1)[-1].lower()
        if ext not in _LOGO_EXTENSIONS:
            return Response(
                {"logo": [f"Logo must be one of: {', '.join(sorted(_LOGO_EXTENSIONS))}."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            validate_upload_size(logo)
        except QuotaExceeded as exc:
            return Response({"logo": [str(exc)]},
                            status=status.HTTP_400_BAD_REQUEST)
        if branding.logo:
            branding.logo.delete(save=False)
        branding.logo = logo
    elif str(data.get("remove_logo", "")).lower() in ("1", "true", "yes"):
        if branding.logo:
            branding.logo.delete(save=False)
        branding.logo = None

    branding.updated_by = request.user
    try:
        branding.full_clean(exclude=["logo", "updated_by"])
    except DjangoValidationError as exc:
        return Response(exc.message_dict, status=status.HTTP_400_BAD_REQUEST)
    branding.save()
    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.SETTINGS_BRAND_UPDATED,
        target_type="platform_branding",
        target_id=branding.pk,
        request=request,
        metadata={
            "platform_name": branding.platform_name,
            "brand_color": branding.brand_color,
            "has_uploaded_logo": bool(branding.logo),
        },
    )
    return Response(branding_payload(request, branding))


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
@require_any_perm(*_ADMIN_PERMS)
def admin_quotas_view(request):
    """GET/PATCH /api/admin/quotas/ — upload/storage quotas (H10).

    PATCH body: {max_upload_file_size_mb, per_course_storage_quota_mb}
    (either may be omitted; per-course 0 = unlimited).
    """
    if request.method == "GET":
        return Response(get_quota_settings())
    try:
        updated = set_quota_settings(
            max_upload_file_size_mb=request.data.get("max_upload_file_size_mb"),
            per_course_storage_quota_mb=request.data.get(
                "per_course_storage_quota_mb"),
            user=request.user,
        )
    except ValueError as exc:
        errors = exc.args[0] if exc.args and isinstance(exc.args[0], dict) else {
            "detail": str(exc),
        }
        return Response(errors, status=status.HTTP_400_BAD_REQUEST)
    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.SETTINGS_QUOTAS_UPDATED,
        target_type="admin_setting",
        target_id="upload_quotas",
        request=request,
        metadata=updated,
    )
    return Response(updated)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
@require_any_perm(*_ADMIN_PERMS)
def admin_course_quotas_view(request):
    """GET /api/admin/quotas/courses/?search= — usage per course (H10)."""
    from django.db.models import Q

    from academic.models import Course
    from academic.services.storage_quota import course_quota_status

    qs = Course.objects.all().order_by("code")
    search = (request.query_params.get("search") or "").strip()
    if search:
        qs = qs.filter(Q(code__icontains=search) | Q(title__icontains=search))
    # Usage walks storage per course; cap the page so the admin display
    # stays fast on large catalogues (search narrows further).
    courses = list(qs[:100])
    return Response({
        "quotas": get_quota_settings(),
        "courses": [
            {
                "id": course.id,
                "code": course.code,
                "title": course.title,
                **course_quota_status(course),
            }
            for course in courses
        ],
        "truncated": qs.count() > len(courses),
    })
