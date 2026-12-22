"""
Role-model invariants for the Part VII realignment.

docs/role_extract_for_reference.txt ("Role Hierarchy for Our Platform")
replaced four system roles and added a second, course-scoped role layer.
Merging roles is only safe if it never silently removes a grant, and the
code-defined matrix is only trustworthy if the things that mirror it —
``CustomUser.ROLE_CHOICES``, the seeded ``Role`` catalogue, the data
migration's literals, and ``TeachingAssignment.ROLE_CHOICES`` — stay in
step. Each test below pins one of those relationships.

These are pure-python checks (no DB) except where a row is genuinely
needed, so they run fast and guard the merge itself rather than any
endpoint.
"""
import uuid

import pytest
from django.contrib.auth import get_user_model

from core_platform.rbac import (
    COURSE_ROLE_PERMISSIONS,
    Permission,
    RETIRED_ROLE_MAP,
    ROLE_PERMISSIONS,
    course_role_permissions,
    effective_system_roles,
    has_course_permission,
    has_permission,
    resolve_role_slug,
)

User = get_user_model()

TEST_PASSWORD = "SecureTestPass123!"


def _mk_user(role: str, is_active: bool = True, **extra) -> User:
    """create_user() sets ``is_active`` itself, so it is an explicit
    parameter here rather than something folded into ``**extra``."""
    email = f"rm_{role}_{uuid.uuid4().hex[:8]}@rolemodel.test"
    user = User.objects.create_user(
        email=email,
        password=TEST_PASSWORD,
        first_name="Role",
        last_name="Model",
        role=role,
        is_active=is_active,
        **extra,
    )
    assert user.is_active is is_active
    return user


# ═══════════════════════════════════════════════════════════════════════════
# 1. The retired slugs
# ═══════════════════════════════════════════════════════════════════════════

#: The single narrowing accepted in the merge, documented in
#: RETIRED_ROLE_MAP. Listing it here means the exception has to be
#: *explicitly* maintained: if someone later restores those grants to
#: `guest`, the test telling them the exception is now stale will fail,
#: and the set can be emptied.
KNOWN_NARROWINGS: dict[str, set[Permission]] = {
    "observer": {Permission.ASSESSMENT_VIEW, Permission.GRADEBOOK_VIEW},
}


