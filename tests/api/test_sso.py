"""
OIDC SSO endpoint tests.

Uses a fake identity provider: an in-test RSA keypair signs REAL RS256 ID
tokens, and the discovery/JWKS/token/userinfo HTTP calls are served from
in-memory documents — so tokens go through PyJWT's remote-JWKS validation
path exactly as they would against a live IdP. No network access.

Covers: begin (state/nonce, 409/503), callback (full happy path, JIT
provisioning, existing-user linking, domain restriction, JIT off, single-use
state, tenant binding, nonce check, IdP errors), MFA interplay (pending
session after SSO login, middleware unblocking the callback), and the
tenant-admin config API (RBAC, write-only secret, enable validation).
"""
import time
import urllib.parse
import uuid
from unittest import mock

import jwt
import pytest
import pyotp
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django_otp.plugins.otp_totp.models import TOTPDevice
from jwt.algorithms import RSAAlgorithm
from rest_framework.test import APIClient

from accounts.models.sso_config import SsoConfig

User = get_user_model()

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

BEGIN_URL = "/api/auth/sso/begin/"
CALLBACK_URL = "/api/auth/sso/callback/"
CONFIG_URL = "/api/auth/sso/config/"
DISCOVER_URL = "/api/auth/sso/discover/"
ME_URL = "/api/auth/me/"
LOGIN_URL = "/api/auth/login/"
MFA_VERIFY_URL = "/api/auth/mfa/verify/"

ISSUER = "https://idp.university.test"
CLIENT_ID = "aviato-lms"
CLIENT_SECRET = "test-client-secret"
IDP_EMAIL_DOMAIN = "university.test"


# ── Fake IdP machinery ───────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def rsa_keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks_doc(private_key):
    jwk = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update({"use": "sig", "alg": "RS256", "kid": "test-key-1"})
    return {"keys": [jwk]}


def _discovery_doc():
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "userinfo_endpoint": f"{ISSUER}/userinfo",
        "jwks_uri": f"{ISSUER}/.well-known/jwks.json",
        "scopes_supported": ["openid", "profile", "email"],
    }


def _make_id_token(private_key, *, nonce, email, now=None, **extra):
    now = int(now or time.time())
    claims = {
        "iss": ISSUER,
        "sub": f"user-{uuid.uuid4().hex[:8]}",
        "aud": CLIENT_ID,
        "exp": now + 300,
        "iat": now,
        "nonce": nonce,
        "email": email,
        "email_verified": True,
        "given_name": "Ida",
        "family_name": "Provider",
    }
    claims.update(extra)
    return jwt.encode(claims, private_key, algorithm="RS256",
                      headers={"kid": "test-key-1"})


class FakeIdP:
    """Serves discovery, JWKS, token and userinfo endpoints from memory."""

    def __init__(self, private_key):
        self.key = private_key
        self.id_token = None
        self.token_status = 200
        self.userinfo = {}
        self.token_requests = []

    def install(self):
        get_patch = mock.patch("accounts.api.sso_views.requests.get",
                               side_effect=self._get)
        post_patch = mock.patch("accounts.api.sso_views.requests.post",
                                side_effect=self._post)
        get_patch.start()
        post_patch.start()
        self._patchers = (get_patch, post_patch)
        return self

    def stop(self):
        for patcher in self._patchers:
            patcher.stop()

    def _get(self, url, **kwargs):
        resp = mock.Mock(status_code=200)
        resp.raise_for_status = lambda: None
        if url.endswith("openid-configuration"):
            resp.json.return_value = _discovery_doc()
        elif url.endswith("jwks.json"):
            resp.json.return_value = _jwks_doc(self.key)
        elif url.endswith("/userinfo"):
            resp.json.return_value = dict(self.userinfo)
        else:
            raise AssertionError(f"FakeIdP got unexpected GET {url}")
        return resp

    def _post(self, url, **kwargs):
        assert url.endswith("/token"), f"FakeIdP got unexpected POST {url}"
        self.token_requests.append(kwargs)
        resp = mock.Mock(status_code=self.token_status)
        resp.text = "upstream error" if self.token_status != 200 else ""
        resp.json.return_value = {"access_token": "at-123",
                                  "id_token": self.id_token}
        return resp


