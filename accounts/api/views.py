"""Auth API views — login, logout, current-user, CSRF, tenant-info."""
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.conf import settings
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from accounts.models.custom_user import CustomUser
from .serializers import (
    ChangePasswordSerializer,
    LoginSerializer,
    UserSerializer,
    UserUpdateSerializer,
)
from core_platform.api import rate_limit
from core_platform.audit import AuditLogger, AuditEventSeverity, AuditEventAction


@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf_view(request):
    """GET /api/auth/csrf/ — set CSRF cookie so the SPA can POST."""
    return Response({"detail": "CSRF cookie set."})


@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def i18n_view(request):
    """GET /api/i18n/ — public: available languages + the active language.

    Resolution: user preference → tenant default → settings default. The SPA
    reads this before mounting so first paint is already localized.
    """
    from django.utils.translation import get_language

    languages = [
        {"code": code, "name": str(name)} for code, name in settings.LANGUAGES
    ]

    language = None
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        language = getattr(user, "preferred_language", "") or None
    if not language:
        tenant = getattr(request, "tenant", None)
        language = getattr(tenant, "default_language", "") or None
    if not language:
        language = settings.LANGUAGE_CODE
    return Response({"languages": languages, "language": language})


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def language_update_view(request):
    """PATCH /api/auth/language/ {language} — set the user's preferred language.

    Empty string resets to the tenant default. The response activates the
    language so subsequent API messages on this session follow it too.
    """
    from django.utils.translation import activate, get_language

    language = (request.data.get("language") or "").strip()
    valid_codes = {code for code, _ in settings.LANGUAGES}
    if language and language not in valid_codes:
        return Response({"language": [f"Unsupported language. Valid: {', '.join(sorted(valid_codes))}."]},
                        status=status.HTTP_400_BAD_REQUEST)

    request.user.preferred_language = language
    request.user.save(update_fields=["preferred_language"])
    if language:
        activate(language)
    return Response({"language": language or get_language(),
                     "detail": "Language preference saved."})


@api_view(["GET"])
@permission_classes([AllowAny])
def tenant_info_view(request):
    """GET /api/tenant-info/ — public tenant branding info."""
    tenant = request.tenant
    logo_url = None
    if tenant.logo:
        logo_url = tenant.logo.url

    # Public SSO availability so the SPA can render the sign-in button
    # without leaking any configuration details.
    from accounts.models.sso_config import SsoConfig
    sso = SsoConfig.objects.filter(enabled=True).first()

    return Response({
        "organization_name": tenant.organization_name,
        "logo_url": logo_url,
        "brand_color": tenant.brand_color or "#000000",
        "features": {
            "allow_instructor_course_creation": tenant.allow_instructor_course_creation,
            "sso_enabled": bool(sso),
            "sso_label": (sso.label if sso and sso.label else "Sign in with SSO") if sso else "",
        },
    })


@api_view(["POST"])
@permission_classes([AllowAny])
@rate_limit("login")
def login_view(request):
    """POST /api/auth/login/ — session-based login."""
    serializer = LoginSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    user = authenticate(
        request,
        username=serializer.validated_data["email"],
        password=serializer.validated_data["password"],
    )
    if user is None:
        AuditLogger().log(
            actor=CustomUser(id=0, email=serializer.validated_data.get("email", "unknown"), role="unknown"),
            action=AuditEventAction.LOGIN_FAILURE,
            target_type="user",
            target_id=serializer.validated_data.get("email", "unknown"),
            severity=AuditEventSeverity.WARNING,
            request=request,
        )
        return Response(
            {"detail": "Invalid email or password."},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    if not user.is_active:
        return Response(
            {"detail": "This account is inactive."},
            status=status.HTTP_403_FORBIDDEN,
        )

    login(request, user)

    # MFA: if the user has a confirmed TOTP device, mark the session as
    # pending verification. The SPA shows the code entry step and calls
    # /api/auth/mfa/verify/ to upgrade the session to fully verified.
    from django_otp.plugins.otp_totp.models import TOTPDevice
    if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
        request.session["mfa_pending"] = True
        request.session.pop("mfa_verified", None)
        return Response(
            {**UserSerializer(user).data, "mfa_required": True},
        )
    request.session["mfa_verified"] = True
    AuditLogger().log(
        actor=user,
        action=AuditEventAction.LOGIN_SUCCESS,
        target_type="user",
        target_id=user.id,
        severity=AuditEventSeverity.INFO,
        request=request,
    )
    return Response(UserSerializer(user).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def logout_view(request):
    """POST /api/auth/logout/ — session logout."""
    logout(request)
    return Response({"detail": "Logged out."})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me_view(request):
    """GET /api/auth/me/ — return the current user's profile."""
    return Response(UserSerializer(request.user).data)


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def me_update_view(request):
    """PATCH /api/auth/me/ — update current user's profile."""
    serializer = UserUpdateSerializer(request.user, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(UserSerializer(request.user).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("password_reset")
def change_password_view(request):
    """POST /api/auth/change-password/ — self-service password change.

    Verifies the current password, enforces AUTH_PASSWORD_VALIDATORS, hashes
    the new password, keeps the session alive (update_session_auth_hash) and
    writes an audit event.
    """
    serializer = ChangePasswordSerializer(
        data=request.data, context={"request": request}
    )
    serializer.is_valid(raise_exception=True)
    serializer.save()

    # Keep the user logged in instead of invalidating their session.
    update_session_auth_hash(request, request.user)

    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.PASSWORD_RESET,
        target_type="user",
        target_id=request.user.id,
        severity=AuditEventSeverity.INFO,
        request=request,
    )
    return Response({"detail": "Password changed successfully."})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def user_search_view(request):
    """GET /api/users/search/?q=&role=student — search users by name/email with role filter."""
    query = request.query_params.get("q", "")
    role = request.query_params.get("role", "")
    qs = CustomUser.objects.filter(is_active=True)
    if query:
        from django.db.models import Q
        qs = qs.filter(
            Q(email__icontains=query) |
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(staff_id__icontains=query)
        )
    if role:
        qs = qs.filter(role=role)
    qs = qs[:20]
    return Response([
        {"id": u.id, "email": u.email, "first_name": u.first_name,
         "last_name": u.last_name, "role": u.role, "staff_id": u.staff_id}
        for u in qs
    ])
