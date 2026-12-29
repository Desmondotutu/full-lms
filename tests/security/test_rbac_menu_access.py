"""RBAC menu/access ruling (28 Dec 2026).

Sidebar items were carelessly exposed to all roles. The ruling:

- admin tools: institution admin + superadmin only;
- Hospitality / Inventory / tool connectors (29 Dec 2026: not part of
  training delivery): superadmin only by default — institution admin
  included in "anyone else" — plus explicitly granted users
  (``hospitality.manage`` / ``inventory.manage`` /
  ``connectors.manage`` via a CustomRole);
- AI provider configuration, budgets, incidents, cost report:
  ``ai.providers.manage`` / ``ai.budget.manage`` / ``ai.audit.view``
  (institution_admin, platform_admin, ai_administrator by default);
- the AI draft desk is whole only for administrators / AI-audit
  holders — an instructor sees (and can submit/approve/publish) only
  their own drafts;
- institution analytics needs ``tenant.view_analytics``; enrolment
  reads are row-scoped; diagnostics are own-record unless audit/admin;
- ``/api/auth/me/`` reports effective permissions so the SPA can
  surface explicitly granted desks.
"""
from __future__ import annotations

import uuid

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


def _user(prefix, role, **extra):
    from accounts.models.custom_user import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _grant(user, *permissions):
    """Explicit grant: admin assigns a CustomRole carrying permissions."""
    from accounts.models.custom_role import (
        CustomRole,
        CustomRolePermission,
        CustomUserRoleAssignment,
    )

    role = CustomRole.objects.create(
        name=f"grant-{uuid.uuid4().hex[:8]}", is_active=True,
    )
    for perm in permissions:
        obj, _ = CustomRolePermission.objects.get_or_create(permission=perm)
        role.permissions.add(obj)
    CustomUserRoleAssignment.objects.create(user=user, role=role)
    return role


@pytest.fixture
def roles(db):
    return {
        role: _user(role.replace("_", "")[:12], role)
        for role in (
            "student", "instructor", "course_admin", "training_coordinator",
            "chief_flight_instructor", "institution_admin", "platform_admin",
            "ai_administrator", "compliance_officer", "quality_manager",
            "accountable_manager", "head_of_training", "auditor", "examiner",
        )
    }


# ── Hospitality / Inventory ──────────────────────────────────────────

class TestHospitalityInventoryAccess:
    URLS = ("/api/hospitality/contacts/", "/api/hospitality/frontdesk/",
            "/api/hospitality/summary/", "/api/inventory/products/",
            "/api/inventory/ledger/", "/api/inventory/reorder-summary/")

    @pytest.mark.parametrize(
        "role", ["student", "instructor", "course_admin",
                 "training_coordinator", "chief_flight_instructor", "examiner",
                 "institution_admin"],
    )
    def test_teaching_and_learner_roles_refused(self, roles, role):
        c = _client(roles[role])
        for url in self.URLS:
            assert c.get(url).status_code == 403, (role, url)

    @pytest.mark.parametrize("role", ["platform_admin"])
    def test_admins_allowed(self, roles, role):
        c = _client(roles[role])
        for url in self.URLS:
            assert c.get(url).status_code == 200, (role, url)

    def test_is_staff_alone_no_longer_opens_the_desks(self, db):
        staff = _user("staffonly", "instructor", is_staff=True)
        c = _client(staff)
        assert c.get("/api/hospitality/contacts/").status_code == 403
        assert c.get("/api/inventory/products/").status_code == 403

    def test_explicit_grant_opens_only_the_granted_desk(self, roles):
        instructor = roles["instructor"]
        _grant(instructor, "hospitality.manage")
        c = _client(instructor)
        assert c.get("/api/hospitality/contacts/").status_code == 200
        assert c.get("/api/inventory/products/").status_code == 403

        _grant(instructor, "inventory.manage")
        assert c.get("/api/inventory/products/").status_code == 200