class TestRetiredRoleMapping:
    def test_every_replacement_is_a_real_role(self):
        for old, new in RETIRED_ROLE_MAP.items():
            assert new in ROLE_PERMISSIONS, (
                f"RETIRED_ROLE_MAP['{old}'] points at '{new}', which is not "
                f"a live role — resolve_role_slug() would hand back a slug "
                f"with an empty permission set."
            )

    def test_retired_slugs_are_not_live_roles(self):
        """A retired slug must not also be a key in ROLE_PERMISSIONS.

        If it were, migration 0014's UPDATE and resolve_role_slug() would
        disagree about which definition wins.
        """
        for old in RETIRED_ROLE_MAP:
            assert old not in ROLE_PERMISSIONS, (
                f"'{old}' is both retired and live."
            )
            assert old not in dict(
                __import__(
                    "accounts.models.custom_user", fromlist=["CustomUser"]
                ).CustomUser.ROLE_CHOICES
            )

    def test_replacements_are_permission_supersets(self):
        """Nobody loses access to the merge, except where documented.

        Reconstructs each retired role's old grant set from git history's
        successor semantics: for every permission the retired slug used to
        reach, the replacement must reach it too — or the gap must be
        listed in KNOWN_NARROWINGS.
        """
        # The retired roles' grants, restated here rather than imported
        # from history: this is the promise made to whoever held the role.
        retired_grants: dict[str, set[Permission]] = {
            "registrar": {
                Permission.TENANT_VIEW_USERS,
                Permission.ENROLLMENT_MANAGE,
                Permission.ENROLLMENT_VIEW,
                Permission.COURSE_VIEW,
                Permission.GRADEBOOK_VIEW,
                Permission.CERTIFICATE_VIEW,
            },
            "observer": {
                Permission.COURSE_VIEW,
                Permission.ASSESSMENT_VIEW,
                Permission.GRADEBOOK_VIEW,
            },
            "authority_inspector": {
                Permission.COURSE_VIEW,
                Permission.ENROLLMENT_VIEW,
                Permission.ASSESSMENT_VIEW,
                Permission.GRADEBOOK_VIEW,
                Permission.AUDIT_VIEW,
                Permission.AUDIT_EXPORT,
                Permission.CERTIFICATE_VIEW,
                Permission.FILE_DOWNLOAD,
            },
            "training_center_director": {
                Permission.TENANT_MANAGE,
                Permission.TENANT_VIEW_USERS,
                Permission.TENANT_MANAGE_USERS,
                Permission.COURSE_VIEW,
                Permission.ENROLLMENT_MANAGE,
                Permission.GRADEBOOK_VIEW,
            },
        }
        assert set(retired_grants) == set(RETIRED_ROLE_MAP), (
            "retired_grants must cover exactly the retired slugs."
        )

        for old, grants in retired_grants.items():
            replacement = ROLE_PERMISSIONS[RETIRED_ROLE_MAP[old]]
            lost = grants - replacement
            expected_lost = KNOWN_NARROWINGS.get(old, set())
            assert lost == expected_lost, (
                f"{old} → {RETIRED_ROLE_MAP[old]} changes the grant set in "
                f"an undocumented way. Unexpectedly lost: "
                f"{sorted(p.value for p in lost - expected_lost)}; "
                f"no longer lost (update KNOWN_NARROWINGS): "
                f"{sorted(p.value for p in expected_lost - lost)}."
            )

    def test_resolve_is_idempotent(self):
        """resolve_role_slug(resolve_role_slug(x)) == x for every input."""
        for slug in list(ROLE_PERMISSIONS) + list(RETIRED_ROLE_MAP):
            once = resolve_role_slug(slug)
            assert resolve_role_slug(once) == once, f"{slug} does not settle"
            assert once in ROLE_PERMISSIONS

    def test_resolve_passes_through_unknown_slugs(self):
        assert resolve_role_slug("wizard") == "wizard"
        assert resolve_role_slug("") == ""

    def test_retired_slug_still_grants_via_resolution(self, db):
        """A row migration 0014 has not reached still resolves to real perms.

        This is the fail-safe for a fixture, an unmigrated schema, or a
        restored backup: `registrar` must behave as `transcript_officer`
        rather than dropping to an empty set.
        """
        officer = _mk_user("transcript_officer")
        legacy = _mk_user("registrar")
        for perm in ROLE_PERMISSIONS["transcript_officer"]:
            assert has_permission(officer, perm) is True
            assert has_permission(legacy, perm) is True, (
                f"legacy `registrar` lost {perm.value} that "
                f"`transcript_officer` grants"
            )


# ═══════════════════════════════════════════════════════════════════════════
# 2. The catalogue mirrors the code-defined matrix
# ═══════════════════════════════════════════════════════════════════════════


