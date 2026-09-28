"""
Self-service password change endpoint tests.

POST /api/auth/change-password/ — verifies current password, enforces
AUTH_PASSWORD_VALIDATORS, keeps the session alive, and audits the change.

Uses SERVER_NAME=test.localhost (the tenant created by the session conftest)
so django-tenants resolves the same schema for the login session, the user
row, and every request — mirroring tests/smoke/test_critical_path.py.
"""
import uuid

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

User = get_user_model()

TEST_DOMAIN = "test.localhost"  # existing domain from session conftest
TEST_PASSWORD = "TestPass123!"
CHANGE_URL = "/api/auth/change-password/"


@pytest.fixture
def api_client():
    return APIClient(SERVER_NAME=TEST_DOMAIN)


@pytest.fixture
def user(db):
    """Active user with a known password (unique email per run)."""
    email = f"pwchange_{uuid.uuid4().hex[:8]}@aviatolms.com"
    u = User.objects.create_user(
        email=email,
        password=TEST_PASSWORD,
        first_name="Pass",
        last_name="Changer",
        role="student",
        is_active=True,
    )
    return u


def _login(client, user):
    ok = client.login(email=user.email, password=TEST_PASSWORD)
    assert ok, "test login failed"


class TestChangePassword:
    def test_success_changes_password_and_keeps_session(self, api_client, user):
        _login(api_client, user)
        resp = api_client.post(
            CHANGE_URL,
            {
                "current_password": TEST_PASSWORD,
                "new_password": "NewSecure456!",
                "confirm_password": "NewSecure456!",
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        user.refresh_from_db()
        assert user.check_password("NewSecure456!")
        # Session stays alive after the change
        me = api_client.get("/api/auth/me/")
        assert me.status_code == 200
        assert me.data["email"] == user.email

    def test_wrong_current_password_rejected(self, api_client, user):
        _login(api_client, user)
        resp = api_client.post(
            CHANGE_URL,
            {
                "current_password": "WrongPassword1!",
                "new_password": "NewSecure456!",
                "confirm_password": "NewSecure456!",
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "incorrect" in resp.json()["current_password"][0].lower()
        user.refresh_from_db()
        assert user.check_password(TEST_PASSWORD)  # unchanged

    def test_new_password_must_differ(self, api_client, user):
        _login(api_client, user)
        resp = api_client.post(
            CHANGE_URL,
            {
                "current_password": TEST_PASSWORD,
                "new_password": TEST_PASSWORD,
                "confirm_password": TEST_PASSWORD,
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "different" in resp.json()["new_password"][0].lower()

    def test_mismatched_confirmation_rejected(self, api_client, user):
        _login(api_client, user)
        resp = api_client.post(
            CHANGE_URL,
            {
                "current_password": TEST_PASSWORD,
                "new_password": "NewSecure456!",
                "confirm_password": "Different789!",
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "match" in resp.json()["confirm_password"][0].lower()

    def test_weak_password_rejected_by_validators(self, api_client, user):
        _login(api_client, user)
        resp = api_client.post(
            CHANGE_URL,
            {
                "current_password": TEST_PASSWORD,
                "new_password": "password",
                "confirm_password": "password",
            },
            format="json",
        )
        assert resp.status_code == 400
        assert "new_password" in resp.json()
        user.refresh_from_db()
        assert user.check_password(TEST_PASSWORD)  # unchanged

    def test_unauthenticated_gets_401_or_403(self, api_client, db):
        resp = api_client.post(
            CHANGE_URL,
            {"current_password": "x", "new_password": "y", "confirm_password": "y"},
            format="json",
        )
        assert resp.status_code in (401, 403)