class TestToolConnectorsAccess:
    def test_superadmin_only_by_default_grant_opens(self, roles):
        for role in ("student", "instructor", "institution_admin"):
            assert _client(roles[role]).get(
                "/api/connectors/").status_code == 403, role
        assert _client(roles["platform_admin"]).get(
            "/api/connectors/").status_code == 200
        _grant(roles["institution_admin"], "connectors.manage")
        assert _client(roles["institution_admin"]).get(
            "/api/connectors/").status_code == 200

    def test_institution_admin_grant_opens_hospitality(self, roles):
        admin = roles["institution_admin"]
        assert _client(admin).get(
            "/api/hospitality/contacts/").status_code == 403
        _grant(admin, "hospitality.manage")
        assert _client(admin).get(
            "/api/hospitality/contacts/").status_code == 200
        assert _client(admin).get(
            "/api/inventory/products/").status_code == 403


# ── AI operations ────────────────────────────────────────────────────

class TestAiOperationsAccess:
    def test_feature_route_writes_need_providers_manage(self, roles):
        from ai.models import AIModel

        model = AIModel.objects.create(
            provider="openai", model_id="gpt-4o", display_name="GPT-4o",
            version="1", capabilities=["tutor"],
            deployment_status="production",
            cost_per_1k_input_tokens="0.01", cost_per_1k_output_tokens="0.03",
        )
        for role in ("student", "instructor", "course_admin",
                     "training_coordinator"):
            r = _client(roles[role]).post(
                "/api/ai/feature-routes/",
                {"feature": "tutor", "model": model.pk, "priority": 1},
                format="json")
            assert r.status_code == 403, role
        for priority, role in enumerate(
                ("institution_admin", "platform_admin", "ai_administrator"),
                start=1):
            r = _client(roles[role]).post(
                "/api/ai/feature-routes/",
                {"feature": "tutor", "model": model.pk, "priority": priority},
                format="json")
            assert r.status_code == 201, (role, r.data)
        # Reads stay authenticated (drawer "Powered by" / model names).
        assert _client(roles["student"]).get(
            "/api/ai/feature-routes/").status_code == 200

    def test_budgets_alerts_cost_report_admin_only(self, roles):
        from ai.models import AIBudget

        budget = AIBudget.objects.create(
            scope="institution", name="Monthly", limit_usd="10.000000")
        read_urls = ("/api/ai/budgets/", f"/api/ai/budgets/{budget.pk}/",
                     f"/api/ai/budgets/{budget.pk}/spend/",
                     "/api/ai/budgets/cost-report/", "/api/ai/budget-alerts/")
        for role in ("student", "instructor", "course_admin"):
            c = _client(roles[role])
            for url in read_urls:
                assert c.get(url).status_code == 403, (role, url)
            r = c.post("/api/ai/budgets/",
                       {"scope": "institution", "name": "Mine",
                        "limit_usd": "1.000000"}, format="json")
            assert r.status_code == 403, role
        for role in ("institution_admin", "platform_admin", "ai_administrator"):
            c = _client(roles[role])
            for url in read_urls:
                assert c.get(url).status_code == 200, (role, url)

    def test_incidents_and_provider_health_admin_only(self, roles):
        from ai.models import AIIncident

        AIIncident.objects.create(feature="tutor", provider="openai",
                                  error="timeout")
        for role in ("student", "instructor", "auditor", "course_admin"):
            c = _client(roles[role])
            assert c.get("/api/ai/incidents/").status_code == 403, role
            assert c.get("/api/ai/incidents/summary/").status_code == 403, role
            assert c.get("/api/ai/provider-health/").status_code == 403, role
        for role in ("institution_admin", "platform_admin", "ai_administrator"):
            c = _client(roles[role])
            assert c.get("/api/ai/incidents/").status_code == 200, role
            assert c.get("/api/ai/incidents/summary/").status_code == 200, role
            assert c.get("/api/ai/provider-health/").status_code == 200, role

    def test_draft_desk_own_only_for_instructor_whole_for_admin(self, roles, db):
        from ai import drafts

        mine = drafts.create_draft(
            kind="assessment", body={"questions": ["Q1"]},
            actor=roles["instructor"])
        theirs = drafts.create_draft(
            kind="assessment", body={"questions": ["Q2"]},
            actor=roles["course_admin"])

        instructor_rows = _client(roles["instructor"]).get("/api/ai/drafts/").data
        ids = {row["id"] for row in instructor_rows}
        assert mine.pk in ids and theirs.pk not in ids

        for role in ("institution_admin", "platform_admin", "ai_administrator"):
            rows = _client(roles[role]).get("/api/ai/drafts/").data
            ids = {row["id"] for row in rows}
            assert {mine.pk, theirs.pk} <= ids, role

        # Instructor self-approval drawer flow still works on own draft.
        c = _client(roles["instructor"])
        assert c.post(f"/api/ai/drafts/{mine.pk}/submit/",
                      {}, format="json").status_code == 200
        assert c.post(f"/api/ai/drafts/{mine.pk}/approve/",
                      {}, format="json").status_code == 200
        assert c.post(f"/api/ai/drafts/{mine.pk}/publish/",
                      {}, format="json").status_code == 200


