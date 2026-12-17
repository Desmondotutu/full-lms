"""
Self-service account access flows: password reset + invitation activation.

Design:
- Tokens are stateless, single-purpose and time-limited, built on Django's
  PasswordResetTokenGenerator (invalidated when password/last_login/email/
  is_active changes). No token rows to leak or clean up.
- forgot_password always returns 200 — never reveals whether an email exists.
- accept-invite sets the initial password, marks the email verified, and
  signs the user in.
- All flows are rate limited and audited.
"""

from django.contrib.auth import get_user_model, login
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.utils.translation import gettext as _
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core_platform.api import rate_limit
from core_platform.audit import AuditEventAction, AuditEventSeverity, AuditLogger
from flexicash.settings import DEFAULT_FROM_EMAIL, FRONTEND_URL

from .serializers import UserSerializer

User = get_user_model()

_account_token_generator = PasswordResetTokenGenerator()


def _encode_uid(user) -> str:
    return urlsafe_base64_encode(force_bytes(user.pk))


def _decode_uid(uidb64: str):
    try:
        return User.objects.get(pk=force_str(urlsafe_base64_decode(uidb64)))
    except Exception:
        return None


def _token_ok(user, token: str) -> bool:
    return bool(user and token and _account_token_generator.check_token(user, token))


def _client_ip(request) -> str:
    return request.META.get("REMOTE_ADDR", "unknown")


def _frontend_base_url(request) -> str:
    """Tenant-aware SPA base URL for email links.

    Rebuilds the origin from the incoming request so tenant subdomains
    (demo.localhost:3000 → demo.localhost:3000) land their users on the
    correct tenant. In DEBUG, the Django port is swapped for the Vite dev
    port (the SPA routes live there). Falls back to settings.FRONTEND_URL
    when the request origin is unavailable (background/Celery contexts).
    """
    try:
        scheme = "https" if request.is_secure() else "http"
        host = request.get_host()
        if host:
            from django.conf import settings

            if settings.DEBUG and host.endswith(":8000"):
                host = host[: -len(":8000")] + ":3000"
            return f"{scheme}://{host}"
    except Exception:
        pass
    return FRONTEND_URL


# ─────────────────────────────────────────────────────────────────────────────
# Forgot password — email a reset link (anti-enumeration: always 200)
# ─────────────────────────────────────────────────────────────────────────────


@api_view(["POST"])
@permission_classes([AllowAny])
@rate_limit("password_reset")
def forgot_password_view(request):
    """POST /api/auth/forgot-password/ {email} — send reset link if the account exists."""
    email = (request.data.get("email") or "").strip().lower()
    if email:
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user:
            token = _account_token_generator.make_token(user)
            uid = _encode_uid(user)
            reset_url = f"{_frontend_base_url(request)}/reset-password?uid={uid}&token={token}"
            # Email in the SUBJECT's language (not the requester's session)
            from django.utils.translation import activate, get_language

            previous_language = get_language()
            subject_language = getattr(user, "preferred_language", "") or None
            if subject_language:
                activate(subject_language)
            try:
                send_mail(
                    subject=str(_("Reset your password")),
                    message=(
                        _(
                            "Hi %(name)s,\n\n"
                            "We received a request to reset your password. Open the link below "
                            "within the next hour:\n\n%(link)s\n\n"
                            "If you didn't request this, you can safely ignore this email."
                        )
                        % {"name": user.first_name or user.email, "link": reset_url}
                    ),
                    from_email=DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=False,
                )
            finally:
                if subject_language:
                    activate(previous_language)
            AuditLogger().log(
                actor=CustomUserShim(email=email),
                action=AuditEventAction.PASSWORD_RESET,
                target_type="user",
                target_id=user.id,
                severity=AuditEventSeverity.INFO,
                request=request,
                metadata={"flow": "forgot-password"},
            )
    # Same response regardless of account existence (no user enumeration).
    return Response({"detail": "If an account with that email exists, a reset link has been sent."})


class CustomUserShim:
    """Minimal actor for audit logging when no authenticated user exists."""

    def __init__(self, email: str):
        self.id = 0
        self.email = email
        self.role = "unknown"


# ─────────────────────────────────────────────────────────────────────────────
# Reset password — consume the token, set the new password
# ─────────────────────────────────────────────────────────────────────────────


