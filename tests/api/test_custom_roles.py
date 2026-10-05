"""
Tenant custom roles tests (TG-6.4).

Covers role CRUD, permission-set management, user assignment, and the
integration with the RBAC policy engine (has_permission consults custom
roles when the built-in role matrix doesn't grant a permission).
"""
import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from core_platform.rbac import Permission, has_permission

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

ROLES_URL = "/api/admin/roles/"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def tenant_admin(db):
    return _user("roleadmin", "tenant_admin", is_staff=True)


@pytest.fixture
def guest_user(db):
    # `observer` was retired into `guest` (Part VII of the role reference).
    return _user("roleguest", "guest")


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


class TestCustomRoleCRUD:
    def test_admin_creates_role(self, tenant_admin):
        c = _client(tenant_admin)
        r = c.post(
            ROLES_URL,
            {"name": "Course Coordinator", "description": "Coordinates courses",
             "base_role": "instructor"},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["name"] == "Course Coordinator"

    def test_student_cannot_manage_roles(self):
        student = _user("rolestudent", "student")
        c = _client(student)
        assert c.get(ROLES_URL).status_code == 403
        assert c.post(ROLES_URL, {"name": "x"}, format="json").status_code == 403

    def test_invalid_base_role_rejected(self, tenant_admin):
        r = _client(tenant_admin).post(
            ROLES_URL, {"name": "Bad", "base_role": "wizard"}, format="json",
        )
        assert r.status_code == 400

    def test_set_permissions_and_assign(self, tenant_admin, guest_user):
        c = _client(tenant_admin)
        r = c.post(
            ROLES_URL, {"name": "Grade Viewer", "base_role": "guest"},
            format="json",
        )
        role_id = r.data["id"]

        # Grant gradebook edit — normally an instructor permission.
        r2 = c.post(
            f"{ROLES_URL}{role_id}/permissions/",
            {"permissions": ["gradebook.edit", "gradebook.view"]},
            format="json",
        )
        assert r2.status_code == 200, r2.content
        assert sorted(r2.data["permissions"]) == ["gradebook.edit", "gradebook.view"]

        r3 = c.post(
            f"{ROLES_URL}{role_id}/assign/",
            {"user_ids": [guest_user.id]},
            format="json",
        )
        assert r3.status_code == 200 and r3.data["assigned"] == 1

    def test_invalid_permission_string_rejected(self, tenant_admin):
        c = _client(tenant_admin)
        role_id = c.post(ROLES_URL, {"name": "Bounded"}, format="json").data["id"]
        r = c.post(
            f"{ROLES_URL}{role_id}/permissions/",
            {"permissions": ["not.a.permission"]},
            format="json",
        )
        assert r.status_code == 400


class TestCustomRoleRBACIntegration:
    def test_custom_role_grants_new_permission(self, tenant_admin, db):
        from accounts.models.custom_role import (
            CustomRole, CustomRolePermission, CustomUserRoleAssignment,
        )

        guest = _user("rbacguest", "guest")
        role = CustomRole.objects.create(
            name=f"Grader{uuid.uuid4().hex[:6]}", base_role="guest",
        )
        perm = CustomRolePermission.objects.create(permission="gradebook.edit")
        role.permissions.add(perm)
        CustomUserRoleAssignment.objects.create(user=guest, role=role)

        # Built-in matrix denies gradebook.edit to guests...
        assert Permission.GRADEBOOK_EDIT not in __import__(
            "core_platform.rbac", fromlist=["ROLE_PERMISSIONS"]
        ).ROLE_PERMISSIONS["guest"]
        # ...but the custom role grants it.
        assert has_permission(guest, Permission.GRADEBOOK_EDIT) is True
        assert has_permission(guest, Permission.COURSE_DELETE) is False

    def test_inactive_role_grants_nothing(self, db):
        from accounts.models.custom_role import (
            CustomRole, CustomRolePermission, CustomUserRoleAssignment,
        )

        guest = _user("rbacoff", "guest")
        role = CustomRole.objects.create(
            name=f"Sleepy{uuid.uuid4().hex[:6]}", is_active=False,
        )
        perm = CustomRolePermission.objects.create(permission="gradebook.edit")
        role.permissions.add(perm)
        CustomUserRoleAssignment.objects.create(user=guest, role=role)
        assert has_permission(guest, Permission.GRADEBOOK_EDIT) is False

    def test_builtin_role_permissions_unchanged(self, db):
        instructor = _user("rbacinstr", "instructor")
        assert has_permission(instructor, Permission.COURSE_EDIT) is True
        assert has_permission(instructor, Permission.TENANT_MANAGE) is False