# ── Me payload / effective permissions ───────────────────────────────

class TestMePermissions:
    def test_me_reports_role_and_granted_permissions(self, roles):
        instructor = roles["instructor"]
        _grant(instructor, "hospitality.manage")
        data = _client(instructor).get("/api/auth/me/").data
        # /me/ may nest the user; accept either shape.
        user = data.get("user", data)
        assert "hospitality.manage" in user["permissions"]
        assert "inventory.manage" not in user["permissions"]
        assert "course.edit" in user["permissions"]

    def test_institution_admin_permissions_exclude_non_training_desks(self, roles):
        data = _client(roles["institution_admin"]).get("/api/auth/me/").data
        user = data.get("user", data)
        # Core institution administration stays.
        for perm in ("tenant.view_analytics", "tenant.manage",
                     "enrollment.manage", "ai.providers.manage",
                     "ai.budget.manage", "ai.audit.view"):
            assert perm in user["permissions"], perm
        # Non-training-delivery desks need a superadmin grant (29 Dec).
        for perm in ("hospitality.manage", "inventory.manage",
                     "connectors.manage"):
            assert perm not in user["permissions"], perm

    def test_student_permissions_exclude_admin_desks(self, roles):
        from core_platform.rbac import effective_permissions

        perms = {p.value for p in effective_permissions(roles["student"])}
        assert not perms & {"hospitality.manage", "inventory.manage",
                            "ai.providers.manage", "ai.budget.manage",
                            "ai.audit.view", "tenant.view_analytics",
                            "enrollment.manage"}


# ── Analytics / diagnostics / enrolments ─────────────────────────────

class TestAnalyticsDiagnosticsEnrollments:
    def test_institution_rollup_needs_tenant_view_analytics(self, roles):
        from academic.models import Institution

        Institution.objects.create(name="Only Institution")
        for role in ("student", "instructor", "course_admin", "examiner"):
            r = _client(roles[role]).get("/api/analytics/", {"kind": "rollup"})
            assert r.status_code == 403, role
        for role in ("institution_admin", "platform_admin",
                     "accountable_manager", "head_of_training",
                     "quality_manager", "compliance_officer"):
            r = _client(roles[role]).get("/api/analytics/", {"kind": "rollup"})
            assert r.status_code == 200, (role, r.data)

    def test_cohort_analytics_admin_only(self, roles):
        for role in ("student", "instructor"):
            assert _client(roles[role]).get(
                "/api/analytics/cohorts/").status_code == 403, role
        assert _client(roles["institution_admin"]).get(
            "/api/analytics/cohorts/").status_code == 200

    def test_diagnostics_scoped_to_own_unless_audit(self, roles):
        from language.models import SkillProfile

        mine = SkillProfile.objects.create(student=roles["student"])
        SkillProfile.objects.create(student=roles["instructor"])

        student_rows = _client(roles["student"]).get(
            "/api/diagnostics/profiles/").data
        rows = student_rows.get("results", student_rows)
        assert [r["id"] for r in rows] == [mine.pk]

        instructor_rows = _client(roles["instructor"]).get(
            "/api/diagnostics/profiles/").data
        rows = instructor_rows.get("results", instructor_rows)
        assert mine.pk not in {r["id"] for r in rows}

        for role in ("institution_admin", "compliance_officer", "auditor"):
            data = _client(roles[role]).get("/api/diagnostics/profiles/").data
            rows = data.get("results", data)
            assert mine.pk in {r["id"] for r in rows}, role

    def test_enrolment_list_scoped_student_own_admin_all(self, roles, db):
        from datetime import date

        from academic.models import (
            AcademicSession, Course, CourseOffering, Enrollment, Institution,
            Term,
        )

        institution = Institution.objects.create(name="Enrol Institution")
        course = Course.objects.create(
            code="RBAC101", title="RBAC", institution=institution, credits=3)
        session = AcademicSession.objects.create(
            institution=institution, name="AY", code="AYRBAC",
            start_date=date(2026, 9, 1), end_date=date(2027, 8, 31))
        term = Term.objects.create(
            session=session, name="Autumn", code="ARBAC",
            start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
            registration_open=date(2026, 6, 1),
            registration_close=date(2026, 9, 15),
            add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
            grade_submission_deadline=date(2026, 12, 20))
        offering = CourseOffering.objects.create(
            course=course, term=term, section="01", status="open",
            instructor=roles["instructor"])
        mine = Enrollment.objects.create(
            student=roles["student"], course_offering=offering,
            status="active")
        other_student = _user("otherstudent", "student")
        theirs = Enrollment.objects.create(
            student=other_student, course_offering=offering, status="active")

        def ids_for(role):
            data = _client(roles[role]).get("/api/enrollments/").data
            rows = data.get("results", data)
            return {r["id"] for r in rows}

        assert ids_for("student") == {mine.pk}
        # Instructor sees the roster of offerings they teach.
        assert {mine.pk, theirs.pk} <= ids_for("instructor")
        assert {mine.pk, theirs.pk} <= ids_for("institution_admin")
        # A learner cannot manage enrolments.
        r = _client(roles["student"]).post(
            "/api/enrollments/",
            {"student": other_student.pk, "course_offering": offering.pk},
            format="json")
        assert r.status_code == 403


