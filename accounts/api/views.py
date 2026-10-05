"""Auth API views — login, logout, current-user, CSRF, tenant-info."""
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.conf import settings
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from accounts.models.custom_user import CustomUser
from accounts.models.custom_user_profile import Profile
from .serializers import (
    ChangePasswordSerializer,
    LoginSerializer,
    ProfileSerializer,
    UserSerializer,
    UserUpdateSerializer,
    avatar_url_for,
    avatar_url_for_profile,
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
        # Whether *this caller* may add or remove catalogue courses, decided
        # server-side from their system roles plus the tenant flag above. The
        # SPA used to re-derive it as `role === 'tenant_admin' ||
        # (role === 'instructor' && flag)`, duplicating the rule in two
        # languages and getting it wrong for the Part VII roles (a
        # course_admin can create courses and is neither).
        "permissions": _caller_course_permissions(request.user, tenant),
    })


def _caller_course_permissions(user, tenant) -> dict:
    """Catalogue authority for `user`, for the SPA's button gating.

    Imports ``academic.services.course_access`` lazily: ``accounts`` is a
    shared app and must not gain a module-level dependency on a tenant app.
    An anonymous caller simply gets False/False, which is why this is called
    unconditionally from tenant-info (a public endpoint).
    """
    from academic.services.course_access import can_create_courses, can_delete_courses

    return {
        "can_create_courses": can_create_courses(user, tenant),
        "can_delete_courses": can_delete_courses(user),
    }


