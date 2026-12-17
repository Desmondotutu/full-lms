"""
LTI 1.3 platform services: JWT signing, JWKS document, and claim mapping.

Signing keys belong to LtiPlatformConfig (per tenant). Tool keys are
validated from the tool's JWKS URL or registered PEM.
"""

import json
import logging
import time
import uuid

import jwt
import requests
from django.conf import settings

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 10


# ── Platform signing ─────────────────────────────────────────────────────────


def platform_jwks() -> dict:
    """JWKS document exposing this tenant's platform public key(s)."""
    import base64

    from cryptography.hazmat.primitives import serialization

    from .models import LtiPlatformConfig

    config = LtiPlatformConfig.get_solo()
    public_key = serialization.load_pem_public_key(config.public_key.encode())
    numbers = public_key.public_numbers()

    def _b64uint(value: int) -> str:
        raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return {
        "keys": [
            {
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": config.key_id,
                "n": _b64uint(numbers.n),
                "e": _b64uint(numbers.e),
            }
        ]
    }


def sign_platform_id_token(claims: dict) -> tuple[str, str]:
    """Sign an LTI message as the platform. Returns (jwt, kid)."""
    from cryptography.hazmat.primitives import serialization

    from .models import LtiPlatformConfig

    config = LtiPlatformConfig.get_solo()
    private_key = serialization.load_pem_private_key(config.private_key.encode(), password=None)
    token = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": config.key_id})
    return token, config.key_id


def platform_issuer(request) -> str:
    from .models import LtiPlatformConfig

    config = LtiPlatformConfig.get_solo()
    if not config.issuer:
        config.issuer = request.build_absolute_uri("/").rstrip("/")
        config.save(update_fields=["issuer"])
    return config.issuer


def platform_client_id(request) -> str:
    """The platform's client_id, auto-seeded from the deployment name when
    blank so instances configured before seeding still work."""
    from .models import LtiPlatformConfig

    config = LtiPlatformConfig.get_solo()
    if not config.client_id:
        from django.conf import settings

        config.client_id = (
            getattr(settings, "LTI_CLIENT_ID", "")
            or getattr(settings, "PLATFORM_NAME", "").strip().lower().replace(" ", "-")
            or "platform"
        )
        config.save(update_fields=["client_id"])
    return config.client_id


# ── Tool key resolution & validation ─────────────────────────────────────────


def get_tool_public_key(tool) -> str:
    """PEM for the tool's public key: fetch JWKS or use registered PEM."""
    if tool.public_key:
        return tool.public_key
    if tool.jwks_url:
        resp = requests.get(tool.jwks_url, timeout=HTTP_TIMEOUT)
        resp.raise_for_status()
        jwks = resp.json()
        keys = jwks.get("keys", [])
        if not keys:
            raise ValueError("Tool JWKS contains no keys.")
        key_data = keys[0]
        from jwt.algorithms import RSAAlgorithm

        return RSAAlgorithm.from_jwk(json.dumps(key_data))
    raise ValueError("Tool has neither jwks_url nor a registered public key.")


def validate_tool_message(tool, id_token: str) -> dict:
    """Validate a Deep Linking return message signed by the tool.

    Checks signature (tool key), iss == tool client_id, aud == platform
    client_id, exp, and nonce presence. Returns the claim set.
    """
    from .models import LtiPlatformConfig

    key = get_tool_public_key(tool)
    # Auto-seed the platform client_id if blank (see platform_client_id);
    # here without a request, fall back to the deployment name.
    config = LtiPlatformConfig.get_solo()
    if not config.client_id:
        from django.conf import settings as django_settings

        config.client_id = (
            getattr(django_settings, "LTI_CLIENT_ID", "")
            or getattr(django_settings, "PLATFORM_NAME", "").strip().lower().replace(" ", "-")
            or "platform"
        )
        config.save(update_fields=["client_id"])
    platform_audiences = [config.client_id]

    claims = jwt.decode(
        id_token,
        key,
        algorithms=["RS256", "RS384", "RS512"],
        audience=platform_audiences,
        options={"require": ["exp", "iat", "iss", "aud", "nonce"]},
        leeway=30,
    )
    if claims.get("iss") != tool.client_id:
        raise jwt.InvalidTokenError("Message issuer is not the expected tool.")
    return claims


