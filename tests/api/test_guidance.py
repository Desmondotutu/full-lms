"""
T-GD-01 acceptance tests — in-app guidance.

- An admin can author tooltip/walkthrough/message guidance for a named screen.
- It renders only to the roles the admin selects.
- ``for-me`` returns applicable guidance for the requesting user.
"""

import pytest
from rest_framework.test import APIClient

from communications.models import InAppGuidance

pytestmark = pytest.mark.django_db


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


@pytest.fixture
def student(db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    return User.objects.create(
        email="student@test.com",
        first_name="S",
        last_name="T",
        role="student",
        is_active=True,
    )


def _client(user):
    c = APIClient()
    c.force_authenticate(user=user)
    return c


class TestInAppGuidance:
    def test_admin_creates_tooltip(self, admin):
        c = _client(admin)
        resp = c.post(
            "/api/guidance/",
            {
                "title": "Help",
                "kind": "tooltip",
                "content": "Use the Map tab.",
                "screen": "/courses/5",
                "roles": ["student"],
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        assert InAppGuidance.objects.filter(title="Help").exists()

    def test_for_me_respects_roles(self, admin, student):
        InAppGuidance.objects.create(
            title="For students",
            kind="tooltip",
            content="hi",
            screen="/gradebook",
            roles=["student"],
            enabled=True,
        )
        InAppGuidance.objects.create(
            title="For admins",
            kind="message",
            content="admin",
            screen="/gradebook",
            roles=["institution_admin"],
            enabled=True,
        )
        c = _client(student)
        resp = c.get("/api/guidance/for-me/?screen=/gradebook")
        titles = [g["title"] for g in resp.data]
        assert "For students" in titles
        assert "For admins" not in titles

    def test_for_me_all_roles_when_empty(self, student):
        InAppGuidance.objects.create(
            title="Everyone",
            kind="message",
            content="hi",
            screen="/",
            roles=[],
            enabled=True,
        )
        c = _client(student)
        resp = c.get("/api/guidance/for-me/?screen=/")
        assert any(g["title"] == "Everyone" for g in resp.data)

    def test_disabled_not_returned(self, student):
        InAppGuidance.objects.create(
            title="Off",
            kind="message",
            content="hi",
            screen="/",
            roles=[],
            enabled=False,
        )
        c = _client(student)
        resp = c.get("/api/guidance/for-me/?screen=/")
        assert not any(g["title"] == "Off" for g in resp.data)

    def test_student_cannot_create(self, student):
        c = _client(student)
        resp = c.post(
            "/api/guidance/",
            {"title": "X", "kind": "message", "content": "x", "screen": "/"},
            format="json",
        )
        assert resp.status_code in (403, 400)