class TestCatalogueParity:
    def test_role_choices_match_role_permissions_keys(self):
        """``CustomUser.ROLE_CHOICES`` and ``ROLE_PERMISSIONS`` agree.

        A role in one but not the other is the classic silent failure: a
        choice the engine grants nothing to, or a grant no user can ever
        be given.
        """
        from accounts.models.custom_user import CustomUser

        choices = {slug for slug, _ in CustomUser.ROLE_CHOICES}
        assert choices == set(ROLE_PERMISSIONS), (
            f"only in ROLE_CHOICES: {sorted(choices - set(ROLE_PERMISSIONS))}; "
            f"only in ROLE_PERMISSIONS: {sorted(set(ROLE_PERMISSIONS) - choices)}."
        )

    def test_no_role_is_empty(self):
        for role, perms in ROLE_PERMISSIONS.items():
            assert perms, f"role '{role}' grants nothing"

    def test_course_roles_are_not_system_roles(self):
        """Part I §1.2: the two layers must not be conflated.

        Putting `grader` in ROLE_CHOICES would make a person a grader of
        every course on the platform instead of the one they were
        assigned to.
        """
        from accounts.models.custom_user import CustomUser

        choices = {slug for slug, _ in CustomUser.ROLE_CHOICES}
        course_only = set(COURSE_ROLE_PERMISSIONS) - set(ROLE_PERMISSIONS)
        assert course_only, (
            "expected at least one purely-course role; if the two sets are "
            "identical the layering has collapsed"
        )
        assert not (course_only & choices), (
            f"course-only roles leaked into ROLE_CHOICES: "
            f"{sorted(course_only & choices)}"
        )

    def test_teaching_assignment_choices_match_course_role_map(self):
        """``TeachingAssignment.ROLE_CHOICES`` mirrors the canonical map."""
        from academic.models.teaching import TeachingAssignment

        assert {s for s, _ in TeachingAssignment.ROLE_CHOICES} == set(
            COURSE_ROLE_PERMISSIONS
        )

    def test_course_role_grants_are_scoped_capabilities(self):
        """Course roles use course-scoped permissions, not tenant ones.

        A per-offering role must not be able to reach a tenant-wide
        authority like managing users or deleting a course outright.
        """
        forbidden = {
            Permission.TENANT_MANAGE, Permission.TENANT_MANAGE_USERS,
            Permission.TENANT_VIEW_USERS, Permission.PLATFORM_MANAGE,
            Permission.PLATFORM_MANAGE_TENANTS, Permission.PLATFORM_VIEW_TENANTS,
            Permission.COURSE_DELETE, Permission.AI_PROVIDERS_MANAGE,
            Permission.FEATURE_FLAGS_MANAGE, Permission.TRANSCRIPT_GENERATE,
            Permission.AUDIT_EXPORT,
            # COURSE_CREATE is a *catalogue* act. Being staff in one course
            # must never let you add rows to the institution's catalogue, and
            # being a course-level instructor gets you COURSE_EDIT (their own
            # course's content) without it.
            Permission.COURSE_CREATE,
        }
        for role, perms in COURSE_ROLE_PERMISSIONS.items():
            overlap = perms & forbidden
            assert not overlap, (
                f"course role '{role}' holds tenant/platform authority "
                f"{sorted(p.value for p in overlap)}"
            )

    def test_assignable_teaching_roles_match_model_limit(self):
        """``limit_choices_to`` and the service helper must agree.

        The field needs a literal list (it is embedded in a migration and a
        callable would not serialize), so the pairing is duplicated on
        purpose — which only works if something checks it.
        """
        from academic.models.teaching import TeachingAssignment
        from academic.services.course_access import assignable_teaching_roles

        # ForeignKey stores limit_choices_to on the *reverse* side, so reading
        # the field attribute itself would silently yield None and make this
        # check pass against nothing.
        field = TeachingAssignment._meta.get_field("user")
        assert set(field.remote_field.limit_choices_to["role__in"]) == set(
            assignable_teaching_roles()
        )

    def test_every_course_role_has_a_route_to_being_granted(self):
        """A role nobody can be given is dead weight in the permission map.

        `instructor` is reachable without a TeachingAssignment row — it is
        implicit on ``CourseOffering.instructor`` — so it is exempted; every
        other entry in COURSE_ROLE_PERMISSIONS must be a choice on the
        assignment model or it grants nothing to nobody.
        """
        from academic.models.teaching import TeachingAssignment

        choosable = {slug for slug, _ in TeachingAssignment.ROLE_CHOICES}
        unreachable = set(COURSE_ROLE_PERMISSIONS) - choosable - {"instructor"}
        assert not unreachable, (
            f"course roles with no assignment path: {sorted(unreachable)}"
        )

    def test_course_roles_are_never_system_role_choices(self):
        """A per-course role must not become an institution-wide one.

        Putting `grader` in CustomUser.ROLE_CHOICES would make a person a
        grader everywhere; and a system slug that is *also* a course slug with
        different rights (course `student` vs system `student`) makes
        "what is their role" unanswerable from the two layers together.
        """
        from accounts.models.custom_user import CustomUser
        from academic.services.course_access import assignable_teaching_roles

        assert "guest" not in assignable_teaching_roles(), (
            "the read-only floor must not be promotable to course staff"
        )
        system_slugs = {slug for slug, _ in CustomUser.ROLE_CHOICES}
        # Five slugs exist in both layers. That is tolerated because in each
        # case the two meanings agree in kind (teaching, assessing, learning,
        # being a guest) — but the set is pinned so a sixth forces someone to
        # decide what "their role" means when the layers answer differently.
        dual_use = system_slugs & set(COURSE_ROLE_PERMISSIONS)
        assert dual_use == {
            "instructor", "student", "examiner", "guest",
            "chief_flight_instructor",
        }, (
            f"dual-layer slugs changed: {sorted(dual_use)} — review whether "
            f"course_access() unions these two definitions sensibly"
        )

    def test_students_may_hold_a_course_role(self):
        """Part I §1.2: a Student institution role is not a Student course role.

        Excluding `student` here would make a student course-instructor
        unrepresentable, which is the case the two layers exist for.
        """
        from academic.services.course_access import assignable_teaching_roles

        assert "student" in assignable_teaching_roles()
        # ...and the read-only floor is still not promotable to staff.
        assert "guest" not in assignable_teaching_roles()

    def test_only_course_wide_roles_reach_every_course(self):
        """Membership must be earned per course, never granted by role class.

        ``instructor`` and ``student`` are absent from
        COURSE_WIDE_SYSTEM_ROLES on purpose: an instructor is staff only in
        the offerings they are assigned to, a student sees only their
        enrollments. Adding either would make ``accessible_course_ids()``
        return None (unrestricted) and undo the entire course-scoping layer.
        """
        from academic.services.course_access import COURSE_WIDE_SYSTEM_ROLES

        assert "instructor" not in COURSE_WIDE_SYSTEM_ROLES
        assert "student" not in COURSE_WIDE_SYSTEM_ROLES
        assert "chief_flight_instructor" not in (
            __import__(
                "academic.services.course_access", fromlist=["STAFF_SYSTEM_ROLES"]
            ).STAFF_SYSTEM_ROLES
        ), (
            "a course-level chief flight instructor is staff in *their* course "
            "only; a system one is a different question, and STAFF_SYSTEM_ROLES "
            "feeds the institution-wide answer"
        )

    def test_only_catalogue_roles_may_create_or_delete_courses(self):
        """The catalogue is owned by admins, not by a course's teachers.

        Pins the three rules the role realignment was asked to encode:

        1. `instructor` authors and rolls over its own courses but neither
           adds to nor removes from the catalogue;
        2. anyone who can create a course can also edit one — "create and
           manage", not create-only, because a course nobody can edit is not
           a usable grant;
        3. deleting is stricter than creating, so every deleter is also a
           creator (the reverse is not required, and `training_coordinator`
           is the live counter-example: it builds courses but does not
           destroy enrolment history).
        """
        for role, perms in ROLE_PERMISSIONS.items():
            if role == "instructor":
                assert Permission.COURSE_CREATE not in perms
                assert Permission.COURSE_DELETE not in perms
                assert Permission.COURSE_EDIT in perms, (
                    "instructors must still manage their course's content"
                )
            if Permission.COURSE_CREATE in perms:
                assert Permission.COURSE_EDIT in perms, (
                    f"'{role}' can create catalogue courses it cannot edit"
                )
            if Permission.COURSE_DELETE in perms:
                assert Permission.COURSE_CREATE in perms, (
                    f"'{role}' can delete courses but not create them — the "
                    f"delete grant should arrive with the create grant"
                )

        # And the platform admin, documented as a superset of institution_admin,
        # really is one *on the catalogue*: it must reach every course
        # authority a tenant admin has, or a system administrator operating
        # inside a tenant finds the course they are administering off-limits
        # (authorize()'s blanket only applies in the `public` schema).
        course_perms = {p for p in Permission if p.value.startswith("course.")}
        assert (ROLE_PERMISSIONS["institution_admin"] & course_perms) <= (
            ROLE_PERMISSIONS["platform_admin"] & course_perms
        ), (
            "platform_admin is documented as a superset of institution_admin on "
            "courses; a course-* permission institution_admin holds is a real "
            "denial for a platform admin working inside that institution"
        )

    def test_permission_values_are_unique_across_both_maps(self):
        """No two enum members share a ``.value`` (a lookup would alias)."""
        seen: dict[str, Permission] = {}
        for perm in Permission:
            assert perm.value not in seen, (
                f"{perm.name} and {seen[perm.value].name} both have value "
                f"'{perm.value}'"
            )
            seen[perm.value] = perm


