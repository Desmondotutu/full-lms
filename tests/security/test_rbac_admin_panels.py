"""
Regression tests for two admin-panel RBAC defects.

Defect 1 — platform_admin (superadmin) got 403 from the Roles &
Permissions panel (``GET /api/admin/roles/catalogue/``) and the Course
Map Dashboard (``GET /api/course-map/admin/``), both gated on
``Permission.TENANT_MANAGE``, which the platform_admin grant set did not
include. ``authorize()``'s platform-admin blanket only applies when
``is_global_user`` is set, so a platform_admin created through the normal
user path fell through to the granular set and was denied. The super
role must hold every permission, systematically.

Defect 3 — institution_admin got 403 from the Workflows panel
(``GET /api/v1/workflows/templates/`` and ``.../events/``) even though
the panel is listed for that role. The workflow authoring gate is a role
allowlist, and the seeded ``workflow_authoring_roles`` AdminSetting
(``set_default_admin_settings``: platform_admin / head_of_training / qm)
overrides the code default wholesale — excluding institution_admin.
Institution admins manage workflows (TOE), so they must hold the
workflow permission in RBAC and pass the gate regardless of that seeded
setting.
"""
import pytest
from rest_framework.test import APIClient

from core_platform.models import AdminSetting
from core_platform.rbac import ROLE_PERMISSIONS, Permission, has_permission

pytestmark = pytest.mark.django_db


def _user(django_user_model, email, role, **extra):
    return django_user_model.objects.create_user(
        email=email, password="x", role=role, **extra
    )


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def platform_admin(django_user_model):
    # is_global_user=False is the regression condition: authorize()'s
    # blanket does not apply, so the granular grant set decides.
    return _user(
        django_user_model,
        "rbac_platform_admin@test.com",
        "platform_admin",
        is_global_user=False,
    )


@pytest.fixture
def institution_admin(django_user_model):
    return _user(
        django_user_model,
        "rbac_institution_admin@test.com",
        "institution_admin",
    )


# ── Defect 1: platform_admin is the super role ──────────────────────


def test_platform_admin_holds_every_permission():
    assert ROLE_PERMISSIONS["platform_admin"] == set(Permission)


def test_platform_admin_is_superset_of_institution_admin():
    assert ROLE_PERMISSIONS["institution_admin"] <= ROLE_PERMISSIONS["platform_admin"]


def test_platform_admin_has_tenant_manage(platform_admin):
    assert has_permission(platform_admin, Permission.TENANT_MANAGE) is True


def test_platform_admin_can_load_roles_and_permissions_panel(platform_admin):
    client = _client(platform_admin)
    catalogue = client.get("/api/admin/roles/catalogue/")
    assert catalogue.status_code == 200, catalogue.content
    roles = client.get("/api/admin/roles/")
    assert roles.status_code == 200, roles.content


def test_platform_admin_can_load_course_map_dashboard(platform_admin):
    res = _client(platform_admin).get("/api/course-map/admin/")
    assert res.status_code == 200, res.content


# ── Defect 3: institution_admin manages workflows ───────────────────


def test_institution_admin_holds_workflow_permission(institution_admin):
    assert Permission.WORKFLOW_MANAGE in ROLE_PERMISSIONS["institution_admin"]
    assert has_permission(institution_admin, Permission.WORKFLOW_MANAGE) is True


@pytest.fixture
def legacy_workflow_setting(db):
    """The seeded setting as shipped: no institution_admin in the list."""
    return AdminSetting.objects.create(
        key="workflow_authoring_roles",
        value={
            "roles": ["platform_admin", "head_of_training", "qm"],
            "description": "Admin, Head of Training, and Quality Manager may author templates",
        },
    )


def test_institution_admin_can_load_workflow_library(
    institution_admin, legacy_workflow_setting
):
    client = _client(institution_admin)
    templates = client.get("/api/v1/workflows/templates/")
    assert templates.status_code == 200, templates.content
    events = client.get("/api/v1/workflows/events/")
    assert events.status_code == 200, events.content


def test_platform_admin_can_load_workflow_library(
    platform_admin, legacy_workflow_setting
):
    client = _client(platform_admin)
    assert client.get("/api/v1/workflows/templates/").status_code == 200
    assert client.get("/api/v1/workflows/events/").status_code == 200


def test_non_author_role_still_refused_workflows(
    django_user_model, legacy_workflow_setting
):
    instructor = _user(
        django_user_model, "rbac_instructor@test.com", "instructor"
    )
    client = _client(instructor)
    assert client.get("/api/v1/workflows/templates/").status_code == 403
    assert client.get("/api/v1/workflows/events/").status_code == 403
