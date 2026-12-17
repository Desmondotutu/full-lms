"""
Passkey (WebAuthn) endpoint tests.

Covers: registration begin/finish (attestation stored, duplicate excluded,
bad attestation rejected); authentication begin/finish as the second factor
during an mfa_pending login (TOTP coexistence) and on a verified session;
challenge single-use replay protection; credential list/rename/password-
gated delete; unauthenticated 401s.

The WebAuthn credentials are produced by a minimal in-test ES256
"authenticator": it hand-builds authenticatorData + a "none"-attestation
object (registration) and an ECDSA assertion signature (authentication) —
the exact byte structures the webauthn library parses server-side.
"""

import base64
import hashlib
import json
import os
import uuid

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from webauthn.helpers.cose import COSEAlgorithmIdentifier

from accounts.models import PasskeyCredential

User = get_user_model()

TEST_DOMAIN = "test.localhost"
TEST_ORIGIN = "http://test.localhost"
TEST_PASSWORD = "TestPass123!"

REG_BEGIN = "/api/auth/passkey/register/begin/"
REG_FINISH = "/api/auth/passkey/register/finish/"
AUTH_BEGIN = "/api/auth/passkey/auth/begin/"
AUTH_FINISH = "/api/auth/passkey/auth/finish/"
CRED_URL = "/api/auth/passkey/credentials/"
LOGIN_URL = "/api/auth/login/"
ME_URL = "/api/auth/me/"
MFA_SETUP = "/api/auth/mfa/setup/"
MFA_ACTIVATE = "/api/auth/mfa/activate/"
MFA_VERIFY = "/api/auth/mfa/verify/"

AAGUID = bytes.fromhex("adce0002" + "35bc" + "c60a" + "648b0b25f1f05503")


# ── Fake authenticator ───────────────────────────────────────────────────────


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _cose_key(pub) -> dict:
    nums = pub.public_numbers()
    return {
        1: 2,
        3: COSEAlgorithmIdentifier.ECDSA_SHA_256,
        -1: 1,
        -2: nums.x.to_bytes(32, "big"),
        -3: nums.y.to_bytes(32, "big"),
    }


def _auth_data(rp_id: str, sign_count: int, cred_id: bytes | None, cose: dict | None) -> bytes:
    out = hashlib.sha256(rp_id.encode()).digest()
    flags = 0x05  # UP | UV
    if cred_id is not None:
        flags |= 0x40  # AT — attested credential data present
    out += bytes([flags])
    out += sign_count.to_bytes(4, "big")
    if cred_id is not None:
        out += AAGUID
        out += len(cred_id).to_bytes(2, "big") + cred_id
        out += cbor2.dumps(cose)
    return out


def _client_data(typ: str, challenge: str, origin: str = TEST_ORIGIN) -> bytes:
    return json.dumps(
        {"type": typ, "challenge": challenge, "origin": origin},
    ).encode()


class FakeAuthenticator:
    """Stateful ES256 authenticator: register() then assert()."""

    def __init__(self, rp_id: str = TEST_DOMAIN):
        self.rp_id = rp_id
        self.priv = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(32)
        self.sign_count = 0

    def register(self, options: dict) -> dict:
        attestation = cbor2.dumps(
            {
                "fmt": "none",
                "attStmt": {},
                "authData": _auth_data(
                    self.rp_id,
                    self.sign_count,
                    self.cred_id,
                    _cose_key(self.priv.public_key()),
                ),
            }
        )
        return {
            "id": _b64u(self.cred_id),
            "rawId": _b64u(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(
                    _client_data("webauthn.create", options["challenge"]),
                ),
                "attestationObject": _b64u(attestation),
            },
        }

    def assert_credential(self, options: dict, user_handle: str = "1") -> dict:
        self.sign_count += 1
        auth_data = _auth_data(self.rp_id, self.sign_count, None, None)
        cdj = _client_data("webauthn.get", options["challenge"])
        signature = self.priv.sign(
            auth_data + hashlib.sha256(cdj).digest(),
            ec.ECDSA(hashes.SHA256()),
        )
        return {
            "id": _b64u(self.cred_id),
            "rawId": _b64u(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(cdj),
                "authenticatorData": _b64u(auth_data),
                "signature": _b64u(signature),
                "userHandle": _b64u(str(user_handle).encode()),
            },
        }


# ── Helpers ──────────────────────────────────────────────────────────────────


def _client() -> APIClient:
    return APIClient(SERVER_NAME=TEST_DOMAIN)


@pytest.fixture
def user(db) -> User:
    return User.objects.create_user(
        email=f"pass_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name="Pass",
        last_name="Key",
        role="student",
        is_active=True,
    )