# ═══════════════════════════════════════════════════════════════════════════
# 3. Migration literals must not drift from code
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture(scope="module")
def migration():
    import importlib

    # Digit-leading module name, so importlib rather than import.
    return importlib.import_module(
        "accounts.migrations.0014_seed_role_catalogue_retire_slugs"
    )


@pytest.fixture(scope="module")
def rename_migration():
    import importlib

    # 0020 renames the ``tenant_admin`` role slug to ``institution_admin``;
    # the effective catalogue after replaying 0014 + 0020 must match the
    # live ROLE_PERMISSIONS/RETIRED_ROLE_MAP.
    return importlib.import_module(
        "accounts.migrations.0020_rename_tenant_admin_to_institution_admin"
    )


def _apply_rename(slug, name, rename):
    """Replay 0020's slug+name rewrite onto a 0014 literal."""
    new_slug, new_name = rename.get(slug, (slug, name))
    return new_slug, new_name


@pytest.fixture(scope="module")
def toe_migration():
    import importlib

    # 0022 seeds the TOE posts (P3 D1) on top of 0014 + 0020.
    return importlib.import_module(
        "accounts.migrations.0022_alter_customuser_role"
    )


def _effective_catalogue(migration, rename_migration, toe_migration=None):
    """0014's ROLE_CATALOGUE after 0020's rename and 0022's TOE seed —
    what a fresh DB actually ends up with after replaying the data
    migrations in order. 0022 upserts by slug, so its entries replace
    same-slug rows (instructor/examiner/student) rather than duplicating.
    """
    ren = rename_migration.ROLE_CATALOGUE_RENAME
    catalogue = {
        slug: (slug, name, scope)
        for slug, name, scope in (
            (*_apply_rename(slug, name, ren), scope)
            for slug, name, scope in migration.ROLE_CATALOGUE
        )
    }
    if toe_migration is not None:
        for slug, name, _description in toe_migration.TOE_ROLE_CATALOGUE:
            catalogue[slug] = (slug, name, "system")
    return list(catalogue.values())