@pytest.fixture
def idp(rsa_keypair):
    fake = FakeIdP(rsa_keypair).install()
    yield fake
    fake.stop()


@pytest.fixture
def sso_config(db):
    return SsoConfig.objects.create(
        enabled=True,
        label="Sign in with University SSO",
        issuer=ISSUER,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
    )


# ── Helpers ──────────────────────────────────────────────────────────────────

def _client() -> APIClient:
    return APIClient(SERVER_NAME=TEST_DOMAIN)


def _session_for(client: APIClient):
    from importlib import import_module
    from django.conf import settings
    engine = import_module(settings.SESSION_ENGINE)
    cookie = client.cookies[settings.SESSION_COOKIE_NAME]
    return engine.SessionStore(session_key=cookie.value)


def _begin(client: APIClient, next_url=None):
    """Drive /begin and return (redirect_url, state, nonce) from the session."""
    resp = client.get(BEGIN_URL + (f"?next={next_url}" if next_url else ""))
    assert resp.status_code == 200, resp.content
    states = _session_for(client).get("sso_state") or {}
    state, entry = next(iter(states.items()))
    return resp.data["redirect_url"], state, entry["nonce"]


def _make_user(email=None, **extra):
    email = email or f"sso_{uuid.uuid4().hex[:8]}@aviatolms.com"
    return User.objects.create_user(
        email=email, password=TEST_PASSWORD,
        first_name="Sam", last_name="Local", role="student", is_active=True,
    )


def _make_admin(**extra):
    return User.objects.create_user(
        email=f"admin_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name="Tena", last_name="Ntadmin",
        role="tenant_admin", is_staff=True, is_active=True,
    )


def _drive_callback(client, state, id_token):
    return client.post(CALLBACK_URL,
                       {"code": "authcode-1", "state": state},
                       format="json")


def _totp_code_next_window(device: TOTPDevice) -> str:
    # Aware-UTC datetime, not an int: see tests/api/test_mfa.py
    # `_totp_code_next_window` for why (pyotp's `.at(int)` round-trips the
    # epoch through naive-fromtimestamp + mktime, which disagree under
    # freezegun and shift the window an hour on non-UTC machines).
    import datetime as dt

    totp = pyotp.TOTP(__import__("base64").b32encode(device.bin_key).decode())
    return totp.at(
        dt.datetime.fromtimestamp(int(time.time()) + device.step, dt.timezone.utc)
    )


# ── begin ────────────────────────────────────────────────────────────────────

class TestSsoBegin:
    def test_begin_builds_authorize_url_with_state_and_nonce(self, sso_config, idp):
        c = _client()
        redirect_url, state, nonce = _begin(c)
        assert redirect_url.startswith(f"{ISSUER}/authorize?")
        params = urllib.parse.parse_qs(urllib.parse.urlparse(redirect_url).query)
        assert params["response_type"] == ["code"]
        assert params["client_id"] == [CLIENT_ID]
        assert params["scope"] == ["openid profile email"]
        assert params["state"] == [state]
        assert params["nonce"] == [nonce]
        assert params["redirect_uri"][0].endswith("/sso/callback")

    def test_begin_409_when_not_configured(self, db):
        resp = _client().get(BEGIN_URL)
        assert resp.status_code == 409

    def test_begin_503_when_idp_unreachable(self, sso_config):
        with mock.patch("accounts.api.sso_views.requests.get",
                        side_effect=__import__("requests").ConnectionError("boom")):
            resp = _client().get(BEGIN_URL)
        assert resp.status_code == 503
        assert "discovery" in resp.data["detail"].lower()

    def test_state_is_tenant_bound(self, sso_config, idp):
        c = _client()
        _, state, _ = _begin(c)
        entry = _session_for(c)["sso_state"][state]
        assert entry["schema"] == "test"
        assert entry["nonce"]


# ── callback ─────────────────────────────────────────────────────────────────