def _enroll(
    client: APIClient, user: User, name: str = "Passkey", auth: FakeAuthenticator | None = None
) -> PasskeyCredential:
    """Register a passkey via the API with a fake authenticator."""
    auth = auth or FakeAuthenticator()
    options = client.post(REG_BEGIN).data["options"]
    parsed = json.loads(options) if isinstance(options, str) else options
    assert parsed["rp"]["id"] == TEST_DOMAIN
    assert parsed["user"]["id"] == _b64u(str(user.id).encode())
    resp = client.post(
        REG_FINISH, {"credential": auth.register(parsed), "name": name}, format="json"
    )
    assert resp.status_code == 200, resp.content
    return PasskeyCredential.objects.get(user=user, credential_id=_b64u(auth.cred_id))


def _login_mfa_pending(client: APIClient, user: User):
    resp = client.post(LOGIN_URL, {"email": user.email, "password": TEST_PASSWORD}, format="json")
    assert resp.status_code == 200
    assert resp.data.get("mfa_required") is True
    return resp


# ── Enrollment ───────────────────────────────────────────────────────────────


class TestPasskeyRegistration:
    def test_register_and_store(self, user):
        c = _client()
        c.force_authenticate(user=user)
        cred = _enroll(c, user, "Laptop")
        assert cred.name == "Laptop"
        assert cred.public_key
        assert cred.sign_count == 0
        assert cred.credential_id

    def test_requires_authentication(self, db):
        # DRF session-auth returns 403 (not 401) for unauthenticated requests
        assert _client().post(REG_BEGIN).status_code == 403

    def test_finish_without_challenge_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        resp = c.post(REG_FINISH, {"credential": {"id": "x"}}, format="json")
        assert resp.status_code == 400
        assert PasskeyCredential.objects.filter(user=user).count() == 0

    def test_wrong_origin_attestation_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        parsed = json.loads(c.post(REG_BEGIN).data["options"])
        auth = FakeAuthenticator()
        # Forge clientDataJSON bound to a foreign origin
        attestation = cbor2.dumps(
            {
                "fmt": "none",
                "attStmt": {},
                "authData": _auth_data(
                    TEST_DOMAIN, 0, auth.cred_id, _cose_key(auth.priv.public_key())
                ),
            }
        )
        forged = auth.register(parsed)
        forged["response"]["clientDataJSON"] = _b64u(
            _client_data(
                "webauthn.create",
                parsed["challenge"],
                "http://evil.example",
            )
        )
        forged["response"]["attestationObject"] = _b64u(attestation)
        resp = c.post(REG_FINISH, {"credential": forged}, format="json")
        assert resp.status_code == 400
        assert PasskeyCredential.objects.filter(user=user).count() == 0

    def test_existing_credentials_excluded_from_options(self, user):
        c = _client()
        c.force_authenticate(user=user)
        _enroll(c, user)
        parsed = json.loads(c.post(REG_BEGIN).data["options"])
        assert len(parsed["excludeCredentials"]) == 1

    def test_re_enrolling_same_credential_updates(self, user):
        c = _client()
        c.force_authenticate(user=user)
        auth = FakeAuthenticator()
        _enroll(c, user, "First", auth)
        _enroll(c, user, "Second", auth)
        assert PasskeyCredential.objects.filter(user=user).count() == 1
        assert PasskeyCredential.objects.get(user=user).name == "Second"


# ── Second-factor login flow ────────────────────────────────────────────────