@api_view(["POST"])
@permission_classes([AllowAny])
@rate_limit("password_reset")
def reset_password_view(request):
    """POST /api/auth/reset-password/ {uid, token, new_password, confirm_password}."""
    uid = request.data.get("uid") or ""
    token = request.data.get("token") or ""
    new_password = request.data.get("new_password") or ""
    confirm_password = request.data.get("confirm_password") or ""

    user = _decode_uid(uid)
    if not _token_ok(user, token):
        return Response(
            {"detail": "This reset link is invalid or has expired."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if new_password != confirm_password:
        return Response(
            {"confirm_password": ["Passwords do not match."]},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        return Response({"new_password": list(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

    user.set_password(new_password)
    user.is_active = True  # resetting proves ownership; also reactivates locked-out users
    user.save(update_fields=["password", "is_active"])

    AuditLogger().log(
        actor=user,
        action=AuditEventAction.PASSWORD_RESET,
        target_type="user",
        target_id=user.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"flow": "reset-password"},
    )
    return Response({"detail": "Password reset successful. You can now sign in."})


# ─────────────────────────────────────────────────────────────────────────────
# Accept invitation — invited user sets initial password (no old password)
# ─────────────────────────────────────────────────────────────────────────────


@api_view(["POST"])
@permission_classes([AllowAny])
@rate_limit("password_reset")
def accept_invitation_view(request):
    """POST /api/auth/accept-invitation/ {uid, token, new_password, confirm_password}.

    The token is the same generator, but the account must still be in its
    invited state (no usable password). Marks the email verified and signs
    the user in.
    """
    uid = request.data.get("uid") or ""
    token = request.data.get("token") or ""
    new_password = request.data.get("new_password") or ""
    confirm_password = request.data.get("confirm_password") or ""

    user = _decode_uid(uid)
    if not _token_ok(user, token):
        return Response(
            {"detail": "This invitation link is invalid or has expired."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if user.has_usable_password():
        return Response(
            {"detail": "This invitation has already been used. Try signing in instead."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if new_password != confirm_password:
        return Response(
            {"confirm_password": ["Passwords do not match."]},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        return Response({"new_password": list(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

    user.set_password(new_password)
    user.is_email_verified = True
    user.is_active = True
    user.save(update_fields=["password", "is_email_verified", "is_active"])

    # Sign the user in on the tenant the invitation was created in.
    login(request, user)

    AuditLogger().log(
        actor=user,
        action=AuditEventAction.LOGIN_SUCCESS,
        target_type="user",
        target_id=user.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"flow": "invitation-accepted"},
    )
    return Response(
        {"detail": "Welcome! Your account is ready.", "user": UserSerializer(user).data}
    )


# ─────────────────────────────────────────────────────────────────────────────
# Admin invitation — create (or re-invite) a user and email the activation link
# ─────────────────────────────────────────────────────────────────────────────


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def invite_user_view(request):
    """POST /api/auth/invite-user/ {email, first_name, last_name, role}.

    Admin-only. Creates an inactive user with an unusable password and emails
    the activation link. If the user already exists without a usable password
    (stale invite), re-sends the link. If they exist with a password, declines.
    """
    from core_platform.rbac import Permission, has_permission

    if not has_permission(request.user, Permission.TENANT_MANAGE_USERS):
        return Response(
            {"detail": "You do not have permission to invite users."},
            status=status.HTTP_403_FORBIDDEN,
        )

    email = (request.data.get("email") or "").strip().lower()
    first_name = (request.data.get("first_name") or "").strip()
    last_name = (request.data.get("last_name") or "").strip()
    role = request.data.get("role") or "student"

    if not email or "@" not in email:
        return Response(
            {"email": ["A valid email is required."]}, status=status.HTTP_400_BAD_REQUEST
        )

    existing = User.objects.filter(email__iexact=email).first()
    if existing and existing.has_usable_password():
        return Response(
            {"email": ["A user with this email already exists."]},
            status=status.HTTP_409_CONFLICT,
        )
    if existing:
        user = existing  # re-invite
    else:
        user = User.objects.create(
            email=email,
            first_name=first_name,
            last_name=last_name,
            role=role,
            is_active=False,  # activated on accept-invitation
        )
        user.set_unusable_password()
        user.save()

    token = _account_token_generator.make_token(user)
    uid = _encode_uid(user)
    invite_url = f"{_frontend_base_url(request)}/accept-invite?uid={uid}&token={token}"
    from django.conf import settings as django_settings

    org_name = getattr(django_settings, "PLATFORM_NAME", "AviatoLMS")
    send_mail(
        subject=str(_("You've been invited to %(org)s") % {"org": org_name}),
        message=(
            _(
                "Hi %(name)s,\n\n"
                "You've been invited to join %(org)s on AviatoLMS.\n"
                "Set your password to activate your account:\n\n%(link)s\n\n"
                "This link expires in 72 hours."
            )
            % {"name": user.first_name or user.email, "org": org_name, "link": invite_url}
        ),
        from_email=DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )

    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.USER_INVITED,
        target_type="user",
        target_id=user.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"invited_email": user.email, "role": user.role},
    )
    return Response(
        {"detail": f"Invitation sent to {user.email}.", "user_id": user.id},
        status=status.HTTP_201_CREATED,
    )
