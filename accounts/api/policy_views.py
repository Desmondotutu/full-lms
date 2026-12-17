"""
Admin policy endpoints for the ADMIN-TAB-UI-SPEC panel (Phase 1).

Read-only surfaces that render the REAL enforced policy instead of faking
editable settings without a backing store:
  GET /api/admin/password-policy/    — AUTH_PASSWORD_VALIDATORS + lockout consts
  GET /api/admin/session-policy/     — session cookie age / security flags
  GET /api/admin/notification-defaults/ — global channel defaults

Every handler is staff/RBAC-gated.
"""

from django.conf import settings
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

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
    if request.user.role not in ("institution_admin", "platform_admin"):
        return Response(
            {"detail": "You do not have permission to perform this action."}, status=403
        )

    validator_names = [
        spec.get("NAME", "").rsplit(".", 1)[-1] for spec in settings.AUTH_PASSWORD_VALIDATORS
    ]
    validators = [{"name": v, "summary": _validator_summary(v)} for v in validator_names]
    return Response(
        {
            "min_length": MIN_PASSWORD_LENGTH,
            "validators": validators,
            "lockout": {
                "threshold": getattr(settings, "LOGIN_LOCKOUT_THRESHOLD", 5),
                "window_minutes": getattr(settings, "LOGIN_LOCKOUT_WINDOW_SECONDS", 15 * 60) // 60,
                "duration_minutes": getattr(settings, "LOGIN_LOCKOUT_DURATION_SECONDS", 15 * 60)
                // 60,
            },
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def session_policy_view(request):
    """GET /api/admin/session-policy/ — deployed session configuration."""
    if request.user.role not in ("institution_admin", "platform_admin"):
        return Response(
            {"detail": "You do not have permission to perform this action."}, status=403
        )

    return Response(
        {
            "timeout_minutes": round(settings.SESSION_COOKIE_AGE / 60),
            "concurrent_session_policy": "multiple",
            "secure_cookie": bool(settings.SESSION_COOKIE_SECURE),
            "source": "Django settings (deployed)",
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def notification_defaults_view(request):
    """GET /api/admin/notification-defaults/ — per-event channel defaults.

    Mirrors the real Phase F preference model (per-event in_app/email/digest
    with the code defaults every user starts from). A global override store
    does not exist yet, so this stays read-only — §4.1: omit, do not fake.
    """
    if request.user.role not in ("institution_admin", "platform_admin"):
        return Response(
            {"detail": "You do not have permission to perform this action."}, status=403
        )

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


def _is_valid_hex(value: str) -> bool:
    v = value.lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    return len(v) == 6 and all(c in "0123456789abcdefABCDEF" for c in v)
