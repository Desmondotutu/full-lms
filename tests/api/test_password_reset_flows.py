"""
End-to-end tests for the identity lifecycle flows:
  POST /api/auth/forgot-password/     — email a reset link (anti-enumeration)
  POST /api/auth/reset-password/      — consume token, set new password
  POST /api/auth/invite-user/         — admin creates user + emails activation link
  POST /api/auth/accept-invitation/   — invited user sets initial password, signed in

Tokens are stateless (PasswordResetTokenGenerator): invalidated when the
password changes, tamper-evident, time-limited by PASSWORD_RESET_TIMEOUT.
"""

import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from rest_framework.test import APIClient

User = get_user_model()

TEST_DOMAIN = "test.localhost"  # tenant created by session conftest
TEST_PASSWORD = "TestPass123!"

FORGOT_URL = "/api/auth/forgot-password/"
RESET_URL = "/api/auth/reset-password/"
INVITE_URL = "/api/auth/invite-user/"
ACCEPT_URL = "/api/auth/accept-invitation/"


def _client() -> APIClient:
    return APIClient(SERVER_NAME=TEST_DOMAIN)


def _extract_reset_link(email_body: str) -> str:
    """Pull the reset/invite URL out of the console email body."""
    for line in email_body.splitlines():
        if "uid=" in line and "token=" in line:
            return line.strip()
    raise AssertionError(f"No reset link found in email: {email_body}")


def _uid_token_from_url(url: str) -> tuple[str, str]:
    from urllib.parse import parse_qs, urlparse

    qs = parse_qs(urlparse(url).query)
    return qs["uid"][0], qs["token"][0]


@pytest.fixture
def existing_user(db):
    email = f"reset_{uuid.uuid4().hex[:8]}@aviatolms.com"
    u = User.objects.create_user(
        email=email,
        password=TEST_PASSWORD,
        first_name="Rita",
        last_name="Reset",
        role="student",
        is_active=True,
    )
    return u


@pytest.fixture
def admin_user(db):
    email = f"admin_{uuid.uuid4().hex[:8]}@aviatolms.com"
    u = User.objects.create_user(
        email=email,
        password=TEST_PASSWORD,
        first_name="Ada",
        last_name="Admin",
        role="institution_admin",
        is_active=True,
    )
    return u


# ── Forgot password ─────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestForgotPassword:
    def test_sends_email_and_returns_200_for_existing_user(self, existing_user):
        client = _client()
        resp = client.post(FORGOT_URL, {"email": existing_user.email}, format="json")
        assert resp.status_code == 200
        assert len(mail.outbox) == 1
        assert "uid=" in mail.outbox[0].body

    def test_anti_enumeration_unknown_email_also_200_no_mail(self, db):
        client = _client()
        resp = client.post(FORGOT_URL, {"email": "nobody@aviatolms.com"}, format="json")
        assert resp.status_code == 200
        assert len(mail.outbox) == 0

    def test_unknown_and_known_return_same_body(self, existing_user):
        client = _client()
        r1 = client.post(FORGOT_URL, {"email": existing_user.email}, format="json")
        r2 = client.post(FORGOT_URL, {"email": "nobody@aviatolms.com"}, format="json")
        assert r1.json() == r2.json()


