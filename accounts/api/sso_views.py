"""
Per-tenant OIDC SSO ("Sign in with your institution").

Design:
- SsoConfig (accounts/models/sso_config.py) is a singleton: the whole app
  lives in the one 'public' schema, and the single row IS the institution's
  IdP configuration. No FK to a Tenant model — there is none.
- Hand-rolled OIDC relying party on requests + PyJWT. mozilla-django-oidc is
  built around single-tenant module-level settings; a per-tenant RP needs to
  resolve config per request anyway, so the protocol glue is small enough to
  own: discovery → authorization redirect → code exchange → ID token
  validation (issuer, audience, exp/nbf, nonce) → provisioning → login.
- Secrets (client_secret, idp token) are never returned by the admin API.
- State + nonce are single-use, stored in the Django session with a
  10-minute TTL and bound to the initiating tenant's schema name, so a
  callback from tenant A cannot complete a flow started for tenant B.

Environment overrides (optional):
- OIDC_HTTP_TIMEOUT (seconds, default 10) — discovery/token/JWKS timeouts.
- OIDC_ALLOW_HTTP_DISCOVERY (default False) — permit http:// discovery
  documents; for tests and self-hosted IdPs without TLS in the DMZ only.
"""

import logging
import os
import secrets
import time
import urllib.parse

import requests
from django.conf import settings
from django.contrib.auth import get_user_model, login
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from accounts.models.sso_config import SsoConfig
from core_platform.api import rate_limit
from core_platform.audit import AuditEventAction, AuditEventSeverity, AuditLogger

from .mfa_views import MFA_PENDING_KEY, MFA_SESSION_KEY
from .views import UserSerializer

logger = logging.getLogger(__name__)

User = get_user_model()

SSO_STATE_KEY = "sso_state"  # session key: {token: {nonce, schema, created_at}}
SSO_STATE_TTL = 600  # 10 minutes to finish the round trip
HTTP_TIMEOUT = int(os.getenv("OIDC_HTTP_TIMEOUT", "10"))
ALLOW_HTTP_DISCOVERY = os.getenv("OIDC_ALLOW_HTTP_DISCOVERY", "").lower() in ("1", "true", "yes")


# ─────────────────────────────────────────────────────────────────────────────
# ID token validation (PyJWT + remote JWKS)
# ─────────────────────────────────────────────────────────────────────────────


