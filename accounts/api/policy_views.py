"""
Admin policy endpoints for the ADMIN-TAB-UI-SPEC panel (Phase 1).

Read-only surfaces that render the REAL enforced policy instead of faking
editable settings without a backing store:
  GET /api/admin/password-policy/    — AUTH_PASSWORD_VALIDATORS + lockout consts
  GET /api/admin/session-policy/     — session cookie age / security flags
  GET /api/admin/notification-defaults/ — global channel defaults
  PATCH /api/admin/tenants/self/     — re-brand current tenant (contrast gate)

Every handler is staff/RBAC-gated; the brand patch is audit-logged (§4.2).
"""
from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core_platform.audit import AuditLogger, AuditEventAction
from core_platform.rbac import has_permission, Permission as Perm

from tenants.models import Tenant

MIN_PASSWORD_LENGTH = 8


def _validator_summary(name: str) -> str:
    summaries = {
        "MinimumLengthValidator": f"At least {MIN_PASSWORD_LENGTH} characters.",
        "UserAttributeSimilarityValidator": "Cannot be too similar to your name or email.",
        "CommonPasswordValidator": "Cannot be a commonly-used password.",
        "NumericPasswordValidator": "Cannot be entirely numeric.",
    }
    return summaries.get(name, name)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def password_policy_view(request):
    """GET /api/admin/password-policy/ — the validators login actually enforces."""
    if request.user.role not in ("tenant_admin", "platform_admin"):
        return Response({"detail": "You do not have permission to perform this action."}, status=403)

    validator_names = [
        spec.get("NAME", "").rsplit(".", 1)[-1]
        for spec in settings.AUTH_PASSWORD_VALIDATORS
    ]
    validators = [
        {"name": v, "summary": _validator_summary(v)}
        for v in validator_names
    ]
    return Response({
        "min_length": MIN_PASSWORD_LENGTH,
        "validators": validators,
        "lockout": {
            "threshold": getattr(settings, "LOGIN_LOCKOUT_THRESHOLD", 5),
            "window_minutes": getattr(settings, "LOGIN_LOCKOUT_WINDOW_SECONDS", 15 * 60) // 60,
            "duration_minutes": getattr(settings, "LOGIN_LOCKOUT_DURATION_SECONDS", 15 * 60) // 60,
        },
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def session_policy_view(request):
    """GET /api/admin/session-policy/ — deployed session configuration."""
    if request.user.role not in ("tenant_admin", "platform_admin"):
        return Response({"detail": "You do not have permission to perform this action."}, status=403)

    return Response({
        "timeout_minutes": round(settings.SESSION_COOKIE_AGE / 60),
        "concurrent_session_policy": "multiple",
        "secure_cookie": bool(settings.SESSION_COOKIE_SECURE),
        "source": "Django settings (deployed)",
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def notification_defaults_view(request):
    """GET /api/admin/notification-defaults/ — per-event channel defaults.

    Mirrors the real Phase F preference model (per-event in_app/email/digest
    with the code defaults every user starts from). A global override store
    does not exist yet, so this stays read-only — §4.1: omit, do not fake.
    """
    if request.user.role not in ("tenant_admin", "platform_admin"):
        return Response({"detail": "You do not have permission to perform this action."}, status=403)

    from academic.api.phase_f_views import NOTIFICATION_EVENT_KEYS

    # Code defaults for a user with no stored preferences (in_app on,
    # email/digest off) — mirrors NotificationPreferenceViewSet.list().
    events = [
        {
            "event": event,
            "label": event.replace("_", " ").title(),
            "in_app": True,
            "email": False,
            "digest": False,
        }
        for event in NOTIFICATION_EVENT_KEYS
    ]
    return Response({"events": events})


# ── Brand self-patch (contrast gate on the server too) ────────────────

MIN_CONTRAST = 4.5


def _relative_luminance(hex_color: str) -> float:
    value = hex_color.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    try:
        red, green, blue = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, IndexError):
        return 0.0

    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def _contrast_ratio(a: str, b: str) -> float:
    la, lb = _relative_luminance(a), _relative_luminance(b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def tenant_self_patch_view(request):
    """PATCH /api/admin/tenants/self/ — re-brand the CURRENT tenant.

    tenant_admin re-brands their own institution (TENANT_MANAGE); the field
    set is limited to brand_color. The contrast gate (UI_Design_Spec §4.5)
    is enforced here on the server as well as in the UI — a brand that fails
    contrast against white text cannot be saved (ADMIN-TAB-UI-SPEC §3.3).
    """
    user = request.user
    is_platform = user.role == "platform_admin" or has_permission(user, Perm.PLATFORM_MANAGE_TENANTS)

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        # Public-schema platform admin must name the tenant explicitly.
        tenant_id = request.data.get("tenant_id")
        if not (is_platform and tenant_id):
            return Response({"detail": "No tenant context."}, status=status.HTTP_400_BAD_REQUEST)
        tenant = Tenant.objects.filter(id=tenant_id).first()
        if tenant is None:
            return Response({"detail": "Tenant not found."}, status=status.HTTP_404_NOT_FOUND)
    elif not (is_platform or user.role == "tenant_admin"):
        return Response({"detail": "You do not have permission to perform this action."}, status=403)

    if "brand_color" not in request.data:
        return Response({"detail": "Nothing to update."}, status=status.HTTP_400_BAD_REQUEST)

    brand_color = (request.data.get("brand_color") or "").strip() or None
    if brand_color:
        if not _is_valid_hex(brand_color):
            return Response({"brand_color": ["Enter a hex color like #003366."]}, status=status.HTTP_400_BAD_REQUEST)
        ratio = _contrast_ratio(brand_color, "#ffffff")
        if ratio < MIN_CONTRAST:
            return Response(
                {"brand_color": [f"Contrast gate failed: white text on {brand_color} is {ratio:.2f}:1 "
                                 f"(minimum {MIN_CONTRAST}:1). Choose a darker color."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

    old_color = tenant.brand_color
    tenant.brand_color = brand_color
    tenant.save(update_fields=["brand_color"])

    AuditLogger().log(
        actor=user,
        action=AuditEventAction.SETTINGS_BRAND_UPDATED,
        target_type="tenant",
        target_id=tenant.id,
        severity="info",
        request=request,
        metadata={"before": str(old_color), "after": str(tenant.brand_color)},
    )

    return Response({"id": tenant.id, "brand_color": tenant.brand_color})


def _is_valid_hex(value: str) -> bool:
    v = value.lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    return len(v) == 6 and all(c in "0123456789abcdefABCDEF" for c in v)
