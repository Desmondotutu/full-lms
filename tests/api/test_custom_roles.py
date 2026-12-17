"""
Custom roles tests (TG-6.4).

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
def institution_admin(db):
    return _user("roleadmin", "institution_admin", is_staff=True)


@pytest.fixture
def guest_user(db):
    # `observer` was retired into `guest` (Part VII of the role reference).
    return _user("roleguest", "guest")


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


class TestCustomRoleCRUD:
    def test_admin_creates_role(self, institution_admin):
        c = _client(institution_admin)
        r = c.post(
            ROLES_URL,
            {
                "name": "Course Coordinator",
                "description": "Coordinates courses",
                "base_role": "instructor",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["name"] == "Course Coordinator"

    def test_student_cannot_manage_roles(self, db):
        student = _user("rolestudent", "student")
        c = _client(student)
        assert c.get(ROLES_URL).status_code == 403
        assert c.post(ROLES_URL, {"name": "x"}, format="json").status_code == 403

    def test_invalid_base_role_rejected(self, institution_admin):
        r = _client(institution_admin).post(
            ROLES_URL,
            {"name": "Bad", "base_role": "wizard"},
            format="json",
        )
        assert r.status_code == 400

    def test_set_permissions_and_assign(self, institution_admin, guest_user):
        c = _client(institution_admin)
        r = c.post(
            ROLES_URL,
            {"name": "Grade Viewer", "base_role": "guest"},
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

    def test_invalid_permission_string_rejected(self, institution_admin):
        c = _client(institution_admin)
        role_id = c.post(ROLES_URL, {"name": "Bounded"}, format="json").data["id"]
        r = c.post(
            f"{ROLES_URL}{role_id}/permissions/",
            {"permissions": ["not.a.permission"]},
            format="json",
        )
        assert r.status_code == 400


class TestRoleCatalogue:
    """GET /admin/roles/catalogue/ — powers the Roles & Permissions panel."""

    def test_catalogue_lists_system_roles_and_permissions(self, institution_admin):
        r = _client(institution_admin).get(f"{ROLES_URL}catalogue/")
        assert r.status_code == 200, r.content
        body = r.data
        # Every built-in role appears with its code-defined permissions.
        slugs = {row["slug"] for row in body["system_roles"]}
        assert "institution_admin" in slugs
        assert "student" in slugs
        for row in body["system_roles"]:
            assert isinstance(row["permissions"], list)
            assert row["name"]  # humanized, never empty
        # Permissions are grouped by app with friendly labels.
        assert body["permissions"], "permission groups must not be empty"
        for group in body["permissions"]:
            assert group["app"] and group["label"]
            assert group["permissions"], f"group {group['app']} empty"
            for perm in group["permissions"]:
                assert perm["value"].startswith(group["app"] + ".")
                assert perm["label"] != perm["value"]  # humanized

    def test_catalogue_denied_to_non_admin(self, db):
        r = _client(_user("catguest", "guest")).get(f"{ROLES_URL}catalogue/")
        assert r.status_code == 403


class TestRoleMembers:
    """members / assign / unassign round-trip."""

    def _make_role(self, client, name="Members Role"):
        return client.post(ROLES_URL, {"name": name, "base_role": "guest"}, format="json").data

    def test_members_list_assign_unassign(self, institution_admin, guest_user):
        c = _client(institution_admin)
        role_id = self._make_role(c)["id"]

        # Empty at first.
        r = c.get(f"{ROLES_URL}{role_id}/members/")
        assert r.status_code == 200 and r.data["members"] == []

        # Assign, then listed as a member.
        assert (
            c.post(
                f"{ROLES_URL}{role_id}/assign/", {"user_ids": [guest_user.id]}, format="json"
            ).status_code
            == 200
        )
        members = c.get(f"{ROLES_URL}{role_id}/members/").data["members"]
        assert [m["id"] for m in members] == [guest_user.id]
        assert members[0]["email"] == guest_user.email

        # Assigning the same user twice does not duplicate.
        c.post(f"{ROLES_URL}{role_id}/assign/", {"user_ids": [guest_user.id]}, format="json")
        assert len(c.get(f"{ROLES_URL}{role_id}/members/").data["members"]) == 1

        # Unassign removes them.
        assert (
            c.post(
                f"{ROLES_URL}{role_id}/unassign/", {"user_ids": [guest_user.id]}, format="json"
            ).status_code
            == 200
        )
        assert c.get(f"{ROLES_URL}{role_id}/members/").data["members"] == []


class TestCustomRoleRBACIntegration:
    def test_custom_role_grants_new_permission(self, institution_admin, db):
        from accounts.models.custom_role import (
            CustomRole,
            CustomRolePermission,
            CustomUserRoleAssignment,
        )

        guest = _user("rbacguest", "guest")
        role = CustomRole.objects.create(
            name=f"Grader{uuid.uuid4().hex[:6]}",
            base_role="guest",
        )
        perm = CustomRolePermission.objects.create(permission="gradebook.edit")
        role.permissions.add(perm)
        CustomUserRoleAssignment.objects.create(user=guest, role=role)

        # Built-in matrix denies gradebook.edit to guests...
        assert (
            Permission.GRADEBOOK_EDIT
            not in __import__("core_platform.rbac", fromlist=["ROLE_PERMISSIONS"]).ROLE_PERMISSIONS[
                "guest"
            ]
        )
        # ...but the custom role grants it.
        assert has_permission(guest, Permission.GRADEBOOK_EDIT) is True
        assert has_permission(guest, Permission.COURSE_DELETE) is False

    def test_inactive_role_grants_nothing(self, db):
        from accounts.models.custom_role import (
            CustomRole,
            CustomRolePermission,
            CustomUserRoleAssignment,
        )

        guest = _user("rbacoff", "guest")
        role = CustomRole.objects.create(
            name=f"Sleepy{uuid.uuid4().hex[:6]}",
            is_active=False,
        )
        perm = CustomRolePermission.objects.create(permission="gradebook.edit")
        role.permissions.add(perm)
        CustomUserRoleAssignment.objects.create(user=guest, role=role)
        assert has_permission(guest, Permission.GRADEBOOK_EDIT) is False

    def test_builtin_role_permissions_unchanged(self, db):
        instructor = _user("rbacinstr", "instructor")
        assert has_permission(instructor, Permission.COURSE_EDIT) is True
        assert has_permission(instructor, Permission.TENANT_MANAGE) is False
