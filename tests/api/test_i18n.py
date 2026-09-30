"""
i18n scaffold tests.

Covers: the public /api/i18n/ resolution chain (user preference → tenant
default → settings), the language preference API (validation + activation),
per-user translated reset emails, and the tenant default_language field.
"""
import uuid

from django.core import mail
from django.test import override_settings

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from tenants.models import Tenant

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

I18N_URL = "/api/i18n/"
LANG_URL = "/api/auth/language/"
FORGOT_URL = "/api/auth/forgot-password/"


def _client():
    return APIClient(SERVER_NAME=TEST_DOMAIN)


def _make_user(role="student", **extra):
    email = extra.pop("email", f"i18n_{uuid.uuid4().hex[:8]}@aviatolms.com")
    return CustomUser.objects.create_user(
        email=email, password=TEST_PASSWORD,
        first_name="I", last_name="N", role=role, is_active=True, **extra)


@pytest.fixture
def user(db):
    return _make_user()


# ── /api/i18n/ ───────────────────────────────────────────────────────────────

class TestI18nEndpoint:
    @staticmethod
    def _get_json(client):
        import json
        response = client.get(I18N_URL)
        return json.loads(response.content)

    def test_anonymous_gets_default_language(self, db):
        data = self._get_json(_client())
        assert data["language"] == "en"
        codes = [l["code"] for l in data["languages"]]
        assert codes == ["en", "es", "fr", "pt", "ar"]

    def test_user_preference_wins(self, user):
        user.preferred_language = "es"
        user.save(update_fields=["preferred_language"])
        c = _client()
        c.force_authenticate(user)
        assert self._get_json(c)["language"] == "es"

    def test_tenant_default_used_when_no_preference(self, db):
        tenant = Tenant.objects.first()
        tenant.default_language = "es"
        tenant.save(update_fields=["default_language"])
        try:
            assert self._get_json(_client())["language"] == "es"
        finally:
            tenant.default_language = "en"
            tenant.save(update_fields=["default_language"])


# ── Language preference API ──────────────────────────────────────────────────

class TestLanguagePreference:
    def test_set_and_reset(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.patch(LANG_URL, {"language": "es"}, format="json")
        assert r.status_code == 200, r.content
        user.refresh_from_db()
        assert user.preferred_language == "es"

        r = c.patch(LANG_URL, {"language": ""}, format="json")
        assert r.status_code == 200
        user.refresh_from_db()
        assert user.preferred_language == ""

    def test_invalid_language_rejected(self, user):
        c = _client()
        c.force_authenticate(user)
        r = c.patch(LANG_URL, {"language": "xx"}, format="json")
        assert r.status_code == 400
        user.refresh_from_db()
        assert user.preferred_language == ""

    def test_requires_authentication(self, db):
        assert _client().patch(LANG_URL, {"language": "es"}, format="json").status_code in (401, 403)


# ── Translated transactional email ───────────────────────────────────────────

class TestTranslatedEmails:
    @override_settings(LANGUAGE_CODE="en")
    def test_reset_email_translated_per_subject(self, user):
        user.preferred_language = "es"
        user.save(update_fields=["preferred_language"])
        r = _client().post(FORGOT_URL, {"email": user.email}, format="json")
        assert r.status_code == 200
        assert len(mail.outbox) == 1
        assert mail.outbox[0].subject == "Restablece tu contraseña"
        assert "restablecer tu contraseña" in mail.outbox[0].body

    @override_settings(LANGUAGE_CODE="en")
    def test_reset_email_english_for_english_user(self, user):
        r = _client().post(FORGOT_URL, {"email": user.email}, format="json")
        assert r.status_code == 200
        assert len(mail.outbox) == 1
        assert mail.outbox[0].subject == "Reset your password"