def _effective_retired(migration, rename_migration):
    """0014's RETIRED map after 0020 rewrites its values."""
    slug_rename = rename_migration.ROLE_SLUG_RENAME
    return {
        key: slug_rename.get(value, value)
        for key, value in migration.RETIRED.items()
    }


class TestMigrationLiterals:
    """0014 duplicates ROLE_PERMISSIONS keys and RETIRED_ROLE_MAP on purpose
    (Django's rule: data migrations must not import app code, so the
    migration replays identically years later). Duplication is only safe
    if it is checked.

    0020 then renames ``tenant_admin`` → ``institution_admin``; every
    comparison below uses the *effective* literals (0014 replayed through
    0020's rename), so both migrations' duplication stays honest."""

    def test_retired_literals_match(self, migration, rename_migration):
        assert _effective_retired(migration, rename_migration) == RETIRED_ROLE_MAP

    def test_seeded_system_roles_match_live_roles(self, migration, rename_migration, toe_migration):
        seeded_system = {
            slug for slug, _name, scope in _effective_catalogue(migration, rename_migration, toe_migration)
            if scope == "system"
        }
        assert seeded_system == set(ROLE_PERMISSIONS), (
            f"only in migration: {sorted(seeded_system - set(ROLE_PERMISSIONS))}; "
            f"only in code: {sorted(set(ROLE_PERMISSIONS) - seeded_system)}. "
            f"A role seeded but not defined grants nothing; a role defined "
            f"but not seeded is missing from the admin UI."
        )

    def test_seeded_course_roles_match_course_map(self, migration, rename_migration, toe_migration):
        seeded_course = {
            slug for slug, _name, scope in _effective_catalogue(migration, rename_migration, toe_migration)
            if scope == "course"
        }
        # `instructor`, `student`, `examiner` and
        # `chief_flight_instructor` exist in BOTH layers, so the course-scope
        # seed only needs the purely-course roles.
        assert seeded_course == set(COURSE_ROLE_PERMISSIONS) - set(
            ROLE_PERMISSIONS
        )

    def test_no_duplicate_slugs_in_catalogue(self, migration, rename_migration, toe_migration):
        slugs = [slug for slug, _n, _s in _effective_catalogue(migration, rename_migration, toe_migration)]
        assert len(slugs) == len(set(slugs)), f"duplicate catalogue slug: {slugs}"

    def test_every_seeded_slug_resolves_to_grants(self, migration, rename_migration, toe_migration):
        """A seeded row whose slug matches nothing is dead weight in the UI."""
        for slug, _name, scope in _effective_catalogue(migration, rename_migration, toe_migration):
            table = (
                ROLE_PERMISSIONS if scope == "system"
                else COURSE_ROLE_PERMISSIONS
            )
            assert slug in table, f"seeded '{slug}' (scope={scope}) is undefined"

    def test_scopes_are_valid(self, migration, rename_migration, toe_migration):
        from accounts.models.role import Role

        valid = {Role.SCOPE_SYSTEM, Role.SCOPE_COURSE}
        for slug, _n, scope in _effective_catalogue(migration, rename_migration, toe_migration):
            assert scope in valid, f"'{slug}' has invalid scope '{scope}'"

    def test_rename_map_targets_exist_in_live_code(self, rename_migration):
        """Every slug 0020 renames *to* must be a live role, and every slug it
        renames *from* must be gone from the live matrix (the rename is
        complete, not a second alias)."""
        for old, new in rename_migration.ROLE_SLUG_RENAME.items():
            assert new in ROLE_PERMISSIONS, f"rename target '{new}' is undefined"
            assert old not in ROLE_PERMISSIONS, f"old slug '{old}' still in ROLE_PERMISSIONS"