# ── Claim mapping ────────────────────────────────────────────────────────────


def lti_role_for(user) -> list[str]:
    """Map an AviatoLMS role onto LTI LIS context roles (simple system + context roles)."""
    from core_platform.rbac import resolve_role_slug

    mapping = {
        "instructor": [
            "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Instructor",
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
        ],
        "chief_flight_instructor": [
            "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Instructor",
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
        ],
        "institution_admin": [
            "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Administrator",
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
        ],
        "platform_admin": [
            "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Administrator",
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
        ],
        # `registrar` was retired into `transcript_officer`; LIS has no
        # transcript role, so it stays #Staff.
        "transcript_officer": ["http://purl.imsglobal.org/vocab/lis/v2/institution/person#Staff"],
        "course_admin": ["http://purl.imsglobal.org/vocab/lis/v2/institution/person#Administrator"],
        "user_admin": ["http://purl.imsglobal.org/vocab/lis/v2/institution/person#Administrator"],
        "training_coordinator": [
            "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Instructor",
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
        ],
        "compliance_officer": [
            "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Observer"
        ],
        "examiner": ["http://purl.imsglobal.org/vocab/lis/v2/institution/person#Evaluator"],
        "student": ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"],
        # `observer` was retired into `guest`; both are non-participating.
        "guest": ["http://purl.imsglobal.org/vocab/lis/v2/membership#Member"],
    }
    return mapping.get(
        resolve_role_slug(user.role),
        ["http://purl.imsglobal.org/vocab/lis/v2/membership#Member"],
    )


def build_launch_claims(
    request, *, user, deployment, nonce: str, resource_link_id: str, deep_linking: bool = False
) -> dict:
    """Assemble the LTI 1.3 core + DL claim set for a launch."""
    offering = deployment.course_offering
    course = offering.course
    now = int(time.time())
    iss = platform_issuer(request)
    aud = platform_client_id(request)

    claims = {
        # Standard JWT
        "iss": iss,
        "sub": str(user.id),
        "aud": aud,
        "exp": now + 300,
        "iat": now,
        "nonce": nonce,
        # LTI core
        "https://purl.imsglobal.org/spec/lti/claim/deployment_id": deployment.deployment_id,
        "https://purl.imsglobal.org/spec/lti/claim/message_type": "LtiDeepLinkingRequest"
        if deep_linking
        else "LtiResourceLinkRequest",
        "https://purl.imsglobal.org/spec/lti/claim/version": "1.3.0",
        "https://purl.imsglobal.org/spec/lti/claim/target_link_uri": _target_link_uri(
            request, deployment
        ),
        "https://purl.imsglobal.org/spec/lti/claim/resource_link": {
            "id": resource_link_id,
            "title": course.title,
        },
        "https://purl.imsglobal.org/spec/lti/claim/roles": lti_role_for(user),
        "https://purl.imsglobal.org/spec/lti/claim/context": {
            "id": str(offering.id),
            "label": f"{course.code} — {offering.section}",
            "title": f"{course.title} ({offering.section})",
        },
        # Tool consumer / platform info
        "https://purl.imsglobal.org/spec/lti/claim/tool_platform": {
            "guid": "platform",
            "name": settings.PLATFORM_NAME,
            "product_family_code": "aviatolms",
            "version": "1.0",
        },
        "https://purl.imsglobal.org/spec/lti/claim/launch_presentation": {
            "document_target": "iframe",
            "locale": getattr(user, "preferred_language", "") or "en",
        },
    }

    if user.email:
        claims["https://purl.imsglobal.org/spec/lti/claim/for_user"] = {
            "user_id": str(user.id),
            "email": user.email,
        }

    if deep_linking:
        claims["https://purl.imsglobal.org/spec/lti-dl/claim/deep_linking_settings"] = {
            "accept_types": ["ltiResourceLink", "link", "html", "file"],
            "accept_presentation_document_targets": ["iframe", "window"],
            "accept_multiple": True,
            "auto_create": True,
            "deep_link_return_url": request.build_absolute_uri(
                f"/api/lti/deep-linking/return/{deployment.deployment_id}/"
            ),
            "title": f"Add content to {course.code}",
            "data": {"deployment_id": deployment.deployment_id},
        }

    if deployment.tool.allow_ags:
        claims["https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"] = {
            "lineitems": request.build_absolute_uri(
                f"/api/lti/ags/lineitems/{deployment.deployment_id}/"
            ),
            # lineitem URLs include the id; tools create via POST lineitems
            "scope": [
                "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem",
                "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem.readonly",
                "https://purl.imsglobal.org/spec/lti-ags/scope/score",
            ],
        }

    if deployment.tool.allow_nrps:
        claims["https://purl.imsglobal.org/spec/lti-nrps/claim/namesroles"] = {
            "context_memberships_url": request.build_absolute_uri(
                f"/api/lti/nrps/membership/{deployment.deployment_id}/"
            ),
            "service_versions": ["2.0"],
        }

    return claims