class TestSsoCallback:
    def test_full_flow_provisions_and_logs_in(self, sso_config, idp, rsa_keypair, db):
        c = _client()
        _, state, nonce = _begin(c, "/dashboard")
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce,
                                      email=f"fresh.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")
        resp = _drive_callback(c, state, idp.id_token)
        assert resp.status_code == 200, resp.content

        user = User.objects.get(email=idp.id_token and mock.ANY if False else
                                jwt.decode(idp.id_token, options={"verify_signature": False})["email"])
        assert user.role == "student"
        assert user.is_active is True
        assert user.is_email_verified is True
        assert user.first_name == "Ida"
        assert not user.has_usable_password()

        # Session is live
        me = c.get(ME_URL)
        assert me.status_code == 200
        assert me.data["email"] == user.email

        # Token exchange carried the right grant material
        body = idp.token_requests[-1]["data"]
        assert body["grant_type"] == "authorization_code"
        assert body["code"] == "authcode-1"
        assert body["client_id"] == CLIENT_ID
        assert body["client_secret"] == CLIENT_SECRET
        assert body["redirect_uri"].endswith("/sso/callback")

    def test_existing_user_linked_and_enriched(self, sso_config, idp, rsa_keypair):
        user = _make_user(f"linked.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")
        user.first_name = ""
        user.is_email_verified = False
        user.save()

        c = _client()
        _, state, nonce = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce, email=user.email)
        resp = _drive_callback(c, state, idp.id_token)
        assert resp.status_code == 200, resp.content

        user.refresh_from_db()
        assert user.first_name == "Ida"
        assert user.is_email_verified is True

    def test_state_is_single_use(self, sso_config, idp, rsa_keypair):
        c = _client()
        _, state, nonce = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce,
                                      email=f"once.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")
        assert _drive_callback(c, state, idp.id_token).status_code == 200
        replay = _drive_callback(c, state, idp.id_token)
        assert replay.status_code == 400

    def test_forged_state_rejected(self, sso_config, idp):
        c = _client()
        c.get(BEGIN_URL)
        resp = c.post(CALLBACK_URL, {"code": "x", "state": "forged-by-attacker"},
                      format="json")
        assert resp.status_code == 400

    def test_expired_state_rejected(self, sso_config, idp):
        c = _client()
        _, state, _ = _begin(c)
        store = _session_for(c)
        states = store["sso_state"]
        states[state]["created_at"] = time.time() - 9999
        store["sso_state"] = states
        store.save()
        resp = c.post(CALLBACK_URL, {"code": "x", "state": state}, format="json")
        assert resp.status_code == 400
        assert "expired" in resp.data["detail"].lower()

    def test_callback_on_other_tenant_rejected(self, sso_config, idp):
        c = _client()
        _, state, _ = _begin(c)
        store = _session_for(c)
        states = store["sso_state"]
        states[state]["schema"] = "public"  # flow started elsewhere
        store["sso_state"] = states
        store.save()
        resp = c.post(CALLBACK_URL, {"code": "x", "state": state}, format="json")
        assert resp.status_code == 400
        assert "institution" in resp.data["detail"].lower()

    def test_nonce_mismatch_rejected(self, sso_config, idp, rsa_keypair):
        c = _client()
        _, state, nonce = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce="attacker-chosen",
                                      email=f"x.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")
        resp = _drive_callback(c, state, idp.id_token)
        assert resp.status_code == 400
        assert User.objects.filter(email__startswith="x.").count() == 0

    def test_domain_restriction_blocks_outsiders(self, sso_config, idp, rsa_keypair):
        SsoConfig.objects.update(restrict_email_domain=IDP_EMAIL_DOMAIN)
        c = _client()
        _, state, nonce = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce,
                                      email="intruder@gmail.com")
        resp = _drive_callback(c, state, idp.id_token)
        assert resp.status_code == 403
        assert not User.objects.filter(email="intruder@gmail.com").exists()

    def test_jit_disabled_rejects_unknown_allows_known(self, sso_config, idp, rsa_keypair):
        SsoConfig.objects.update(allow_jit_provisioning=False)
        known = _make_user(f"known.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")

        c = _client()
        _, state, nonce = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce,
                                      email=f"stranger.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")
        assert _drive_callback(c, state, idp.id_token).status_code == 403

        _, state2, nonce2 = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce2, email=known.email)
        assert _drive_callback(c, state2, idp.id_token).status_code == 200

    def test_idp_error_response_surfaces(self, sso_config, idp):
        resp = _client().get(CALLBACK_URL + "?error=access_denied")
        assert resp.status_code == 400
        assert "access_denied" in resp.data["detail"]

    def test_token_exchange_failure_handled(self, sso_config, idp):
        idp.token_status = 500
        c = _client()
        _, state, _ = _begin(c)
        resp = c.post(CALLBACK_URL, {"code": "x", "state": state}, format="json")
        assert resp.status_code == 400
        assert "rejected" in resp.data["detail"].lower()

    def test_success_audit_event_persisted(self, sso_config, idp, rsa_keypair):
        from communications.models import AuditEvent
        c = _client()
        _, state, nonce = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce,
                                      email=f"audit.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")
        _drive_callback(c, state, idp.id_token)
        assert AuditEvent.objects.filter(action="auth.sso_login_success").exists()