# ── Reset password ──────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestResetPassword:
    def test_full_flow_with_valid_token(self, existing_user):
        client = _client()
        client.post(FORGOT_URL, {"email": existing_user.email}, format="json")
        url = _extract_reset_link(mail.outbox[0].body)
        uid, token = _uid_token_from_url(url)

        resp = _client().post(
            RESET_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "BrandNew123!",
                "confirm_password": "BrandNew123!",
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        existing_user.refresh_from_db()
        assert existing_user.check_password("BrandNew123!")

    def test_token_invalidated_after_use(self, existing_user):
        client = _client()
        client.post(FORGOT_URL, {"email": existing_user.email}, format="json")
        uid, token = _uid_token_from_url(_extract_reset_link(mail.outbox[0].body))

        r1 = _client().post(
            RESET_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "BrandNew123!",
                "confirm_password": "BrandNew123!",
            },
            format="json",
        )
        assert r1.status_code == 200

        # Second use of the same link must fail (single-use via password change)
        r2 = _client().post(
            RESET_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "Another987!",
                "confirm_password": "Another987!",
            },
            format="json",
        )
        assert r2.status_code == 400

    def test_mismatched_confirmation(self, existing_user):
        client = _client()
        client.post(FORGOT_URL, {"email": existing_user.email}, format="json")
        uid, token = _uid_token_from_url(_extract_reset_link(mail.outbox[0].body))

        resp = _client().post(
            RESET_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "BrandNew123!",
                "confirm_password": "Different999!",
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "confirm_password" in resp.json()

    def test_weak_password_rejected(self, existing_user):
        client = _client()
        client.post(FORGOT_URL, {"email": existing_user.email}, format="json")
        uid, token = _uid_token_from_url(_extract_reset_link(mail.outbox[0].body))

        resp = _client().post(
            RESET_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "password",
                "confirm_password": "password",
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "new_password" in resp.json()

    def test_garbage_uid_and_token_rejected(self, db):
        resp = _client().post(
            RESET_URL,
            {
                "uid": "!!!",
                "token": "!!!",
                "new_password": "BrandNew123!",
                "confirm_password": "BrandNew123!",
            },
            format="json",
        )
        assert resp.status_code == 400


# ── Admin invite ────────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestInviteUser:
    def test_admin_can_invite_new_user(self, admin_user):
        client = _client()
        client.force_authenticate(user=admin_user)
        resp = client.post(
            INVITE_URL,
            {
                "email": f"newbie_{uuid.uuid4().hex[:6]}@aviatolms.com",
                "first_name": "Nora",
                "last_name": "Newbie",
                "role": "student",
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        assert len(mail.outbox) == 1
        (
            User.objects.get(email__iexact=resp.json().get("email", ""))
            if resp.json().get("email")
            else None
        )

    def test_unauthenticated_cannot_invite(self, db):
        resp = _client().post(INVITE_URL, {"email": "x@y.com"}, format="json")
        assert resp.status_code in (401, 403)

    def test_duplicate_active_user_conflict(self, admin_user, existing_user):
        client = _client()
        client.force_authenticate(user=admin_user)
        resp = client.post(INVITE_URL, {"email": existing_user.email}, format="json")
        assert resp.status_code == 409

    def test_reinvite_stale_account_sends_link(self, admin_user, db):
        stale = User.objects.create(
            email=f"stale_{uuid.uuid4().hex[:6]}@aviatolms.com",
            first_name="Stan",
            last_name="Stale",
            role="student",
            is_active=False,
        )
        stale.set_unusable_password()
        stale.save()

        client = _client()
        client.force_authenticate(user=admin_user)
        resp = client.post(INVITE_URL, {"email": stale.email}, format="json")
        assert resp.status_code == 201
        assert len(mail.outbox) == 1


# ── Accept invitation ───────────────────────────────────────────────────────


@pytest.mark.django_db
class TestAcceptInvitation:
    def test_accept_sets_password_verifies_email_and_signs_in(self, admin_user):
        # Invite
        client = _client()
        client.force_authenticate(user=admin_user)
        email = f"accept_{uuid.uuid4().hex[:6]}@aviatolms.com"
        client.post(
            INVITE_URL,
            {"email": email, "first_name": "Ivy", "last_name": "Invitee", "role": "student"},
            format="json",
        )
        uid, token = _uid_token_from_url(_extract_reset_link(mail.outbox[0].body))

        # Accept
        resp = _client().post(
            ACCEPT_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "Welcome123!",
                "confirm_password": "Welcome123!",
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        user = User.objects.get(email__iexact=email)
        user.refresh_from_db()
        assert user.check_password("Welcome123!")
        assert user.is_email_verified is True
        assert user.is_active is True

    def test_cannot_accept_twice(self, admin_user):
        email = f"twice_{uuid.uuid4().hex[:6]}@aviatolms.com"
        client = _client()
        client.force_authenticate(user=admin_user)
        client.post(
            INVITE_URL,
            {"email": email, "first_name": "Ivy", "last_name": "Invitee", "role": "student"},
            format="json",
        )
        uid, token = _uid_token_from_url(_extract_reset_link(mail.outbox[0].body))

        r1 = _client().post(
            ACCEPT_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "Welcome123!",
                "confirm_password": "Welcome123!",
            },
            format="json",
        )
        assert r1.status_code == 200
        r2 = _client().post(
            ACCEPT_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "Changed456!",
                "confirm_password": "Changed456!",
            },
            format="json",
        )
        assert r2.status_code == 400

    def test_rejects_weak_password(self, admin_user):
        email = f"weak_{uuid.uuid4().hex[:6]}@aviatolms.com"
        client = _client()
        client.force_authenticate(user=admin_user)
        client.post(
            INVITE_URL,
            {"email": email, "first_name": "Ivy", "last_name": "Invitee", "role": "student"},
            format="json",
        )
        uid, token = _uid_token_from_url(_extract_reset_link(mail.outbox[0].body))

        resp = _client().post(
            ACCEPT_URL,
            {
                "uid": uid,
                "token": token,
                "new_password": "password",
                "confirm_password": "password",
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "new_password" in resp.json()
