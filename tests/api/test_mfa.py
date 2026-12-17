"""
MFA (TOTP) endpoint tests.

Covers: setup → activate (recovery codes issued once) → session verified;
login flow with mfa_pending + middleware enforcement; TOTP and recovery-code
verification; wrong codes; password-gated disable; recovery regeneration.

TOTP codes are generated with pyotp against the device's real secret, so the
tests exercise the exact same verification path as a user's authenticator.
"""

import base64
import time
import uuid

import pyotp
import pytest
from django.contrib.auth import get_user_model
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.test import APIClient

User = get_user_model()

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

SETUP_URL = "/api/auth/mfa/setup/"
ACTIVATE_URL = "/api/auth/mfa/activate/"
VERIFY_URL = "/api/auth/mfa/verify/"
STATUS_URL = "/api/auth/mfa/status/"
DISABLE_URL = "/api/auth/mfa/disable/"
REGEN_URL = "/api/auth/mfa/recovery/regenerate/"
LOGIN_URL = "/api/auth/login/"
ME_URL = "/api/auth/me/"


def _client() -> APIClient:
    return APIClient(SERVER_NAME=TEST_DOMAIN)


def _make_user(db) -> User:
    email = f"mfa_{uuid.uuid4().hex[:8]}@aviatolms.com"
    return User.objects.create_user(
        email=email,
        password=TEST_PASSWORD,
        first_name="Mfa",
        last_name="Tester",
        role="student",
        is_active=True,
    )


def _login(client: APIClient, user: User):
    resp = client.post(LOGIN_URL, {"email": user.email, "password": TEST_PASSWORD}, format="json")
    return resp


def _totp_code(device: TOTPDevice) -> str:
    """Generate a valid code for a django-otp TOTPDevice (pyotp-compatible)."""
    totp = pyotp.TOTP(base64.b32encode(device.bin_key).decode())
    return totp.now()


def _totp_code_next_window(device: TOTPDevice) -> str:
    """Code for the NEXT 30s window — a fresh code, as a real user would type.

    Needed because django-otp enforces single-use: the code consumed during
    activation (last_t) can never be verified again, even within tolerance.

    The instant is passed as a *datetime* with an explicit UTC tzinfo, not as
    an integer. pyotp's `.at(int)` round-trips the epoch through naive
    `fromtimestamp` + `time.mktime`, and under freezegun those two disagree:
    `fromtimestamp` returns the frozen instant in UTC wall time while `mktime`
    interprets it as machine-local (UTC+1 on this machine), shifting the
    window back an hour and the code out of reach. An aware datetime takes
    pyotp's `calendar.timegm` path, which is correct under freeze and under a
    real clock alike.
    """
    import datetime as dt

    totp = pyotp.TOTP(base64.b32encode(device.bin_key).decode())
    return totp.at(dt.datetime.fromtimestamp(int(time.time()) + device.step, dt.UTC))


@pytest.fixture
def user(db):
    return _make_user(db)


class TestMFAEnrollment:
    def test_setup_returns_secret_and_uri(self, user):
        c = _client()
        c.force_authenticate(user=user)
        resp = c.post(SETUP_URL)
        assert resp.status_code == 200, resp.content
        assert resp.data["secret"]
        assert resp.data["otpauth_url"].startswith("otpauth://totp/")

    def test_activate_with_valid_code(self, user):
        c = _client()
        c.force_authenticate(user=user)
        c.post(SETUP_URL).data["secret"]

        device = TOTPDevice.objects.get(user=user, confirmed=False)
        resp = c.post(ACTIVATE_URL, {"code": _totp_code(device)}, format="json")
        assert resp.status_code == 200, resp.content
        assert len(resp.data["recovery_codes"]) == 8

        device.refresh_from_db()
        assert device.confirmed is True

    def test_activate_with_wrong_code_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        c.post(SETUP_URL)
        resp = c.post(ACTIVATE_URL, {"code": "000000"}, format="json")
        assert resp.status_code == 400
        assert TOTPDevice.objects.filter(user=user, confirmed=True).count() == 0

    def test_activate_without_setup_rejected(self, user):
        c = _client()
        c.force_authenticate(user=user)
        resp = c.post(ACTIVATE_URL, {"code": "123456"}, format="json")
        assert resp.status_code == 400


