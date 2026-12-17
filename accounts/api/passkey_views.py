"""
Passkey (WebAuthn/FIDO2) endpoints — complements TOTP MFA.

Endpoints:
1. POST /api/auth/passkey/register/begin/   → PublicKeyCredentialCreationOptions
2. POST /api/auth/passkey/register/finish/  → verify attestation, store credential
3. POST /api/auth/passkey/auth/begin/       → PublicKeyCredentialRequestOptions
4. POST /api/auth/passkey/auth/finish/      → verify assertion; upgrades an
                                              mfa_pending session (second
                                              factor alongside TOTP) or
                                              records a trusted-session use.
5. GET  /api/auth/passkey/credentials/               → list
6. POST /api/auth/passkey/credentials/<id>/rename/   → rename
7. POST /api/auth/passkey/credentials/<id>/delete/   → password-gated removal

Login integration: login_view marks the session mfa_pending when the user
has a confirmed TOTP device OR a passkey; the middleware allows the
passkey auth begin/finish endpoints through (mirroring mfa/verify).
Challenges live in the session and are consumed on use (single-use,
5-minute TTL) — replaying an assertion gets a fresh challenge check plus
the sign-count guard.

RP ID / origin are derived from the request (rp_id = request host without
port, origin = scheme://host[:port]); WEBAUTHN_RP_ID / WEBAUTHN_ORIGIN
settings override for deployments behind proxies.
"""

import base64
import time

import webauthn
from django.conf import settings
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import PublicKeyCredentialDescriptor

from core_platform.api import rate_limit
from core_platform.audit import AuditEventAction, AuditEventSeverity

from ..models import PasskeyCredential
from .mfa_views import MFA_PENDING_KEY, _log, _mark_verified

CHALLENGE_SESSION_KEY = "passkey_challenge"
CHALLENGE_TTL_SECONDS = 300  # 5 minutes, mirrors typical browser timeout


def _b64u_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64u_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def _rp_id(request) -> str:
    override = getattr(settings, "WEBAUTHN_RP_ID", "")
    if override:
        return override
    return request.get_host().split(":")[0]


def _origin(request) -> str:
    override = getattr(settings, "WEBAUTHN_ORIGIN", "")
    if override:
        return override.rstrip("/")
    return f"{request.scheme}://{request.get_host()}"


def _store_challenge(request, purpose: str, challenge: bytes) -> None:
    request.session[CHALLENGE_SESSION_KEY] = {
        "purpose": purpose,
        "challenge": _b64u_encode(challenge),
        "issued_at": int(time.time()),
    }


def _consume_challenge(request, purpose: str) -> bytes:
    """Pop the session challenge; raises ValueError when absent/expired/wrong kind."""
    stored = request.session.pop(CHALLENGE_SESSION_KEY, None)
    if not stored or stored.get("purpose") != purpose:
        raise ValueError("No pending passkey challenge.")
    if int(time.time()) - int(stored.get("issued_at", 0)) > CHALLENGE_TTL_SECONDS:
        raise ValueError("Passkey challenge expired — start again.")
    return _b64u_decode(stored["challenge"])


def _descriptor(cred: PasskeyCredential) -> PublicKeyCredentialDescriptor:
    transports = [t for t in cred.transports.split(",") if t] or None
    return PublicKeyCredentialDescriptor(
        id=_b64u_decode(cred.credential_id),
        transports=transports,
    )


def _passkey_error(request, detail: str, log_action: str | None = None):
    if log_action:
        _log(request, log_action, method="passkey", severity=AuditEventSeverity.WARNING)
    return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)