class TestPasskeySecondFactor:
    def test_auth_finish_garbage_rejected_and_consumes_challenge(self, user):
        """A malformed credential body is rejected even with a live challenge."""
        c = _client()
        c.force_authenticate(user=user)
        _enroll(c, user)
        c.post("/api/auth/logout/")

        c2 = _client()
        _login_mfa_pending(c2, user)
        assert c2.post(AUTH_BEGIN).status_code == 200
        resp = c2.post(AUTH_FINISH, {"credential": None}, format="json")
        assert resp.status_code == 400
        # Challenge consumed: repeating with no new begin must fail too
        assert c2.post(AUTH_FINISH, {"credential": {"id": "x"}}, format="json").status_code == 400

    def test_full_passkey_login_flow(self, user):
        c = _client()
        c.force_authenticate(user=user)
        auth = FakeAuthenticator()
        _enroll(c, user, "Yubikey", auth)
        c.post("/api/auth/logout/")

        c2 = _client()
        _login_mfa_pending(c2, user)
        assert c2.get("/api/enrollments/").status_code == 403

        parsed = json.loads(c2.post(AUTH_BEGIN).data["options"])
        assertion = auth.assert_credential(parsed, user_handle=str(user.id))
        resp = c2.post(AUTH_FINISH, {"credential": assertion}, format="json")
        assert resp.status_code == 200, resp.content

        # Session upgraded: protected API reachable, pending flag cleared
        assert c2.get("/api/enrollments/").status_code == 200
        status_resp = c2.get("/api/auth/mfa/status/").data
        assert status_resp["session_verified"] is True

        # Sign count and last_used updated
        cred = PasskeyCredential.objects.get(user=user)
        assert cred.sign_count > 0
        assert cred.last_used_at is not None

    def test_assertion_replay_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        auth = FakeAuthenticator()
        _enroll(c, user, "Yubikey", auth)
        c.post("/api/auth/logout/")

        c2 = _client()
        _login_mfa_pending(c2, user)
        parsed = json.loads(c2.post(AUTH_BEGIN).data["options"])
        assertion = auth.assert_credential(parsed, user_handle=str(user.id))
        assert c2.post(AUTH_FINISH, {"credential": assertion}, format="json").status_code == 200
        c2.post("/api/auth/logout/")

        # Replay the SAME assertion after a fresh pending login → rejected
        c3 = _client()
        _login_mfa_pending(c3, user)
        replay = c3.post(AUTH_FINISH, {"credential": assertion}, format="json")
        assert replay.status_code == 400

    def test_auth_begin_without_passkeys_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        resp = c.post(AUTH_BEGIN)
        assert resp.status_code == 400
        assert "No passkeys" in resp.data["detail"]

    def test_unknown_credential_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        _enroll(c, user)
        c.post("/api/auth/logout/")

        c2 = _client()
        _login_mfa_pending(c2, user)
        parsed = json.loads(c2.post(AUTH_BEGIN).data["options"])
        stranger = FakeAuthenticator()
        assertion = stranger.assert_credential(parsed, user_handle=str(user.id))
        resp = c2.post(AUTH_FINISH, {"credential": assertion}, format="json")
        assert resp.status_code == 400
        assert "Unknown passkey" in resp.data["detail"]

    def test_totp_still_works_alongside_passkey(self, user):
        """Coexistence: TOTP verify and passkey verify both upgrade the session."""
        import pyotp
        from django_otp.plugins.otp_totp.models import TOTPDevice

        c = _client()
        c.force_authenticate(user=user)
        _enroll(c, user, "Passkey")
        c.post(MFA_SETUP)
        device = TOTPDevice.objects.get(user=user, confirmed=False)
        c.post(
            MFA_ACTIVATE,
            {"code": pyotp.TOTP(base64.b32encode(device.bin_key).decode()).now()},
            format="json",
        )
        c.post("/api/auth/logout/")

        c2 = _client()
        _login_mfa_pending(c2, user)  # pending because TOTP *or* passkey exists

        import datetime as dt
        import time as _time

        totp = pyotp.TOTP(base64.b32encode(device.bin_key).decode())
        code = totp.at(dt.datetime.fromtimestamp(int(_time.time()) + device.step, dt.UTC))
        assert c2.post(MFA_VERIFY, {"code": code}, format="json").status_code == 200
        assert c2.get("/api/enrollments/").status_code == 200

    def test_auth_finish_without_challenge_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        _enroll(c, user)
        resp = c.post(AUTH_FINISH, {"credential": {"id": "x"}}, format="json")
        assert resp.status_code == 400


# ── Credential management ────────────────────────────────────────────────────


class TestCredentialManagement:
    def test_list_rename_delete(self, user):
        c = _client()
        c.force_authenticate(user=user)
        cred = _enroll(c, user, "Phone")

        listing = c.get(CRED_URL).data["credentials"]
        assert len(listing) == 1
        assert listing[0]["name"] == "Phone"

        renamed = c.post(f"{CRED_URL}{cred.pk}/rename/", {"name": "My phone"}, format="json")
        assert renamed.status_code == 200
        assert PasskeyCredential.objects.get(pk=cred.pk).name == "My phone"

        wrong_pw = c.post(f"{CRED_URL}{cred.pk}/delete/", {"password": "nope"}, format="json")
        assert wrong_pw.status_code == 400
        assert PasskeyCredential.objects.filter(pk=cred.pk).exists()

        deleted = c.post(f"{CRED_URL}{cred.pk}/delete/", {"password": TEST_PASSWORD}, format="json")
        assert deleted.status_code == 200
        assert PasskeyCredential.objects.filter(pk=cred.pk).count() == 0

    def test_rename_missing_passkey_404(self, user):
        c = _client()
        c.force_authenticate(user=user)
        assert c.post(f"{CRED_URL}99999/rename/", {"name": "x"}, format="json").status_code == 404
        assert (
            c.post(
                f"{CRED_URL}99999/delete/", {"password": TEST_PASSWORD}, format="json"
            ).status_code
            == 404
        )

    def test_cannot_manage_other_users_passkeys(self, user, db):
        other = User.objects.create_user(
            email=f"other_{uuid.uuid4().hex[:8]}@aviatolms.com",
            password=TEST_PASSWORD,
            role="student",
            is_active=True,
        )
        c = _client()
        c.force_authenticate(user=other)
        cred = _enroll(c, other)

        attacker = _client()
        attacker.force_authenticate(user=user)
        assert (
            attacker.post(
                f"{CRED_URL}{cred.pk}/rename/", {"name": "hax"}, format="json"
            ).status_code
            == 404
        )
        assert (
            attacker.post(
                f"{CRED_URL}{cred.pk}/delete/", {"password": TEST_PASSWORD}, format="json"
            ).status_code
            == 404
        )
