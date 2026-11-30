"""
SAML 2.0 Web SSO views — per-tenant SP binding (§5.3.8 Enterprise Integrations).

Mirrors accounts/api/sso_views.py: the tenant's SsoConfig row (saml_enabled
gated) is the identity-provider configuration; provisioning, session
establishment (MFA-aware) and audit are reused from there.

Flow (SP-initiated):
1. GET  /api/auth/sso/saml/begin/     → 200 {redirect_url} (HTTP-Redirect
   binding; optional SigAlg signature). State + AuthnRequest ID land in the
   Django session with the same TTL/schema binding as OIDC.
2. The browser POSTs the IdP's form to the SPA route /sso/saml/acs, which
   relays SAMLResponse + RelayState to:
   POST /api/auth/sso/saml/acs/       → user + mfa_required (same shape as
   /api/auth/login/).
3. GET  /api/auth/sso/saml/metadata/  → SP metadata (entityID, ACS, NameID
   format) for hand-off to the IdP administrator.

The SP private key is write-only via the config API (never echoed back);
the IdP certificate is public material and is returned so admins can
double-check what they pasted.
"""
import secrets
import time
import uuid

from django.conf import settings
from django.http import HttpResponse
from django.urls import reverse
from lxml import etree
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core_platform.api import rate_limit
from core_platform.audit import AuditLogger, AuditEventAction, AuditEventSeverity

from accounts.models.sso_config import SsoConfig
from accounts import saml_binding
from .sso_views import (
    SSO_STATE_KEY, SSO_STATE_TTL,
    _establish_session, _frontend_origin, _pop_state, _provision_user,
    _sso_failure, ROLE_VALUES,
)
from .views import UserSerializer

logger = __import__("logging").getLogger(__name__)

SAML_STATE_KEY = "saml_state"   # session key: {token: {request_id, schema, next, created_at}}

# Process-local assertion-ID replay cache. Cross-worker replay is bounded by
# the NotOnOrAfter window + single-use state; a shared store can replace this.
_seen_assertion_ids: dict = {}


def _saml_config() -> SsoConfig:
    """The tenant's SAML config row (schema-local singleton)."""
    return SsoConfig.objects.filter(saml_enabled=True).first()


def _sp_entity_id(config: SsoConfig, request) -> str:
    return config.saml_sp_entity_id or _acs_url(request).split("/saml/")[0] + "/"


def _acs_url(request) -> str:
    """Absolute ACS URL on the request's own origin (tenant subdomain aware)."""
    scheme = "https" if request.is_secure() else "http"
    return f"{scheme}://{request.get_host()}{reverse('api-saml-acs')}"


@api_view(["GET"])
@permission_classes([AllowAny])
@rate_limit("login")
def saml_begin_view(request):
    """GET /api/auth/sso/saml/begin/?next=/dashboard — start the SAML round trip.

    Returns the IdP redirect URL (HTTP-Redirect binding). 409 when SAML is
    not enabled for the tenant; 400 when required IdP fields are missing.
    """
    config = _saml_config()
    if not config:
        return Response({"detail": "SAML SSO is not configured for this institution."},
                        status=status.HTTP_409_CONFLICT)
    if not (config.saml_idp_entity_id and config.saml_sso_url and config.saml_idp_certificate):
        return Response({"detail": "The SAML identity provider configuration is incomplete."},
                        status=status.HTTP_400_BAD_REQUEST)

    state_token = secrets.token_urlsafe(32)
    request_id = "_" + uuid.uuid4().hex
    now = time.time()
    states = request.session.get(SAML_STATE_KEY) or {}
    states = {t: e for t, e in states.items() if now - e.get("created_at", 0) < SSO_STATE_TTL}
    next_url = request.query_params.get("next", "/")
    if not next_url.startswith("/"):
        next_url = "/"  # no open redirects
    states[state_token] = {
        "request_id": request_id,
        "next": next_url,
        "created_at": now,
    }
    request.session[SAML_STATE_KEY] = states
    request.session.cycle_key()

    sp_entity_id = config.saml_sp_entity_id or _acs_url(request)
    try:
        redirect_url = saml_binding.build_redirect_url(
            sso_url=config.saml_sso_url,
            sp_entity_id=sp_entity_id,
            acs_url=_acs_url(request),
            request_id=request_id,
            issue_instant=saml_binding._now_iso(),
            private_key_pem=config.saml_sp_private_key or None,
            relay_state=state_token,
        )
    except saml_binding.SamlError as exc:
        return _sso_failure(request, exc.code, exc.detail)

    return Response({"redirect_url": redirect_url, "next": next_url})