# ── Learner enrolment scoping (29 Dec 2026) ──────────────────────────

class TestLearnerEnrolmentScoping:
    """A student holding a TA TeachingAssignment saw that offering's
    whole enrolment roster. Learner system roles see own records only;
    roster visibility needs a staff system role or enrollment.manage."""

    @pytest.fixture
    def world(self, roles, db):
        from datetime import date

        from academic.models import (
            AcademicSession, Course, CourseOffering, Enrollment, Institution,
            TeachingAssignment, Term,
        )

        institution = Institution.objects.create(name="Scope Institution")
        course = Course.objects.create(
            code="SCOPE101", title="Scope", institution=institution, credits=3)
        session = AcademicSession.objects.create(
            institution=institution, name="AY", code="AYSCOPE",
            start_date=date(2026, 9, 1), end_date=date(2027, 8, 31))
        term = Term.objects.create(
            session=session, name="Autumn", code="ASCOPE",
            start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
            registration_open=date(2026, 6, 1),
            registration_close=date(2026, 9, 15),
            add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
            grade_submission_deadline=date(2026, 12, 20))
        offering = CourseOffering.objects.create(
            course=course, term=term, section="01", status="open",
            instructor=roles["instructor"])
        mine = Enrollment.objects.create(
            student=roles["student"], course_offering=offering,
            status="active")
        other_student = _user("scopeother", "student")
        theirs = Enrollment.objects.create(
            student=other_student, course_offering=offering, status="active")
        # The defect setup: the learner is TA on the same offering.
        TeachingAssignment.objects.create(
            offering=offering, user=roles["student"], role="ta")
        # Instructor keeps roster via a teaching assignment.
        TeachingAssignment.objects.create(
            offering=offering, user=roles["instructor"], role="grader")
        return {"offering": offering, "mine": mine, "theirs": theirs,
                "other_student": other_student}

    def _ids(self, user):
        data = _client(user).get("/api/enrollments/").data
        rows = data.get("results", data)
        return {r["id"] for r in rows}

    def test_learner_with_ta_assignment_sees_own_only(self, roles, world):
        assert self._ids(roles["student"]) == {world["mine"].pk}

    def test_learner_with_ta_assignment_detail_hidden(self, roles, world):
        c = _client(roles["student"])
        assert c.get(f"/api/enrollments/{world['mine'].pk}/").status_code == 200
        assert c.get(
            f"/api/enrollments/{world['theirs'].pk}/").status_code == 404

    def test_instructor_with_assignment_keeps_roster(self, roles, world):
        assert {world["mine"].pk, world["theirs"].pk} <= self._ids(
            roles["instructor"])

    def test_enrollment_manage_grant_sees_all(self, roles, world):
        _grant(roles["student"], "enrollment.manage")
        assert {world["mine"].pk, world["theirs"].pk} <= self._ids(
            roles["student"])