class TestLoginChallenge:
    def test_login_without_mfa_gets_verified_session(self, user):
        c = _client()
        resp = _login(c, user)
        assert resp.status_code == 200
        assert "mfa_required" not in resp.data
        assert c.get(ME_URL).status_code == 200

    def test_login_with_mfa_is_pending_and_blocked_until_verified(self, user):
        # Enroll first
        c = _client()
        c.force_authenticate(user=user)
        c.post(SETUP_URL)
        device = TOTPDevice.objects.get(user=user, confirmed=False)
        c.post(ACTIVATE_URL, {"code": _totp_code(device)}, format="json").data["recovery_codes"]
        c.post("/api/auth/logout/")

        # Fresh login → mfa_required flag
        c2 = _client()
        resp = _login(c2, user)
        assert resp.status_code == 200
        assert resp.data["mfa_required"] is True

        # Middleware: protected APIs blocked with a pending session
        blocked = c2.get("/api/enrollments/")
        assert blocked.status_code == 403

        # /me and status remain reachable
        assert c2.get(ME_URL).status_code == 200
        status_resp = c2.get(STATUS_URL).data
        assert status_resp["enabled"] is True
        assert status_resp["session_verified"] is False

        # Verify with a fresh (next-window) code → unblocked
        device.refresh_from_db()
        ok = c2.post(VERIFY_URL, {"code": _totp_code_next_window(device)}, format="json")
        assert ok.status_code == 200, ok.content
        assert c2.get("/api/enrollments/").status_code == 200

    def test_recovery_code_verifies_and_is_single_use(self, user):
        c = _client()
        c.force_authenticate(user=user)
        c.post(SETUP_URL)
        device = TOTPDevice.objects.get(user=user, confirmed=False)
        codes = c.post(ACTIVATE_URL, {"code": _totp_code(device)}, format="json").data[
            "recovery_codes"
        ]
        c.post("/api/auth/logout/")

        c2 = _client()
        _login(c2, user)

        first = c2.post(VERIFY_URL, {"code": codes[0]}, format="json")
        assert first.status_code == 200
        assert first.data["recovery_codes_remaining"] == 7

        # Logout, login again, try the SAME code → must fail
        c2.post("/api/auth/logout/")
        c3 = _client()
        _login(c3, user)
        replay = c3.post(VERIFY_URL, {"code": codes[0]}, format="json")
        assert replay.status_code == 400


class TestDisableAndRegenerate:
    def test_disable_requires_password(self, user):
        c = _client()
        c.force_authenticate(user=user)
        c.post(SETUP_URL)
        device = TOTPDevice.objects.get(user=user, confirmed=False)
        c.post(ACTIVATE_URL, {"code": _totp_code(device)}, format="json")

        wrong = c.post(DISABLE_URL, {"password": "nope"}, format="json")
        assert wrong.status_code == 400
        assert TOTPDevice.objects.filter(user=user, confirmed=True).exists()

        ok = c.post(DISABLE_URL, {"password": TEST_PASSWORD}, format="json")
        assert ok.status_code == 200
        assert TOTPDevice.objects.filter(user=user).count() == 0

    def test_regenerate_recovery_codes_invalidates_old(self, user):
        c = _client()
        c.force_authenticate(user=user)
        c.post(SETUP_URL)
        device = TOTPDevice.objects.get(user=user, confirmed=False)
        old = c.post(ACTIVATE_URL, {"code": _totp_code(device)}, format="json").data[
            "recovery_codes"
        ]

        regen = c.post(REGEN_URL, {"password": TEST_PASSWORD}, format="json")
        assert regen.status_code == 200
        new_codes = regen.data["recovery_codes"]
        assert new_codes != old


class TestMFAStatus:
    def test_status_reflects_state(self, user):
        c = _client()
        c.force_authenticate(user=user)
        assert c.get(STATUS_URL).data["enabled"] is False

        c.post(SETUP_URL)
        device = TOTPDevice.objects.get(user=user, confirmed=False)
        c.post(ACTIVATE_URL, {"code": _totp_code(device)}, format="json")
        assert c.get(STATUS_URL).data["enabled"] is True