# ═══════════════════════════════════════════════════════════════════════════
# 4. The Union Rule (Part I §1.1)
# ═══════════════════════════════════════════════════════════════════════════


class TestUnionRule:
    def test_primary_role_alone_is_backward_compatible(self, db):
        """A user with no ``roles`` rows behaves exactly as before."""
        user = _mk_user("instructor")
        assert effective_system_roles(user) == ["instructor"]
        assert has_permission(user, Permission.COURSE_EDIT) is True
        assert has_permission(user, Permission.TENANT_MANAGE) is False

    def test_additional_roles_add_without_subtracting(self, db):
        """Student + Compliance Officer ⇒ both grant sets."""
        from accounts.models.role import Role

        student = _mk_user("student")
        officer, _ = Role.objects.get_or_create(
            slug="compliance_officer",
            defaults={"name": "Compliance Officer", "scope": Role.SCOPE_SYSTEM},
        )
        before = {
            p for p in Permission if has_permission(student, p)
        }
        student.roles.add(officer)
        after = {p for p in Permission if has_permission(student, p)}

        assert before <= after, "union removed a grant"
        assert Permission.AUDIT_EXPORT in after
        assert Permission.GRADEBOOK_VIEW in after
        assert before, "sanity: the student should have had grants to begin with"

    def test_union_does_not_grant_third_role_permissions(self, db):
        """Union is union, not transitive closure through the hierarchy."""
        from accounts.models.role import Role

        user = _mk_user("guest")
        role, _ = Role.objects.get_or_create(
            slug="course_admin",
            defaults={"name": "Course Admin", "scope": Role.SCOPE_SYSTEM},
        )
        user.roles.add(role)
        assert has_permission(user, Permission.COURSE_CREATE) is True
        # course_admin itself does not have these, so neither does the union.
        assert has_permission(user, Permission.TENANT_MANAGE_USERS) is False
        assert has_permission(user, Permission.GRADEBOOK_EDIT) is False
        assert has_permission(user, Permission.PLATFORM_MANAGE) is False

    def test_primary_role_listed_first_and_deduped(self, db):
        """``role`` stays authoritative for display; duplicates collapse."""
        from accounts.models.role import Role

        user = _mk_user("instructor")
        dup, _ = Role.objects.get_or_create(
            slug="instructor",
            defaults={"name": "Instructor", "scope": Role.SCOPE_SYSTEM},
        )
        user.roles.add(dup)
        assert effective_system_roles(user) == ["instructor"]

    def test_retired_primary_resolves_but_extra_roles_do_not_double(self, db):
        """A retired primary plus its replacement as an extra ⇒ one entry."""
        from accounts.models.role import Role

        user = _mk_user("registrar")
        role, _ = Role.objects.get_or_create(
            slug="transcript_officer",
            defaults={"name": "Transcript Officer", "scope": Role.SCOPE_SYSTEM},
        )
        user.roles.add(role)
        assert effective_system_roles(user) == ["transcript_officer"]

    def test_missing_m2m_degrades_to_primary_only(self):
        """A lightweight double without ``roles`` still resolves.

        Fail-closed: a caller can lose grants, never gain them.
        """

        class _Stub:
            role = "instructor"
            is_active = True

        assert effective_system_roles(_Stub()) == ["instructor"]

    def test_inactive_user_denied_regardless_of_union(self, db):
        from accounts.models.role import Role

        user = _mk_user("institution_admin", is_active=False)
        role, _ = Role.objects.get_or_create(
            slug="platform_admin",
            defaults={"name": "System Administrator", "scope": Role.SCOPE_SYSTEM},
        )
        user.roles.add(role)
        assert has_permission(user, Permission.COURSE_DELETE) is False