@api_view(["POST"])
@permission_classes([AllowAny])
@rate_limit("login")
def saml_acs_view(request):
    """POST /api/auth/sso/saml/acs/ {SAMLResponse, RelayState, next?} — finish SSO.

    The SPA relays the IdP's auto-POSTed form here (same pattern as the OIDC
    callback). On success returns the same shape as /api/auth/login/.
    """
    payload = request.data or {}
    saml_response_b64 = str(payload.get("SAMLResponse") or "")
    relay_state = str(payload.get("RelayState") or "")
    if not saml_response_b64:
        return _sso_failure(request, "no_response",
                            "The identity provider did not return a sign-in response.")

    # RelayState IS the state token minted at begin().
    request.GET = request.GET.copy()
    request.GET["state"] = relay_state
    states_key = SAML_STATE_KEY
    states = request.session.get(states_key) or {}
    entry = states.pop(relay_state, None)
    if entry is not None:
        if states:
            request.session[states_key] = states
        else:
            request.session.pop(states_key, None)
    request.session.cycle_key()

    if not entry:
        return _sso_failure(request, "invalid_state",
                            "Sign-in session expired or invalid. Please try again.")
    if time.time() - entry.get("created_at", 0) > SSO_STATE_TTL:
        return _sso_failure(request, "expired_state",
                            "Sign-in session expired. Please try again.")

    config = _saml_config()
    if not config:
        return _sso_failure(request, "disabled",
                            "SAML SSO is no longer enabled for this institution.")

    try:
        doc = saml_binding.decode_response(saml_response_b64)
        result = saml_binding.validate_response(
            doc,
            idp_entity_id=config.saml_idp_entity_id,
            idp_certificate_pem=config.saml_idp_certificate,
            sp_entity_id=config.saml_sp_entity_id or _acs_url(request),
            acs_url=_acs_url(request),
            in_response_to=entry.get("request_id"),
            seen_ids=_seen_assertion_ids,
        )
    except saml_binding.SamlError as exc:
        return _sso_failure(request, exc.code, exc.detail)
    except Exception as exc:
        logger.warning("SAML response processing failed: %s", exc)
        return _sso_failure(request, "malformed",
                            "Sign-in response validation failed. Please try again.")

    claims = saml_binding.claims_from_response(result)
    try:
        user, created = _provision_user(config, claims, {})
    except RuntimeError as exc:
        return _sso_failure(request, "provisioning", str(exc), http_status=403)

    auth_result = _establish_session(request, user, method="saml",
                                     idp=result["issuer"], created=created)
    if created:
        AuditLogger().log(
            actor=user, action=AuditEventAction.USER_CREATED,
            target_type="user", target_id=user.id,
            severity=AuditEventSeverity.INFO, request=request,
            metadata={"flow": "sso-saml-jit", "idp": result["issuer"]},
        )

    next_url = entry.get("next") or "/"
    return Response({**UserSerializer(user).data, **auth_result, "next": next_url})


@api_view(["GET"])
@permission_classes([AllowAny])
@rate_limit("default")
def saml_metadata_view(request):
    """GET /api/auth/sso/saml/metadata/ — SP metadata for IdP administrators."""
    config = _saml_config()
    if not config:
        return Response({"detail": "SAML SSO is not configured for this institution."},
                        status=status.HTTP_409_CONFLICT)
    acs = _acs_url(request)
    entity_id = config.saml_sp_entity_id or acs
    md = saml_binding.NS["md"]
    nsmap = {"md": md}
    root = etree.Element("{%s}EntityDescriptor" % md, nsmap=nsmap)
    root.set("entityID", entity_id)

    sp_sso = etree.SubElement(root, "{%s}SPSSODescriptor" % md)
    sp_sso.set("AuthnRequestsSigned", "true" if config.saml_sp_private_key else "false")
    sp_sso.set("WantAssertionsSigned", "true")
    sp_sso.set("protocolSupportEnumeration", md)
    for name_format in (
        "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified",
        "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
    ):
        nidf = etree.SubElement(sp_sso, "{%s}NameIDFormat" % md)
        nidf.text = name_format
    acs_el = etree.SubElement(sp_sso, "{%s}AssertionConsumerService" % md)
    acs_el.set("Binding", "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST")
    acs_el.set("Location", acs)
    acs_el.set("index", "0")
    acs_el.set("isDefault", "true")

    return HttpResponse(
        etree.tostring(root, xml_declaration=True, encoding="UTF-8"),
        content_type="application/samlmetadata+xml",
    )