# ── Registration (enrollment) ────────────────────────────────────────────────


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def passkey_register_begin_view(request):
    """POST /api/auth/passkey/register/begin/ — creation options for the browser."""
    existing = PasskeyCredential.objects.filter(user=request.user)
    options = webauthn.generate_registration_options(
        rp_id=_rp_id(request),
        rp_name=getattr(settings, "WEBAUTHN_RP_NAME", "AviatoLMS"),
        user_name=request.user.email,
        user_id=str(request.user.id).encode(),
        user_display_name=request.user.email,
        exclude_credentials=[_descriptor(c) for c in existing],
    )
    _store_challenge(request, "registration", options.challenge)
    return Response({"options": webauthn.options_to_json(options)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("login")
def passkey_register_finish_view(request):
    """POST /api/auth/passkey/register/finish/ — verify attestation, store credential."""
    body = request.data.get("credential") or {}
    name = (request.data.get("name") or "").strip()[:100] or "Passkey"
    try:
        challenge = _consume_challenge(request, "registration")
    except ValueError as exc:
        return _passkey_error(request, str(exc))

    try:
        verified = webauthn.verify_registration_response(
            credential=body,
            expected_challenge=challenge,
            expected_rp_id=_rp_id(request),
            expected_origin=_origin(request),
        )
    except InvalidRegistrationResponse:
        return _passkey_error(request, "Passkey registration failed — invalid credential.")

    credential_id = _b64u_encode(verified.credential_id)
    credential, created = PasskeyCredential.objects.update_or_create(
        credential_id=credential_id,
        defaults={
            "user": request.user,
            "name": name,
            "public_key": verified.credential_public_key,
            "sign_count": verified.sign_count,
            "transports": ",".join(body.get("transports") or []),
        },
    )
    _log(request, AuditEventAction.MFA_ENROLLED, method="passkey", credential_id=credential_id)
    return Response(
        {
            "detail": "Passkey registered.",
            "credential": {
                "id": credential.pk,
                "credential_id": credential_id,
                "name": credential.name,
                "backed_up": credential.backed_up,
            },
            "created": created,
        }
    )


# ── Authentication (second factor / session upgrade) ────────────────────────


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def passkey_auth_begin_view(request):
    """POST /api/auth/passkey/auth/begin/ — request options for the browser."""
    creds = PasskeyCredential.objects.filter(user=request.user)
    if not creds.exists():
        return _passkey_error(request, "No passkeys registered.")
    options = webauthn.generate_authentication_options(
        rp_id=_rp_id(request),
        allow_credentials=[_descriptor(c) for c in creds],
    )
    _store_challenge(request, "authentication", options.challenge)
    return Response({"options": webauthn.options_to_json(options)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("login")
def passkey_auth_finish_view(request):
    """POST /api/auth/passkey/auth/finish/ — verify assertion.

    Upgrades an mfa_pending session (passkey as second factor, same trust
    level as a TOTP verify); on an already-verified session it only
    refreshes the credential's last-used state.
    """
    body = request.data.get("credential") or {}
    pending = bool(request.session.get(MFA_PENDING_KEY))
    try:
        challenge = _consume_challenge(request, "authentication")
    except ValueError as exc:
        return _passkey_error(request, str(exc))

    credential_id = body.get("rawId") or body.get("id") or ""
    credential = PasskeyCredential.objects.filter(
        user=request.user,
        credential_id=credential_id,
    ).first()
    if not credential:
        return _passkey_error(
            request,
            "Unknown passkey.",
            AuditEventAction.MFA_VERIFIED if pending else None,
        )

    try:
        verified = webauthn.verify_authentication_response(
            credential=body,
            expected_challenge=challenge,
            expected_rp_id=_rp_id(request),
            expected_origin=_origin(request),
            credential_public_key=bytes(credential.public_key),
            credential_current_sign_count=credential.sign_count,
        )
    except InvalidAuthenticationResponse:
        return _passkey_error(
            request,
            "Passkey verification failed — invalid assertion.",
            AuditEventAction.MFA_VERIFIED if pending else None,
        )

    credential.sign_count = verified.new_sign_count
    credential.last_used_at = timezone.now()
    # v3 reports sync state only during assertions — refresh it opportunistically
    credential.backed_up = verified.credential_backed_up
    credential.device_type = str(verified.credential_device_type)
    credential.save(update_fields=["sign_count", "last_used_at", "backed_up", "device_type"])

    if pending:
        _log(
            request,
            AuditEventAction.MFA_VERIFIED,
            method="passkey",
            credential_id=credential.credential_id,
        )
        _mark_verified(request)
    return Response({"detail": "Passkey verified.", "verified": True})


# ── Credential management ────────────────────────────────────────────────────


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def passkey_credentials_view(request):
    """GET /api/auth/passkey/credentials/ — list the user's passkeys."""
    return Response(
        {
            "credentials": [
                {
                    "id": c.pk,
                    "credential_id": c.credential_id,
                    "name": c.name,
                    "transports": c.transports,
                    "backed_up": c.backed_up,
                    "created_at": c.created_at,
                    "last_used_at": c.last_used_at,
                }
                for c in PasskeyCredential.objects.filter(user=request.user)
            ]
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def passkey_rename_view(request, credential_id: int):
    """POST /api/auth/passkey/credentials/<id>/rename/ {name}."""
    credential = PasskeyCredential.objects.filter(
        user=request.user,
        pk=credential_id,
    ).first()
    if not credential:
        return Response({"detail": "Passkey not found."}, status=status.HTTP_404_NOT_FOUND)
    name = (request.data.get("name") or "").strip()[:100]
    if not name:
        return _passkey_error(request, "Name is required.")
    credential.name = name
    credential.save(update_fields=["name"])
    return Response({"detail": "Passkey renamed.", "name": name})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def passkey_delete_view(request, credential_id: int):
    """POST /api/auth/passkey/credentials/<id>/delete/ {password} — removal is password-gated."""
    password = request.data.get("password") or ""
    if not request.user.check_password(password):
        return _passkey_error(request, "Password is incorrect.")
    credential = PasskeyCredential.objects.filter(
        user=request.user,
        pk=credential_id,
    ).first()
    if not credential:
        return Response({"detail": "Passkey not found."}, status=status.HTTP_404_NOT_FOUND)
    credential.delete()
    _log(request, "mfa.passkey_removed", name=credential.name)
    return Response({"detail": "Passkey removed."})