def _target_link_uri(request, deployment) -> str:
    """Target for a plain resource launch: the tool's launch URL with the
    deployment encoded in query params (tools distinguish deployments there)."""
    from urllib.parse import urlencode

    sep = "&" if "?" in deployment.tool.launch_url else "?"
    return (
        f"{deployment.tool.launch_url}{sep}{urlencode({'deployment_id': deployment.deployment_id})}"
    )


# ── Service tokens (OAuth2 client_credentials, private_key_jwt) ─────────────

SERVICE_SCOPES = {
    "ags": [
        "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem",
        "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem.readonly",
        "https://purl.imsglobal.org/spec/lti-ags/scope/score",
        "https://purl.imsglobal.org/spec/lti-ags/scope/result.readonly",
    ],
    "nrps": ["https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly"],
}


def grant_service_token(tool, requested_scopes: list[str]) -> str:
    """Issue a short-lived platform access token for an LTI tool.

    Caller must have authenticated the tool via private_key_jwt. Scopes are
    intersected with what the tool is allowed to use.
    """
    allowed = []
    if tool.allow_ags:
        allowed += SERVICE_SCOPES["ags"]
    if tool.allow_nrps:
        allowed += SERVICE_SCOPES["nrps"]
    granted = [s for s in requested_scopes if s in allowed]
    if not granted:
        raise ValueError("No valid scopes requested.")

    now = int(time.time())
    claims = {
        "iss": tool.client_id,
        "sub": tool.client_id,
        "aud": "token",  # filled by caller if needed
        "exp": now + 3600,
        "iat": now,
        "jti": uuid.uuid4().hex,
        "scopes": granted,
        "tool_id": tool.id,
    }
    # Service tokens are signed with the PLATFORM key but identify the TOOL;
    # aud is intentionally the token endpoint's own URI-space.
    token, _ = sign_platform_id_token({**claims, "aud": "aviatolms-lti-services"})
    return token


def service_token_scopes(token: str) -> list[str] | None:
    """Validate a service access token and return its granted scopes.

    Returns None when invalid/expired.
    """
    from cryptography.hazmat.primitives import serialization

    from .models import LtiPlatformConfig

    try:
        config = LtiPlatformConfig.get_solo()
        public_key = serialization.load_pem_public_key(config.public_key.encode())
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            audience="aviatolms-lti-services",
            options={"require": ["exp", "iat", "scopes", "tool_id"]},
        )
        return claims.get("scopes") or None
    except jwt.PyJWTError as exc:
        logger.info("LTI service token rejected: %s", exc)
        return None


def service_token_tool_id(token: str) -> int | None:
    """Extract the tool id from a validated service token (no re-validation
    beyond signature/exp — call after service_token_scopes)."""
    from cryptography.hazmat.primitives import serialization

    from .models import LtiPlatformConfig

    try:
        config = LtiPlatformConfig.get_solo()
        public_key = serialization.load_pem_public_key(config.public_key.encode())
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            audience="aviatolms-lti-services",
            options={"require": ["exp", "tool_id"]},
        )
        return int(claims.get("tool_id"))
    except (jwt.PyJWTError, TypeError, ValueError):
        return None
