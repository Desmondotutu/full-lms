"""
MFA (TOTP) endpoints — authenticator-app two-factor with recovery codes.

Flow:
1. POST /api/auth/mfa/setup/      → generates a pending TOTP device,
                                    returns the secret + otpauth:// URI (QR).
2. POST /api/auth/mfa/activate/   → confirms a valid code from the app;
                                    device becomes confirmed, recovery codes
                                    are generated and returned ONCE.
3. POST /api/auth/mfa/verify/     → during login (session holds a pending-MFA
                                    flag), a valid TOTP or recovery code
                                    upgrades the session to fully verified.
4. POST /api/auth/mfa/disable/    → password-gated removal of all devices.

Login integration: login_view sets request.session['mfa_pending']=True when
the user has a confirmed device; the SPA then collects a code and calls
verify(). Protected APIs require session verification via RequireMFAVerified.
"""

import base64
import io

from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice
from django_otp.util import random_number_token
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core_platform.api import rate_limit
from core_platform.audit import AuditEventAction, AuditEventSeverity, AuditLogger

MFA_SESSION_KEY = "mfa_verified"
MFA_PENDING_KEY = "mfa_pending"
RECOVERY_DEVICE_NAME = "recovery-codes"
RECOVERY_CODE_COUNT = 8


class MFAPendingError(Exception):
    """Raised when an MFA-pending session touches a protected endpoint."""


class MFAEnforcementMiddleware:
    """Blocks API requests from sessions with pending MFA verification.

    When a user with a confirmed device logs in, the session carries
    mfa_pending=True. Everything except the MFA verify/status endpoints and
    auth basics returns 403 until verify() upgrades the session.
    """

    ALLOWED_PREFIXES = (
        "/api/auth/mfa/verify/",
        "/api/auth/mfa/status/",
        "/api/auth/passkey/auth/begin/",  # passkey as second factor — same trust level as mfa/verify
        "/api/auth/passkey/auth/finish/",
        "/api/auth/sso/callback/",  # SSO round trip must finish even when MFA-pending
        "/api/auth/logout/",
        "/api/auth/csrf/",
        "/api/auth/me/",
        "/static/",
        "/health/",
        "/metrics/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.path.startswith("/api/")
            and request.session.get(MFA_PENDING_KEY)
            and not request.path.startswith(self.ALLOWED_PREFIXES)
        ):
            # RFC 9457-style problem detail; middleware runs outside DRF's
            # exception handler, so respond directly instead of raising.
            from django.http import JsonResponse

            return JsonResponse(
                {
                    "type": "about:blank",
                    "title": "MFA Verification Required",
                    "status": 403,
                    "detail": "MFA verification required.",
                },
                status=403,
            )
        return self.get_response(request)


def _has_confirmed_device(user) -> bool:
    return TOTPDevice.objects.filter(user=user, confirmed=True).exists()


def _recovery_device(user):
    device, _ = StaticDevice.objects.get_or_create(
        user=user,
        name=RECOVERY_DEVICE_NAME,
        defaults={"confirmed": True},
    )
    return device


def _mark_verified(request) -> None:
    request.session[MFA_SESSION_KEY] = True
    request.session.pop(MFA_PENDING_KEY, None)
    request.session.cycle_key()