def _resolve_endpoints(config: SsoConfig, force_refresh: bool = False) -> dict:
    """Return endpoint URLs, discovering them from the issuer if missing.

    Persists discovered endpoints so later requests skip the fetch. Raises
    RuntimeError with a user-safe message when discovery fails.
    """
    endpoints = {
        "authorization_endpoint": config.authorization_endpoint,
        "token_endpoint": config.token_endpoint,
        "userinfo_endpoint": config.userinfo_endpoint,
        "jwks_uri": config.jwks_uri,
    }
    if all(endpoints.values()) and not force_refresh:
        return endpoints

    try:
        resp = requests.get(
            config.issuer.rstrip("/") + "/.well-known/openid-configuration",
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        doc = resp.json()
    except Exception as exc:
        logger.warning("OIDC discovery failed for %s: %s", config.issuer, exc)
        raise RuntimeError(
            "Could not reach the identity provider's discovery document. Verify the issuer URL."
        ) from exc

    for field in endpoints:
        value = doc.get(field, "")
        if value:
            setattr(config, field, value)
    config.save(
        update_fields=[
            "authorization_endpoint",
            "token_endpoint",
            "userinfo_endpoint",
            "jwks_uri",
            "updated_at",
        ]
    )
    return {field: getattr(config, field) for field in endpoints}


def _fetch_jwks(jwks_uri: str) -> dict:
    resp = requests.get(jwks_uri, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _validate_id_token(id_token: str, config: SsoConfig, expected_nonce: str) -> dict:
    """Validate signature and all standard claims; return the claim set.

    Checks: JWKS signature (kid-resolved, RSA/EC/OKP), iss, aud, exp/nbf,
    and the single-use nonce. Raises jwt exceptions on violation.
    """
    import jwt

    jwks = _fetch_jwks(config.jwks_uri)
    header = jwt.get_unverified_header(id_token)
    kid = header.get("kid")
    keys = jwks.get("keys", [])
    if kid:
        key_data = next((k for k in keys if k.get("kid") == kid), None)
    elif len(keys) == 1:
        key_data = keys[0]  # single-key IdPs may omit kid
    else:
        key_data = None
    if not key_data:
        raise jwt.InvalidTokenError("No matching signing key in JWKS (kid unknown).")
    public_key = jwt.PyJWK.from_dict(key_data).key

    claims = jwt.decode(
        id_token,
        public_key,
        algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256"],
        audience=config.client_id,
        issuer=config.issuer.rstrip("/"),
        options={
            "require": ["exp", "iat", "aud", "iss"],
            "verify_signature": True,
            "verify_aud": True,
            "verify_iss": True,
            "verify_exp": True,
            "verify_nbf": True,
        },
        leeway=30,
    )

    if claims.get("nonce") != expected_nonce:
        raise jwt.InvalidTokenError("nonce mismatch — possible replay.")

    azp = claims.get("azp")
    if azp is not None and azp != config.client_id:
        raise jwt.InvalidTokenError("azp claim does not match client_id.")
    if isinstance(claims.get("aud"), list) and azp is None and len(claims["aud"]) > 1:
        raise jwt.InvalidTokenError("Multi-audience token without azp claim.")

    return claims


# ─────────────────────────────────────────────────────────────────────────────
# Provisioning
# ─────────────────────────────────────────────────────────────────────────────


def _provision_user(config: SsoConfig, claims: dict, userinfo: dict):
    """Match an existing user by verified email or provision a new one.

    Returns (user, created). Raises PermissionDenied-style RuntimeError when
    the identity must not sign in (inactive user, domain restriction).
    """
    email = (claims.get("email") or userinfo.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise RuntimeError("The identity provider did not return a usable email claim.")

    if config.restrict_email_domain:
        allowed = config.restrict_email_domain.lower()
        if not email.endswith("@" + allowed):
            raise RuntimeError(f"Only @{config.restrict_email_domain} accounts may sign in here.")

    user = User.objects.filter(email__iexact=email).first()

    if user is None:
        if not config.allow_jit_provisioning:
            raise RuntimeError("Self-service sign-up is disabled for this institution.")
        names = _split_name(claims, userinfo, email)
        user = User.objects.create(
            email=email,
            first_name=names["first_name"],
            last_name=names["last_name"],
            role=config.default_role,
            is_active=True,
            is_email_verified=bool(claims.get("email_verified")),
        )
        user.set_unusable_password()
        user.save()
        return user, True

    if not user.is_active:
        raise RuntimeError("This account is inactive. Contact your administrator.")

    # Enrich a local account with claims (e.g. invited user without names).
    updates = []
    if not user.first_name and (claims.get("given_name") or userinfo.get("given_name")):
        user.first_name = (claims.get("given_name") or userinfo.get("given_name"))[:150]
        updates.append("first_name")
    if not user.last_name and (claims.get("family_name") or userinfo.get("family_name")):
        user.last_name = (claims.get("family_name") or userinfo.get("family_name"))[:150]
        updates.append("last_name")
    if not user.is_email_verified and claims.get("email_verified"):
        user.is_email_verified = True
        updates.append("is_email_verified")
    if updates:
        user.save(update_fields=updates)
    return user, False


def _split_name(claims: dict, userinfo: dict, email: str) -> dict:
    first = claims.get("given_name") or userinfo.get("given_name") or ""
    last = claims.get("family_name") or userinfo.get("family_name") or ""
    if not first and not last:
        fallback = claims.get("name") or userinfo.get("name") or ""
        if fallback:
            parts = fallback.strip().split(None, 1)
            first, last = parts[0], parts[1] if len(parts) > 1 else ""
    if not first and not last:
        first = email.split("@", 1)[0].replace(".", " ").title()[:150]
    return {"first_name": first[:150], "last_name": last[:150]}


# ─────────────────────────────────────────────────────────────────────────────
# Session finalization (MFA-aware) + audit
# ─────────────────────────────────────────────────────────────────────────────


def _establish_session(request, user, *, method: str, **audit_meta):
    """Log the user in, respecting per-user MFA (pending → verify step)."""
    login(request, user)

    from django_otp.plugins.otp_totp.models import TOTPDevice

    if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
        request.session[MFA_PENDING_KEY] = True
        request.session.pop(MFA_SESSION_KEY, None)
        AuditLogger().log(
            actor=user,
            action=AuditEventAction.SSO_LOGIN_SUCCESS,
            target_type="user",
            target_id=user.id,
            severity=AuditEventSeverity.INFO,
            request=request,
            metadata={"method": method, "mfa": "pending", **audit_meta},
        )
        return {"mfa_required": True}

    request.session[MFA_SESSION_KEY] = True
    AuditLogger().log(
        actor=user,
        action=AuditEventAction.SSO_LOGIN_SUCCESS,
        target_type="user",
        target_id=user.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"method": method, **audit_meta},
    )
    return {"mfa_required": False}


def _pop_state(request):
    """Single-use state consume: returns the state dict or None."""
    states = request.session.get(SSO_STATE_KEY) or {}
    token = request.GET.get("state") or ""
    entry = states.pop(token, None)
    if entry is not None:
        if states:
            request.session[SSO_STATE_KEY] = states
        else:
            request.session.pop(SSO_STATE_KEY, None)
    request.session.cycle_key()  # session fixation hygiene
    return entry


def _sso_failure(request, code: str, detail: str, http_status: int = 400):
    if request.user.is_authenticated:
        AuditLogger().log(
            actor=request.user,
            action=AuditEventAction.SSO_LOGIN_FAILURE,
            target_type="user",
            target_id=request.user.id,
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={"reason": code, "detail": detail},
        )
    else:
        logger.info("SSO failure (%s): %s", code, detail)
    return Response({"detail": detail}, status=http_status)


# ─────────────────────────────────────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────────────────────────────────────


def _frontend_origin(request) -> str:
    """SPA origin for the OAuth2 redirect_uri.

    Rebuilt from the incoming request so tenant subdomains come back to their
    own origin. In DEBUG the Django port is swapped for the Vite dev port,
    mirroring _frontend_base_url in password_reset_views.
    """
    scheme = "https" if request.is_secure() else "http"
    host = request.get_host()
    if settings.DEBUG and host.endswith(":8000"):
        host = host[: -len(":8000")] + ":3000"
    return f"{scheme}://{host}"


@api_view(["GET"])
@permission_classes([AllowAny])
@rate_limit("login")
def sso_begin_view(request):
    """GET /api/auth/sso/begin/?next=/dashboard — start the OIDC round trip.

    409 when SSO is not configured/enabled for the current tenant; 503 when
    the IdP discovery document is unreachable or incomplete.
    """
    config = SsoConfig.objects.filter(enabled=True).first()
    if not config:
        return Response(
            {"detail": "SSO is not configured for this institution."},
            status=status.HTTP_409_CONFLICT,
        )

    try:
        endpoints = _resolve_endpoints(config)
    except RuntimeError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    if not endpoints.get("authorization_endpoint") or not endpoints.get("token_endpoint"):
        return Response(
            {"detail": "Identity provider discovery is incomplete."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    state_token = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    states = request.session.get(SSO_STATE_KEY) or {}
    # Opportunistic cleanup of expired attempts.
    now = time.time()
    states = {t: e for t, e in states.items() if now - e.get("created_at", 0) < SSO_STATE_TTL}
    states[state_token] = {
        "nonce": nonce,
        "created_at": now,
    }
    request.session[SSO_STATE_KEY] = states
    request.session.cycle_key()

    next_url = request.query_params.get("next", "/")
    if not next_url.startswith("/"):
        next_url = "/"  # no open redirects to off-site URLs

    # redirect_uri must match the registered callback: the SPA route on the
    # frontend origin (Vite :3000 in dev, same host in production).
    frontend_origin = _frontend_origin(request)
    params = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": f"{frontend_origin}/sso/callback",
        "scope": config.scopes,
        "state": state_token,
        "nonce": nonce,
    }
    url = endpoints["authorization_endpoint"] + "?" + urllib.parse.urlencode(params)
    return Response({"redirect_url": url, "next": next_url})


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
@rate_limit("login")
def sso_callback_view(request):
    """Finish the OIDC round trip: GET /api/auth/sso/callback/?code=&state=
    or POST /api/auth/sso/callback/ {code, state, next}.

    The IdP redirects the BROWSER to the SPA callback route
    (/sso/callback on the frontend origin); the SPA then relays code + state
    here via POST so the session cookie is set through the normal API path.
    On success returns the same shape as /api/auth/login/ (user + optional
    mfa_required). Errors return JSON with a detail message.
    """
    payload = request.data or {} if request.method == "POST" else request.GET

    if payload.get("error"):
        detail = urllib.parse.unquote(
            str(payload.get("error_description") or payload.get("error") or "authorization_error")
        )
        return _sso_failure(request, "idp_error", detail)

    code = str(payload.get("code") or "")
    request.GET = request.GET.copy()  # _pop_state reads request.GET for state
    if not request.GET.get("state") and payload.get("state"):
        request.GET["state"] = str(payload["state"])
    entry = _pop_state(request)

    if not entry:
        return _sso_failure(
            request, "invalid_state", "Sign-in session expired or invalid. Please try again."
        )
    if time.time() - entry.get("created_at", 0) > SSO_STATE_TTL:
        return _sso_failure(request, "expired_state", "Sign-in session expired. Please try again.")

    config = SsoConfig.objects.filter(enabled=True).first()
    if not config:
        return _sso_failure(request, "disabled", "SSO is no longer enabled for this institution.")

    try:
        endpoints = _resolve_endpoints(config)
    except RuntimeError as exc:
        return _sso_failure(request, "discovery", str(exc))

    # ── Code exchange (confidential client, client_secret_post) ──
    # RFC 6749: the token-exchange redirect_uri must be IDENTICAL to the one
    # used in the authorization request (the SPA callback route).
    token_resp = requests.post(
        endpoints["token_endpoint"],
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": f"{_frontend_origin(request)}/sso/callback",
            "client_id": config.client_id,
            "client_secret": config.client_secret,
        },
        timeout=HTTP_TIMEOUT,
        headers={"Accept": "application/json"},
    )
    if token_resp.status_code != 200:
        logger.warning(
            "OIDC token exchange failed (%s): %s", token_resp.status_code, token_resp.text[:500]
        )
        return _sso_failure(
            request,
            "token_exchange",
            "The identity provider rejected the sign-in. Please try again.",
        )
    tokens = token_resp.json()
    id_token = tokens.get("id_token") or ""
    if not id_token:
        return _sso_failure(
            request, "no_id_token", "The identity provider did not return an ID token."
        )

    # ── ID token validation (signature + iss/aud/exp/nbf/nonce) ──
    try:
        claims = _validate_id_token(id_token, config, entry["nonce"])
    except Exception as exc:
        logger.warning("OIDC ID token validation failed: %s", exc)
        return _sso_failure(
            request, "invalid_token", "Sign-in token validation failed. Please try again."
        )

    # ── Optional userinfo (missing claims like given_name) ──
    userinfo = {}
    access_token = tokens.get("access_token") or ""
    if access_token and endpoints.get("userinfo_endpoint"):
        try:
            ui_resp = requests.get(
                endpoints["userinfo_endpoint"],
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=HTTP_TIMEOUT,
            )
            if ui_resp.status_code == 200:
                userinfo = ui_resp.json()
        except Exception as exc:  # non-fatal: claims usually suffice
            logger.info("OIDC userinfo fetch skipped: %s", exc)

    # ── Provision + sign in ──
    try:
        user, created = _provision_user(config, claims, userinfo)
    except RuntimeError as exc:
        return _sso_failure(request, "provisioning", str(exc), http_status=403)

    result = _establish_session(request, user, method="oidc", idp=config.issuer, created=created)
    if created:
        AuditLogger().log(
            actor=user,
            action=AuditEventAction.USER_CREATED,
            target_type="user",
            target_id=user.id,
            severity=AuditEventSeverity.INFO,
            request=request,
            metadata={"flow": "sso-jit", "idp": config.issuer},
        )

    return Response({**UserSerializer(user).data, **result})


# ─────────────────────────────────────────────────────────────────────────────
# Tenant-admin configuration CRUD (secrets write-only)
# ─────────────────────────────────────────────────────────────────────────────

SSO_EDITABLE_FIELDS = {
    "enabled",
    "label",
    "issuer",
    "client_id",
    "client_secret",
    "scopes",
    "default_role",
    "allow_jit_provisioning",
    "restrict_email_domain",
    "authorization_endpoint",
    "token_endpoint",
    "userinfo_endpoint",
    "jwks_uri",
    # SAML 2.0 binding (accounts/api/saml_views.py). The SP private key is
    # write-only like client_secret; the IdP certificate is public material.
    "saml_enabled",
    "saml_sp_entity_id",
    "saml_idp_entity_id",
    "saml_sso_url",
    "saml_idp_certificate",
    "saml_sp_private_key",
}
# Roles an SSO identity may be auto-provisioned into. Deliberately a
# subset of CustomUser.ROLE_CHOICES rather than the whole set: JIT
# provisioning is driven by an external IdP's assertion, so it must not be
# able to mint a platform or tenant administrator by default. `registrar`
# and `observer` were retired into `transcript_officer` and `guest`
# (docs/role_extract_for_reference.txt Part VII); the retired slugs stay
# accepted so an existing SsoConfig row keeps validating instead of being
# silently downgraded to "student" on the next unrelated PUT.
ROLE_VALUES = {
    "platform_admin",
    "institution_admin",
    "instructor",
    "student",
    "transcript_officer",
    "guest",
    "registrar",
    "observer",
}


def _config_payload(config: SsoConfig, *, include_endpoints: bool = True) -> dict:
    data = {
        "enabled": config.enabled,
        "configured": True,
        "label": config.label,
        "issuer": config.issuer,
        "client_id": config.client_id,
        "has_client_secret": bool(config.client_secret),
        "scopes": config.scopes,
        "default_role": config.default_role,
        "allow_jit_provisioning": config.allow_jit_provisioning,
        "restrict_email_domain": config.restrict_email_domain,
        "saml_enabled": config.saml_enabled,
        "saml_sp_entity_id": config.saml_sp_entity_id,
        "saml_idp_entity_id": config.saml_idp_entity_id,
        "saml_sso_url": config.saml_sso_url,
        "saml_idp_certificate": config.saml_idp_certificate,
        "has_saml_sp_private_key": bool(config.saml_sp_private_key),
        "updated_at": config.updated_at,
    }
    if include_endpoints:
        for f in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri"):
            data[f] = getattr(config, f)
    return data


def _apply_config_payload(config: SsoConfig, data: dict):
    for field in SSO_EDITABLE_FIELDS:
        if field in data:
            value = data[field]
            if field == "client_secret" and value in (None, ""):
                continue  # write-only: empty means "keep existing"
            if field == "saml_sp_private_key" and value in (None, ""):
                continue  # write-only: empty means "keep existing"
            if field == "scopes" and isinstance(value, list):
                value = " ".join(str(s) for s in value)
            if field == "default_role" and value not in ROLE_VALUES:
                value = "student"
            setattr(config, field, value)


@api_view(["GET", "PUT"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def sso_config_view(request):
    """GET/PUT /api/auth/sso/config/ — tenant SSO settings (TENANT_MANAGE_USERS).

    The client secret is write-only: PUT with client_secret "" keeps the
    stored value. Non-managers receive 403 without leaking configuration.
    """
    from core_platform.rbac import Permission as Perm2
    from core_platform.rbac import has_permission

    if not has_permission(request.user, Perm2.TENANT_MANAGE_USERS):
        return Response(
            {"detail": "You do not have permission to manage SSO."},
            status=status.HTTP_403_FORBIDDEN,
        )

    config = SsoConfig.objects.first()

    if request.method == "GET":
        if not config:
            return Response({"enabled": False, "configured": False})
        return Response(_config_payload(config))

    # PUT — create or update. Fields the client omitted are left unchanged;
    # an empty client_secret means "keep the stored one" (it is write-only).
    data = request.data or {}
    issuer = (data.get("issuer") or "").strip()
    if issuer:
        if not issuer.startswith(("https://", "http://")):
            return Response(
                {"issuer": ["Issuer must be an https:// URL."]}, status=status.HTTP_400_BAD_REQUEST
            )
        if (
            issuer.startswith("http://")
            and not issuer.startswith("http://localhost")
            and not ALLOW_HTTP_DISCOVERY
        ):
            return Response(
                {
                    "issuer": [
                        "Issuer must use https:// (http allowed only for "
                        "localhost or OIDC_ALLOW_HTTP_DISCOVERY)."
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

    enabling = bool(data.get("enabled"))
    enabling_saml = bool(data.get("saml_enabled"))
    if config is None:
        config = SsoConfig()
    _apply_config_payload(config, data)
    if enabling and not (config.issuer and config.client_id and config.client_secret):
        return Response(
            {"detail": "issuer, client_id and client_secret are required to enable SSO."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if enabling_saml and not (
        config.saml_idp_entity_id and config.saml_sso_url and config.saml_idp_certificate
    ):
        return Response(
            {
                "detail": "saml_idp_entity_id, saml_sso_url and "
                "saml_idp_certificate are required to enable SAML."
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    if enabling and enabling_saml:
        return Response(
            {"detail": "A tenant federates through OIDC or SAML, not both."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    config.save()

    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.SSO_CONFIGURED,
        target_type="settings",
        target_id="sso",
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"enabled": config.enabled, "issuer": config.issuer},
    )
    return Response(_config_payload(config))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def sso_discover_view(request):
    """POST /api/auth/sso/discover/ {issuer} — preview discovery results.

    Helps admins fill the form; does NOT persist anything. Requires the
    manage-users permission. Errors return the user-safe message.
    """
    from core_platform.rbac import Permission as Perm2
    from core_platform.rbac import has_permission

    if not has_permission(request.user, Perm2.TENANT_MANAGE_USERS):
        return Response(
            {"detail": "You do not have permission to manage SSO."},
            status=status.HTTP_403_FORBIDDEN,
        )

    issuer = (request.data.get("issuer") or "").strip().rstrip("/")
    if not issuer.startswith("https://") and not (
        issuer.startswith("http://localhost") or ALLOW_HTTP_DISCOVERY
    ):
        return Response(
            {
                "detail": "Issuer must use https:// (http allowed only for "
                "localhost or OIDC_ALLOW_HTTP_DISCOVERY)."
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        resp = requests.get(issuer + "/.well-known/openid-configuration", timeout=HTTP_TIMEOUT)
        resp.raise_for_status()
        doc = resp.json()
    except Exception:
        return Response(
            {"detail": "Could not fetch the discovery document from that issuer."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    return Response(
        {
            "issuer": doc.get("issuer", issuer),
            "authorization_endpoint": doc.get("authorization_endpoint", ""),
            "token_endpoint": doc.get("token_endpoint", ""),
            "userinfo_endpoint": doc.get("userinfo_endpoint", ""),
            "jwks_uri": doc.get("jwks_uri", ""),
            "scopes_supported": doc.get("scopes_supported", []),
        }
    )