# ═══════════════════════════════════════════════════════════════════════════
# 5. Course-role scoping (Part I §1.2)
# ═══════════════════════════════════════════════════════════════════════════


class TestCourseRoleScoping:
    def test_no_offering_means_no_course_grants(self, db):
        user = _mk_user("student")
        assert course_role_permissions(user, 0) == set()
        assert course_role_permissions(user, None) == set()
        assert course_role_permissions(None, 1) == set()

    def test_unknown_course_role_grants_nothing(self, db):
        """A TeachingAssignment row with a slug absent from the map is inert."""
        from academic.models.teaching import TeachingAssignment

        slug = "wizard"
        assert slug not in COURSE_ROLE_PERMISSIONS
        user = _mk_user("student")
        offering = _offering_for(db, user)
        row = TeachingAssignment.objects.create(
            offering=offering, user=user, role="grader",
        )
        # Force a slug the map does not know about (bypasses choices).
        TeachingAssignment.objects.filter(pk=row.pk).update(role=slug)
        assert course_role_permissions(user, offering.id) == set()
        assert has_course_permission(
            user, Permission.GRADE_MARK, offering.id
        ) is False

    def test_course_grant_applies_only_in_that_offering(self, db):
        from academic.models.teaching import TeachingAssignment

        user = _mk_user("student")
        first = _offering_for(db, user)
        second = _offering_for(db, user)
        assert first.id != second.id

        TeachingAssignment.objects.create(
            offering=first, user=user, role="grader",
        )
        assert has_course_permission(
            user, Permission.GRADE_MARK, first.id
        ) is True
        assert has_course_permission(
            user, Permission.GRADE_MARK, second.id
        ) is False
        # And it is not an institution-wide grant either.
        assert has_permission(user, Permission.GRADE_MARK) is False

    def test_system_role_still_applies_everywhere(self, db):
        """System Scoping rule: a system role is not narrowed by offering."""
        user = _mk_user("instructor")
        offering = _offering_for(db, user)
        other = _offering_for(db, user)
        for target in (offering, other):
            assert has_course_permission(
                user, Permission.GRADEBOOK_EDIT, target.id
            ) is True

    def test_multiple_course_roles_union_within_one_offering(self, db):
        """One row's role grants its full set, and two offerings' rows do
        not bleed into each other.

        ``TeachingAssignment`` is unique on (offering, user), so a person
        holds at most one course role per offering — the union the
        reference describes is across the course layer and the system
        layer, not across two course rows.
        """
        from academic.models.teaching import TeachingAssignment

        user = _mk_user("student")
        offering = _offering_for(db, user)
        other = _offering_for(db, user)
        TeachingAssignment.objects.create(
            offering=offering, user=user, role="ta",
        )
        granted = course_role_permissions(user, offering.id)
        assert {
            Permission.CONTENT_BUILD, Permission.GRADE_MARK,
            Permission.DISCUSSION_MODERATE,
        } <= granted
        # The other offering has no row, so only the system layer applies
        # there — and a student's system role grants GRADE_MARK nowhere.
        assert course_role_permissions(user, other.id) == set()
        assert has_course_permission(
            user, Permission.GRADE_MARK, other.id
        ) is False

    def test_inactive_user_denied_course_permission(self, db):
        from academic.models.teaching import TeachingAssignment

        user = _mk_user("instructor", is_active=False)
        offering = _offering_for(db, user)
        TeachingAssignment.objects.create(
            offering=offering, user=user, role="grader",
        )
        assert has_course_permission(
            user, Permission.GRADE_MARK, offering.id
        ) is False