@api_view(["POST"])
@permission_classes([AllowAny])
@rate_limit("login")
def login_view(request):
    """POST /api/auth/login/ — session-based login.

    Sprint 3 hardening: repeated failures (>= LOGIN_LOCKOUT_THRESHOLD within
    LOGIN_LOCKOUT_WINDOW seconds) lock the account for LOGIN_LOCKOUT_DURATION
    seconds — even correct credentials are refused while locked, so leaked
    password lists can't be replayed. Counters live in the shared cache and
    are keyed per tenant + email; successful login clears them.
    """
    serializer = LoginSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    import time

    from django.core.cache import cache

    email = serializer.validated_data["email"].strip().lower()
    tenant_key = getattr(getattr(request, "tenant", None), "schema_name", "public")
    fail_key = f"login-fail:{tenant_key}:{email}"
    LOCKOUT_THRESHOLD = 5
    LOCKOUT_WINDOW = 15 * 60
    LOCKOUT_DURATION = 15 * 60

    locked_until = cache.get(f"{fail_key}:locked")
    if locked_until:
        AuditLogger().log(
            actor=CustomUser(id=0, email=email, role="unknown"),
            action=AuditEventAction.LOGIN_LOCKED,
            target_type="user",
            target_id=email,
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={"retry_after": int(locked_until - time.time())},
        )
        return Response(
            {"detail": "Account temporarily locked after repeated failed sign-ins. Try again later."},
            status=status.HTTP_423_LOCKED,
            headers={"Retry-After": str(max(int(locked_until - time.time()), 1))},
        )

    user = authenticate(
        request,
        username=serializer.validated_data["email"],
        password=serializer.validated_data["password"],
    )
    if user is None:
        fails = cache.get(fail_key, 0) + 1
        if fails >= LOCKOUT_THRESHOLD:
            cache.set(f"{fail_key}:locked", time.time() + LOCKOUT_DURATION, LOCKOUT_DURATION)
            cache.delete(fail_key)
            AuditLogger().log(
                actor=CustomUser(id=0, email=email, role="unknown"),
                action=AuditEventAction.LOGIN_LOCKED,
                target_type="user",
                target_id=email,
                severity=AuditEventSeverity.ERROR,
                request=request,
                metadata={"failed_attempts": fails, "locked_seconds": LOCKOUT_DURATION},
            )
            return Response(
                {"detail": "Account temporarily locked after repeated failed sign-ins. Try again later."},
                status=status.HTTP_423_LOCKED,
                headers={"Retry-After": str(LOCKOUT_DURATION)},
            )
        cache.set(fail_key, fails, LOCKOUT_WINDOW)
        AuditLogger().log(
            actor=CustomUser(id=0, email=email, role="unknown"),
            action=AuditEventAction.LOGIN_FAILURE,
            target_type="user",
            target_id=email,
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={"failed_attempts": fails},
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

    # Successful authentication clears the failure counter (recovery path).
    cache.delete(fail_key)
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
    """GET /api/auth/me/ — the current user's identity + editable profile."""
    data = UserSerializer(request.user).data
    profile, _ = Profile.objects.get_or_create(user=request.user)
    data["profile"] = ProfileSerializer(profile).data
    data["profile"]["avatar_url"] = avatar_url_for_profile(profile)
    impersonation = request.session.get("login_as")
    if impersonation:
        # The SPA renders a banner so support staff never forget they are
        # inside someone else's account (Sprint 2 task 2).
        data["impersonation"] = {
            "original_email": impersonation.get("original_email"),
            "reason": impersonation.get("reason"),
        }
    return Response(data)


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def me_update_view(request):
    """PATCH /api/auth/me/ — update identity fields and/or the profile.

    Accepts multipart (avatar upload) or JSON. Body keys:
      - first_name / last_name / middle_name / phone_number  (CustomUser)
      - profile: { bio, job_title, pronouns, timezone, website_url,
                   linkedin_url, office_location, phone_number_secondary }
      - avatar: file upload; send avatar=null (JSON 'null') to remove.
    """
    user_serializer = UserUpdateSerializer(
        request.user, data=request.data, partial=True
    )
    user_serializer.is_valid(raise_exception=True)
    user_serializer.save()

    profile, _ = Profile.objects.get_or_create(user=request.user)
    profile_data = request.data.get("profile")
    if profile_data is not None:
        import json as _json
        if isinstance(profile_data, str):
            try:
                profile_data = _json.loads(profile_data)
            except Exception:
                return Response(
                    {"profile": ["Invalid JSON."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
    else:
        # Multipart without an explicit profile block: accept flat keys.
        profile_fields = {
            "bio", "job_title", "pronouns", "phone_number_secondary",
            "timezone", "website_url", "linkedin_url", "office_location",
        }
        flat = {k: v for k, v in request.data.items() if k in profile_fields}
        profile_data = flat or None

    if (
        profile_data is not None
        or "avatar" in request.FILES
        or request.data.get("avatar") == "null"
    ):
        payload = dict(profile_data or {})
        if "avatar" in request.FILES:
            payload["avatar"] = request.FILES["avatar"]
        elif request.data.get("avatar") == "null":
            # Explicit removal: avatar=null must reach the serializer as None
            # (multipart cannot carry a JSON null, so the SPA sends the string).
            payload["avatar"] = None
        profile_serializer = ProfileSerializer(profile, data=payload, partial=True)
        profile_serializer.is_valid(raise_exception=True)
        try:
            profile_serializer.save()
        except (OSError, ValueError) as exc:
            # Storage-level failure (disk/quota/permission): the DB pointer is
            # untouched, so the user keeps their existing photo. Surface a
            # friendly, localized message instead of a raw 500.
            from django.utils.translation import gettext as _
            return Response(
                {"avatar": [_("Upload failed. Your existing photo was kept — please try a smaller image.")]},
                status=status.HTTP_400_BAD_REQUEST,
            )

    data = UserSerializer(request.user).data
    data["profile"] = ProfileSerializer(profile).data
    # Use the just-saved profile instance (not the user's cached relation)
    # so the response always reflects the new avatar state.
    data["profile"]["avatar_url"] = avatar_url_for_profile(profile)
    return Response(data)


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
         "last_name": u.last_name, "role": u.role, "staff_id": u.staff_id,
         "avatar_url": avatar_url_for(u)}
        for u in qs
    ])


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def login_as_exit_view(request):
    """POST /api/auth/login-as/exit/ — end an impersonation session and
    restore the original staff account. Audited (Sprint 2 task 2)."""
    info = request.session.get("login_as")
    if not info:
        return Response({"detail": "No active Login As session."},
                        status=status.HTTP_400_BAD_REQUEST)

    target_id = info.get("target_id")
    original = CustomUser.objects.filter(id=info.get("original_user_id")).first()
    request.session.pop("login_as", None)
    if original and original.is_active:
        login(request, original)  # rotates the session key
        who = original.email
    else:
        logout(request)  # original account gone/deactivated: fail safe
        who = info.get("original_email") or "unknown"

    AuditLogger().log(
        actor=original if (original and original.is_active) else CustomUser(id=0, email=who, role="unknown"),
        action=AuditEventAction.LOGIN_AS_EXIT,
        target_type="user",
        target_id=target_id,
        request=request,
        metadata={
            "restored": who,
            "whose_account_id": target_id,
            "why": info.get("reason"),
        },
    )
    return Response({"detail": f"Restored session for {who}."})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def mcp_user_discovery_view(request):
    """GET /api/mcp/users/?q=&role=&limit= — MCP tool-facing user directory
    (Sprint 2 task 3: read-only, scoped).

    Scope guarantees:
    - Permission-gated (TENANT_VIEW_USERS) — never public.
    - Tenant-scoped by construction (schema isolation); only active users.
    - Field allowlist: no phone numbers, MFA state, permissions, or profile.
    - Hard result cap (max 50).
    - Every call is audit-logged (FERPA directory access).
    """
    from core_platform.rbac import has_permission, Permission as Perm

    if not has_permission(request.user, Perm.TENANT_VIEW_USERS):
        return Response({"detail": "You do not have permission to browse the user directory."},
                        status=status.HTTP_403_FORBIDDEN)

    query = request.query_params.get("q", "").strip()
    role = request.query_params.get("role", "").strip()
    try:
        limit = min(max(int(request.query_params.get("limit", "25")), 1), 50)
    except ValueError:
        limit = 25

    from django.db.models import Q
    qs = CustomUser.objects.filter(is_active=True)
    if query:
        qs = qs.filter(
            Q(email__icontains=query) | Q(first_name__icontains=query) |
            Q(last_name__icontains=query) | Q(staff_id__icontains=query)
        )
    if role:
        qs = qs.filter(role=role)
    results = [
        {
            "id": u.id,
            "display_name": u.get_full_name(),
            "email": u.email,
            "role": u.role,
            "is_active": u.is_active,
        }
        for u in qs[:limit]
    ]
    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.DIRECTORY_ACCESSED,
        target_type="user_directory",
        target_id="mcp",
        request=request,
        metadata={"q": query[:100], "role": role, "returned": len(results)},
    )
    return Response({"results": results, "count": len(results), "limit": limit})