class TestSsoWithMFA:
    def test_sso_user_with_device_goes_through_mfa_challenge(self, sso_config, idp, rsa_keypair):
        user = _make_user(f"mfa.{uuid.uuid4().hex[:6]}@{IDP_EMAIL_DOMAIN}")
        device = TOTPDevice.objects.create(user=user, name="authenticator",
                                           confirmed=True, digits=6, tolerance=1)

        c = _client()
        _, state, nonce = _begin(c)
        idp.id_token = _make_id_token(rsa_keypair, nonce=nonce, email=user.email)
        resp = _drive_callback(c, state, idp.id_token)
        assert resp.status_code == 200
        assert resp.data.get("mfa_required") is True

        # Middleware blocks protected APIs until the TOTP challenge is answered
        assert c.get("/api/enrollments/").status_code == 403

        device.refresh_from_db()
        ok = c.post(MFA_VERIFY_URL, {"code": _totp_code_next_window(device)},
                    format="json")
        assert ok.status_code == 200
        assert c.get("/api/enrollments/").status_code == 200


# ── admin config API ─────────────────────────────────────────────────────────

class TestSsoConfigAPI:
    def test_get_requires_manager(self, db):
        c = _client()
        c.force_authenticate(user=_make_user())
        assert c.get(CONFIG_URL).status_code == 403

    def test_unconfigured_shape(self, db):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.get(CONFIG_URL)
        assert resp.status_code == 200
        assert resp.data == {"enabled": False, "configured": False}

    def test_admin_can_configure_and_secret_is_write_only(self, db):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.put(CONFIG_URL, {
            "enabled": True,
            "label": "University SSO",
            "issuer": ISSUER,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "default_role": "instructor",
        }, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["enabled"] is True
        assert resp.data["has_client_secret"] is True
        assert "client_secret" not in resp.data

        config = SsoConfig.objects.get()
        assert config.client_secret == CLIENT_SECRET
        assert config.default_role == "instructor"

        # Empty secret on update keeps the stored value
        c.put(CONFIG_URL, {"label": "Renamed"}, format="json")
        config.refresh_from_db()
        assert config.client_secret == CLIENT_SECRET
        assert config.label == "Renamed"

    def test_enable_requires_full_credentials(self, db):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.put(CONFIG_URL, {"enabled": True, "issuer": ISSUER}, format="json")
        assert resp.status_code == 400

    def test_http_issuer_rejected_outside_localhost(self, db):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.put(CONFIG_URL, {"issuer": "http://evil.example.com",
                                  "client_id": "x"}, format="json")
        assert resp.status_code == 400
        assert "issuer" in resp.data

    def test_discover_endpoint_previews(self, db, idp):
        c = _client()
        c.force_authenticate(user=_make_admin())
        resp = c.post(DISCOVER_URL, {"issuer": ISSUER}, format="json")
        assert resp.status_code == 200
        assert resp.data["authorization_endpoint"] == f"{ISSUER}/authorize"
        assert "openid" in resp.data["scopes_supported"]

    def test_discover_requires_manager(self, db):
        c = _client()
        c.force_authenticate(user=_make_user())
        assert c.post(DISCOVER_URL, {"issuer": ISSUER}, format="json").status_code == 403