# ── helpers ───────────────────────────────────────────────────────────────

_OFFERING_SEQ = iter(range(1, 100_000))


def _offering_for(db, user):
    """Minimal Institution → Term → Course → CourseOffering chain.

    ``academic`` is a tenant app, so the active test schema is already the
    scope — no Tenant row is needed per offering. Section codes come from a
    counter because ``Course`` is unique on (institution, code).
    """
    import datetime

    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    n = next(_OFFERING_SEQ)
    institution, _ = Institution.objects.get_or_create(
        short_name=f"RM{n}", defaults={"name": f"Role Model {n}"},
    )
    session, _ = AcademicSession.objects.get_or_create(
        institution=institution, name="2099",
        defaults={
            "start_date": datetime.date(2099, 1, 1),
            "end_date": datetime.date(2099, 12, 31),
            "is_current": True,
        },
    )
    term, _ = Term.objects.get_or_create(
        session=session, code=f"RM{n}",
        defaults={
            "name": f"Role Model Term {n}",
            "start_date": datetime.date(2099, 9, 1),
            "end_date": datetime.date(2099, 12, 20),
            "registration_open": datetime.date(2099, 8, 1),
            "registration_close": datetime.date(2099, 9, 15),
            "add_deadline": datetime.date(2099, 9, 20),
            "drop_deadline": datetime.date(2099, 9, 25),
            "grade_submission_deadline": datetime.date(2099, 12, 20),
        },
    )
    course = Course.objects.create(
        institution=institution, code=f"RM{n}", title=f"Role Model Course {n}",
        credits=3,
    )
    return CourseOffering.objects.create(
        course=course, term=term, section=f"{(n % 90) + 1:02d}",
        instructor=user, status="open", capacity=30,
    )