def _log(request, action: str, severity: str = AuditEventSeverity.INFO, **meta) -> None:
    AuditLogger().log(
        actor=request.user,
        action=action,
        target_type="user",
        target_id=request.user.id,
        severity=severity,
        request=request,
        metadata=meta or None,
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def mfa_setup_view(request):
    """POST /api/auth/mfa/setup/ — begin enrollment; returns secret + QR data."""
    # Replace any previous unconfirmed device (fresh secret each attempt)
    TOTPDevice.objects.filter(user=request.user, confirmed=False).delete()

    device = TOTPDevice.objects.create(
        user=request.user,
        name="authenticator",
        confirmed=False,
        digits=6,
        tolerance=1,  # ±30s clock skew
    )

    # Provisioning URI for authenticator apps (Google/Microsoft/Authy)
    import urllib.parse

    from django.conf import settings as django_settings

    tenant_name = getattr(django_settings, "PLATFORM_NAME", "AviatoLMS")
    issuer = urllib.parse.quote(f"AviatoLMS:{tenant_name}")
    label = urllib.parse.quote(request.user.email)
    secret = base64.b32encode(device.bin_key).decode()
    otpauth = f"otpauth://totp/{issuer}:{label}?secret={secret}&issuer={issuer}&digits=6"

    # QR code PNG as data URL (pure-python via pyotp's dependency chain)
    qr_data_url = None
    try:
        import qrcode

        img = qrcode.make(otpauth)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        qr_data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except ImportError:
        pass  # SPA falls back to manual secret entry

    return Response(
        {
            "secret": secret,
            "otpauth_url": otpauth,
            "qr_data_url": qr_data_url,
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("login")
def mfa_activate_view(request):
    """POST /api/auth/mfa/activate/ {code} — confirm enrollment; return recovery codes once."""
    code = (request.data.get("code") or "").strip()
    device = TOTPDevice.objects.filter(user=request.user, confirmed=False).first()
    if not device:
        return Response(
            {"detail": "No pending MFA setup. Call setup first."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not code or not device.verify_token(code):
        return Response(
            {"detail": "Invalid code. Check your authenticator app and try again."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    device.confirmed = True
    device.save(update_fields=["confirmed"])

    # Generate recovery codes (shown once)
    recovery = _recovery_device(request.user)
    recovery.token_set.all().delete()
    tokens = [random_number_token(8) for _ in range(RECOVERY_CODE_COUNT)]
    StaticToken.objects.bulk_create([StaticToken(device=recovery, token=t) for t in tokens])

    _log(request, AuditEventAction.MFA_ENROLLED)
    _mark_verified(request)

    return Response(
        {
            "detail": "MFA is now active.",
            "recovery_codes": tokens,
            "note": "Store these recovery codes securely — they are shown only once.",
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("login")
def mfa_verify_view(request):
    """POST /api/auth/mfa/verify/ {code} — complete login for pending-MFA sessions.

    Accepts a TOTP code or a recovery code (recovery codes are single-use).
    """
    code = (request.data.get("code") or "").strip()
    if not request.session.get(MFA_PENDING_KEY):
        return Response(
            {"detail": "No pending MFA verification."}, status=status.HTTP_400_BAD_REQUEST
        )
    if not code:
        return Response({"detail": "Code is required."}, status=status.HTTP_400_BAD_REQUEST)

    # Try TOTP first
    for device in TOTPDevice.objects.filter(user=request.user, confirmed=True):
        if device.verify_token(code):
            _log(request, AuditEventAction.MFA_VERIFIED, method="totp")
            _mark_verified(request)
            return Response({"detail": "MFA verified.", "verified": True})

    # Try recovery codes (single-use)
    recovery = StaticDevice.objects.filter(
        user=request.user,
        name=RECOVERY_DEVICE_NAME,
        confirmed=True,
    ).first()
    if recovery and recovery.verify_token(code):
        remaining = recovery.token_set.count()
        _log(request, AuditEventAction.MFA_VERIFIED, method="recovery", remaining=remaining)
        _mark_verified(request)
        return Response(
            {
                "detail": "MFA verified via recovery code.",
                "verified": True,
                "recovery_codes_remaining": remaining,
            }
        )

    _log(
        request, AuditEventAction.MFA_VERIFIED, method="failed", severity=AuditEventSeverity.WARNING
    )
    return Response({"detail": "Invalid code."}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("login")
def mfa_disable_view(request):
    """POST /api/auth/mfa/disable/ {password} — remove MFA (password required)."""
    password = request.data.get("password") or ""
    if not request.user.check_password(password):
        return Response({"detail": "Password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)

    TOTPDevice.objects.filter(user=request.user).delete()
    StaticDevice.objects.filter(user=request.user, name=RECOVERY_DEVICE_NAME).delete()
    request.session.pop(MFA_SESSION_KEY, None)
    request.session.pop(MFA_PENDING_KEY, None)

    _log(request, "mfa.disabled")
    return Response({"detail": "MFA disabled."})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def mfa_recovery_regenerate_view(request):
    """POST /api/auth/mfa/recovery/regenerate/ {password} — new recovery codes."""
    password = request.data.get("password") or ""
    if not request.user.check_password(password):
        return Response({"detail": "Password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)
    if not _has_confirmed_device(request.user):
        return Response({"detail": "MFA is not enabled."}, status=status.HTTP_400_BAD_REQUEST)

    recovery = _recovery_device(request.user)
    recovery.token_set.all().delete()
    tokens = [random_number_token(8) for _ in range(RECOVERY_CODE_COUNT)]
    StaticToken.objects.bulk_create([StaticToken(device=recovery, token=t) for t in tokens])
    return Response({"recovery_codes": tokens, "note": "Previous recovery codes are now invalid."})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def mfa_status_view(request):
    """GET /api/auth/mfa/status/ — enrollment state for the SPA."""
    return Response(
        {
            "enabled": _has_confirmed_device(request.user),
            "session_verified": bool(request.session.get(MFA_SESSION_KEY)),
            "recovery_codes_remaining": (
                _recovery_device(request.user).token_set.count()
                if _has_confirmed_device(request.user)
                else 0
            ),
        }
    )
