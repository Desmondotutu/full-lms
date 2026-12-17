"""
D7 — privacy notice + personal-data-breach routing (T-PR-01/02).

- The privacy notice is config-driven (settings.PRIVACY_NOTICE_TEXT).
- A personal-data breach routes through the security-incident workflow.
"""

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


@pytest.fixture
def institution(db):
    from academic.models import Institution

    return Institution.objects.create(name="Test Institution", short_name="TI")


@pytest.fixture
def admin(db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    return User.objects.create(
        email="admin@test.com",
        first_name="A",
        last_name="D",
        role="institution_admin",
        is_active=True,
    )


def _client(user):
    c = APIClient()
    c.force_authenticate(user=user)
    return c


class TestPrivacyNotice:
    def test_notice_returns_text(self, admin):
        c = _client(admin)
        resp = c.get("/api/privacy/notice/")
        assert resp.status_code == 200
        assert "notice" in resp.data
        assert resp.data["source"] == "settings"


class TestPrivacyBreach:
    def test_breach_creates_incident(self, admin, institution):
        from aviation.models import SecurityIncident

        c = _client(admin)
        resp = c.post(
            "/api/privacy/breaches/",
            {"title": "Data breach", "severity": "high", "description": "leak"},
            format="json",
        )
        assert resp.status_code == 201, resp.content
        incident = SecurityIncident.objects.get(pk=resp.data["id"])
        assert incident.title == "Data breach"
        assert incident.severity == "high"
        assert incident.corrective_action_id is not None
