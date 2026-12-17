"""
Content delivery tests — conditional availability + progress tracking.

Blackboard Learn parity Phase A (docs/compare/blackboard-gap-analysis.md,
matrix rows #16, #19, #21, #37, #48, #49):

- Date release windows (release_at / hide_at) on modules and items
- Conditional rules: sequence, performance, user
- Staff bypass; learner lock reasons inline in my_courses
- Progress tracking: mark started/completed, course summary
- Instructor progress matrix
- Content title search
"""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

PROGRESS_URL = "/api/content-progress/"
RULES_URL = "/api/availability-rules/"
REPORT_URL = "/api/progress-reports/offering/"


# ── Fixtures & helpers ───────────────────────────────────────────────────────


def _user(email_prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{email_prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", email_prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def instructor(db):
    return _user("cdinstructor", "instructor")


@pytest.fixture
def institution_admin(db):
    return _user("cdadmin", "institution_admin", is_staff=True)


@pytest.fixture
def student(db):
    return _user("cdstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("cdother", "student")


@pytest.fixture
def setup(db, instructor, student, other_student):
    """Offering + enrollment + published module with three items."""
    from academic.models.course import ContentItem, Course, CourseModule, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"CD Inst {suffix}", short_name=f"CD{suffix}")
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=__import__("datetime").date(2026, 1, 1),
        end_date=__import__("datetime").date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"FA{suffix}",
        start_date=__import__("datetime").date(2026, 9, 1),
        end_date=__import__("datetime").date(2026, 12, 20),
        registration_open=__import__("datetime").date(2026, 8, 1),
        registration_close=__import__("datetime").date(2026, 9, 15),
        add_deadline=__import__("datetime").date(2026, 9, 10),
        drop_deadline=__import__("datetime").date(2026, 9, 20),
        grade_submission_deadline=__import__("datetime").date(2026, 12, 20),
    )
    course = Course.objects.create(
        code=f"CD{suffix}",
        title="Content Delivery 101",
        institution=inst,
        credits=3,
    )
    off = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )
    Enrollment.objects.create(
        student=student,
        course_offering=off,
        status="active",
        enrollment_source="test",
    )
    mod = CourseModule.objects.create(
        course=course,
        title="Module 1",
        order=1,
        is_published=True,
    )
    item_a = ContentItem.objects.create(
        module=mod,
        title="Intro Reading",
        content_type="rich_text",
        order=1,
        is_published=True,
        body="Welcome",
    )
    item_b = ContentItem.objects.create(
        module=mod,
        title="Advanced Topic",
        content_type="rich_text",
        order=2,
        is_published=True,
        body="Deep dive",
    )
    return {
        "institution": inst,
        "term": term,
        "course": course,
        "offering": off,
        "module": mod,
        "item_a": item_a,
        "item_b": item_b,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Date release windows ─────────────────────────────────────────────────────


class TestDateWindows:
    def test_future_release_hides_item_from_student(self, setup, student):
        setup["item_a"].release_at = timezone.now() + timedelta(days=2)
        setup["item_a"].save()
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        locked = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert locked["locked"] is True
        assert "Not available yet" in locked["lock_reason"]

    def test_past_hide_at_hides_item(self, setup, student):
        setup["item_a"].hide_at = timezone.now() - timedelta(hours=1)
        setup["item_a"].save()
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        locked = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert locked["locked"] is True
        assert "No longer available" in locked["lock_reason"]

    def test_staff_sees_item_outside_window(self, setup, instructor):
        setup["item_a"].release_at = timezone.now() + timedelta(days=2)
        setup["item_a"].save()
        result = cds_visible(setup, instructor)
        items = result["modules"][0]["content_items"]
        unlocked = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert unlocked["locked"] is False

    def test_unpublished_item_locked_for_students(self, setup, student):
        setup["item_a"].is_published = False
        setup["item_a"].save()
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        locked = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert locked["locked"] is True

    def test_module_window_hides_whole_module(self, setup, student):
        from academic.services.content_delivery_service import module_state

        setup["module"].release_at = timezone.now() + timedelta(days=1)
        setup["module"].save()
        result = cds_visible(setup, student)
        assert result["modules"] == []
        # module_state reports the reason
        enrollment = _enrollment(setup, student)
        state = module_state(setup["module"], student, enrollment)
        assert not state.available
        assert state.reasons


# ── Conditional rules ────────────────────────────────────────────────────────


class TestConditionalRules:
    def test_sequence_rule_unlocks_after_prereq_completed(self, setup, student):
        from academic.models.content_delivery import ContentProgress
        from academic.services import content_delivery_service as cds

        rule = ContentAvailabilityRule_model(
            content_item=setup["item_b"],
            rule_type="sequence",
            params={"prerequisite_item_id": setup["item_a"].id},
        )
        rule.full_clean()
        rule.save()

        enrollment = _enrollment(setup, student)
        # Not completed → locked
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        locked = [i for i in items if i["id"] == setup["item_b"].id][0]
        assert locked["locked"] is True

        # Mark prereq completed → unlocked
        cds.mark_completed(item=setup["item_a"], user=student)
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        unlocked = [i for i in items if i["id"] == setup["item_b"].id][0]
        assert unlocked["locked"] is False
        assert ContentProgress.objects.filter(
            enrollment=enrollment,
            content_item=setup["item_a"],
            completed_at__isnull=False,
        ).exists()

    def test_performance_rule_min_score(self, setup, student, instructor):
        from academic.models.content_delivery import ContentAvailabilityRule as M
        from academic.models.gradebook import AssessmentComponent, ScoreEntry

        comp = AssessmentComponent.objects.create(
            course_offering=setup["offering"],
            name="Quiz 1",
            max_score=Decimal("10"),
            weight=Decimal("20"),
        )
        rule = M(
            content_item=setup["item_b"],
            rule_type="performance",
            params={"component": "Quiz 1", "min_score": 7},
        )
        rule.full_clean()
        rule.save()

        # No score yet → locked
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        locked = [i for i in items if i["id"] == setup["item_b"].id][0]
        assert locked["locked"] is True
        assert "score" in locked["lock_reason"].lower()

        # Low score → still locked
        ScoreEntry.objects.create(
            student=student,
            component=comp,
            earned_score=Decimal("5"),
            status="graded",
        )
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        locked = [i for i in items if i["id"] == setup["item_b"].id][0]
        assert locked["locked"] is True

        # Score ≥ min → unlocked
        entry = ScoreEntry.objects.get(student=student, component=comp)
        entry.earned_score = Decimal("8")
        entry.save()
        result = cds_visible(setup, student)
        items = result["modules"][0]["content_items"]
        unlocked = [i for i in items if i["id"] == setup["item_b"].id][0]
        assert unlocked["locked"] is False

    def test_user_rule_releases_only_to_listed_users(self, setup, student, other_student):
        from academic.models.content_delivery import ContentAvailabilityRule as M
        from academic.models.enrollment import Enrollment

        Enrollment.objects.create(
            student=other_student,
            course_offering=setup["offering"],
            status="active",
            enrollment_source="test",
        )
        M.objects.create(
            content_item=setup["item_a"],
            rule_type="user",
            params={"user_ids": [student.id]},
        )
        ok = cds_visible(setup, student)
        items = ok["modules"][0]["content_items"]
        a = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert a["locked"] is False

        denied = cds_visible(setup, other_student)
        items = denied["modules"][0]["content_items"]
        a2 = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert a2["locked"] is True

    def test_group_rule_releases_to_members_only(self, setup, student, other_student):
        """Phase C activation: group rules now evaluate real group membership."""
        from academic.models.content_delivery import ContentAvailabilityRule as M
        from academic.models.course_groups import CourseGroup, GroupMembership, GroupSet
        from academic.models.enrollment import Enrollment

        Enrollment.objects.create(
            student=other_student,
            course_offering=setup["offering"],
            status="active",
            enrollment_source="test",
        )
        group_set = GroupSet.objects.create(
            offering=setup["offering"],
            name="Teams",
            enroll_type="manual",
        )
        group = CourseGroup.objects.create(group_set=group_set, name="Team A")
        student_enrollment = Enrollment.objects.get(
            student=student,
            course_offering=setup["offering"],
        )
        GroupMembership.objects.create(group=group, enrollment=student_enrollment)

        M.objects.create(
            content_item=setup["item_a"],
            rule_type="group",
            params={"group_ids": [group.id]},
        )
        # Member → unlocked
        ok = cds_visible(setup, student)
        items = ok["modules"][0]["content_items"]
        a = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert a["locked"] is False
        # Non-member → locked
        denied = cds_visible(setup, other_student)
        items = denied["modules"][0]["content_items"]
        a2 = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert a2["locked"] is True

    def test_rule_validation_rejects_bad_params(self, setup, instructor):
        c = _client(instructor)
        r = c.post(
            RULES_URL,
            {
                "content_item": setup["item_b"].id,
                "rule_type": "performance",
                "params": {},
            },
            format="json",
        )
        assert r.status_code == 400

    def test_rule_crud_by_instructor(self, setup, instructor, institution_admin):
        c = _client(instructor)
        r = c.post(
            RULES_URL,
            {
                "content_item": setup["item_a"].id,
                "rule_type": "date",
                "params": {"release_at": "2099-01-01T00:00:00Z"},
                "description": "Releases next century",
            },
            format="json",
        )
        assert r.status_code == 201, r.data
        rule_id = r.data["id"]

        # List scoped: another instructor without access sees nothing
        stranger = _user("cdstranger", "instructor")
        r2 = _client(stranger).get(RULES_URL)
        ids = (
            [x["id"] for x in r2.data["results"] if x["id"] == rule_id]
            if isinstance(r2.data, dict) and "results" in r2.data
            else [x["id"] for x in r2.data if x["id"] == rule_id]
        )
        assert ids == []

        # Delete by owner
        r3 = _client(instructor).delete(f"{RULES_URL}{rule_id}/")
        assert r3.status_code == 204


# ── Learner view / my_courses integration ────────────────────────────────────


class TestLearnerView:
    def test_my_courses_returns_availability_annotations(self, setup, student):
        from academic.models.content_delivery import ContentAvailabilityRule as M

        M.objects.create(
            content_item=setup["item_b"],
            rule_type="sequence",
            params={"prerequisite_item_id": setup["item_a"].id},
        )
        c = _client(student)
        r = c.get("/api/student/my_courses/")
        assert r.status_code == 200
        courses = r.data["enrolled_courses"]
        assert len(courses) == 1
        items = courses[0]["modules"][0]["content_items"]
        b = [i for i in items if i["id"] == setup["item_b"].id][0]
        assert b["locked"] is True
        assert b["progress_status"] == "not_started"
        a = [i for i in items if i["id"] == setup["item_a"].id][0]
        assert a["locked"] is False

    def test_non_enrolled_user_sees_no_modules(self, setup, other_student):
        result = cds_visible(setup, other_student)
        assert result["modules"] == []
        assert result["is_staff"] is False


# ── Progress tracking API ────────────────────────────────────────────────────


class TestProgressTracking:
    def test_mark_started_then_completed(self, setup, student):
        c = _client(student)
        r1 = c.post(f"{PROGRESS_URL}{setup['item_a'].id}/mark-started/")
        assert r1.status_code == 200
        assert r1.data["status"] == "started"
        r2 = c.post(f"{PROGRESS_URL}{setup['item_a'].id}/mark-completed/")
        assert r2.status_code == 200
        assert r2.data["status"] == "completed"
        assert r2.data["started_at"] is not None

    def test_unenrolled_user_cannot_track(self, setup, other_student):
        c = _client(other_student)
        r = c.post(f"{PROGRESS_URL}{setup['item_a'].id}/mark-started/")
        assert r.status_code == 400

    def test_course_summary(self, setup, student):
        c = _client(student)
        c.post(f"{PROGRESS_URL}{setup['item_a'].id}/mark-completed/")
        r = c.get(f"{PROGRESS_URL}course/{setup['course'].id}/")
        assert r.status_code == 200
        statuses = {i["content_item_id"]: i["status"] for i in r.data["items"]}
        assert statuses[setup["item_a"].id] == "completed"
        assert setup["item_b"].id not in statuses  # untouched items are absent

    def test_course_summary_requires_enrollment(self, setup, other_student):
        c = _client(other_student)
        r = c.get(f"{PROGRESS_URL}course/{setup['course'].id}/")
        assert r.status_code == 403


# ── Instructor progress matrix ───────────────────────────────────────────────


class TestProgressMatrix:
    def test_matrix_shows_all_students_and_items(self, setup, student, other_student):
        from academic.models.enrollment import Enrollment
        from academic.services import content_delivery_service as cds

        Enrollment.objects.create(
            student=other_student,
            course_offering=setup["offering"],
            status="active",
            enrollment_source="test",
        )
        cds.mark_completed(item=setup["item_a"], user=student)

        c = _client(setup["offering"].instructor)
        r = c.get(REPORT_URL, {"offering_id": setup["offering"].id})
        assert r.status_code == 200
        assert len(r.data["rows"]) == 2
        row_for_student = [
            row for row in r.data["rows"] if row["student_name"] == student.get_full_name()
        ][0]
        assert row_for_student["cells"] == ["completed", "not_started"]
        assert r.data["items"][0]["title"] == "Intro Reading"

    def test_matrix_denied_to_non_staff(self, setup, student):
        c = _client(student)
        r = c.get(REPORT_URL, {"offering_id": setup["offering"].id})
        assert r.status_code == 403

    def test_matrix_requires_offering_id(self, setup, instructor):
        c = _client(instructor)
        r = c.get(REPORT_URL)
        assert r.status_code == 400


# ── Content title search ─────────────────────────────────────────────────────


class TestContentSearch:
    def test_search_filters_by_title(self, setup, instructor):
        c = _client(instructor)
        r = c.get("/api/content-items/", {"search": "Advanced"})
        assert r.status_code == 200
        results = r.data["results"] if isinstance(r.data, dict) and "results" in r.data else r.data
        titles = [x["title"] for x in results]
        assert "Advanced Topic" in titles
        assert "Intro Reading" not in titles

    def test_search_no_match(self, setup, instructor):
        c = _client(instructor)
        r = c.get("/api/content-items/", {"search": "zzz-not-there"})
        results = r.data["results"] if isinstance(r.data, dict) and "results" in r.data else r.data
        assert len(results) == 0


# ── Helpers used above ───────────────────────────────────────────────────────


def cds_visible(setup, user):
    from academic.services.content_delivery_service import visible_content_for_user

    return visible_content_for_user(setup["course"], user)


def _enrollment(setup, student):
    from academic.models.enrollment import Enrollment

    return Enrollment.objects.get(
        student=student,
        course_offering=setup["offering"],
    )


def ContentAvailabilityRule_model(**kwargs):
    from academic.models.content_delivery import ContentAvailabilityRule

    return ContentAvailabilityRule(**kwargs)


# ── Offering 'complete' state ────────────────────────────────────────────────


class TestCompleteStatus:
    def test_complete_offering_hidden_from_my_courses(self, setup, student):
        setup["offering"].status = "complete"
        setup["offering"].save()
        c = _client(student)
        r = c.get("/api/student/my_courses/")
        assert r.data["enrolled_courses"] == []

    def test_complete_status_accepts_value(self, setup):
        setup["offering"].status = "complete"
        setup["offering"].full_clean()
        setup["offering"].save()
        setup["offering"].refresh_from_db()
        assert setup["offering"].status == "complete"


# ── Sprint 27: certificate-gated + regulatory release rules ──────────────────
# Blackboard mapping High rows #15 (regulatory access restrictions) and
# #16 (certificate-gated content) — release conditions Blackboard cannot
# express at all.


def _issue_certificate(setup, enrollment, *, number="AV-2026-0001", revoked_at=None):
    from aviation.certificate_models import Certificate, CertificateRun

    run = CertificateRun.objects.create(enrollment=enrollment, institution=setup["institution"])
    return Certificate.objects.create(
        run=run,
        certificate_number=number,
        verification_code=uuid.uuid4().hex,
        revoked_at=revoked_at,
    )


def _medical(pilot, *, days_valid=365):
    import datetime as _dt

    from aviation.licensing_models import MedicalCertificate

    today = _dt.date.today()
    return MedicalCertificate.objects.create(
        pilot=pilot,
        certificate_number=f"MED-{uuid.uuid4().hex[:8]}",
        medical_class="class2",
        issued_on=today - _dt.timedelta(days=30),
        expires_on=today + _dt.timedelta(days=days_valid),
        authority="EASA",
    )


def _rule_for(setup, rule_type, params, item=None):
    rule = ContentAvailabilityRule_model(
        content_item=item or setup["item_b"],
        rule_type=rule_type,
        params=params,
    )
    rule.full_clean()
    rule.save()
    return rule


def _item_state(setup, user, item):
    from academic.services.content_delivery_service import item_state

    return item_state(item, user, _enrollment(setup, user))


def _why(state) -> str:
    """All lock reasons as one string, for substring assertions."""
    return " ".join(state.reasons)


class TestCertificateGatedContent:
    def test_without_the_certificate_the_item_is_locked(self, setup, student):
        _rule_for(setup, "certificate", {"course_code": setup["course"].code})
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is False
        assert setup["course"].code in _why(state)

    def test_holding_the_certificate_unlocks(self, setup, student):
        _rule_for(setup, "certificate", {"course_code": setup["course"].code})
        _issue_certificate(setup, _enrollment(setup, student))
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is True

    def test_revoked_certificate_locks_again(self, setup, student):
        _rule_for(setup, "certificate", {"course_code": setup["course"].code})
        certificate = _issue_certificate(setup, _enrollment(setup, student))
        certificate.revoked_at = timezone.now()
        certificate.save(update_fields=["revoked_at"])
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is False

    def test_a_different_certificate_number_does_not_count(self, setup, student):
        _rule_for(setup, "certificate", {"certificate_number": "AV-2026-9999"})
        _issue_certificate(setup, _enrollment(setup, student), number="AV-2026-0001")
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is False

    def test_staff_bypass_the_gate(self, setup, instructor):
        _rule_for(setup, "certificate", {"course_code": setup["course"].code})
        from academic.services.content_delivery_service import item_state

        state = item_state(setup["item_b"], instructor, None)
        assert state.available is True

    def test_rule_without_a_target_is_refused(self, setup, instructor):
        response = _client(instructor).post(
            RULES_URL,
            {
                "content_item": setup["item_b"].id,
                "rule_type": "certificate",
                "params": {},
            },
            format="json",
        )
        assert response.status_code == 400
        assert "certificate_number" in str(response.data)


class TestRegulatoryAccessRestriction:
    def test_no_medical_locks_with_a_clear_reason(self, setup, student):
        _rule_for(setup, "regulatory", {"credential": "medical"})
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is False
        assert "Requires a current medical certificate" in _why(state)

    def test_a_valid_medical_unlocks(self, setup, student):
        _rule_for(setup, "regulatory", {"credential": "medical"})
        _medical(student, days_valid=365)
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is True

    def test_an_expired_medical_says_so(self, setup, student):
        _rule_for(setup, "regulatory", {"credential": "medical"})
        _medical(student, days_valid=-5)
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is False
        assert "expired" in _why(state)

    def test_margin_requires_valid_days_left(self, setup, student):
        _rule_for(setup, "regulatory", {"credential": "medical", "require_days_valid": 30})
        _medical(student, days_valid=10)  # valid, but inside the margin
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is False
        assert "30 valid days" in _why(state)

    def test_margin_accepts_a_fresh_medical(self, setup, student):
        _rule_for(setup, "regulatory", {"credential": "medical", "require_days_valid": 30})
        _medical(student, days_valid=120)
        state = _item_state(setup, student, setup["item_b"])
        assert state.available is True

    def test_custom_reason_overrides_the_default(self, setup, student):
        _rule_for(
            setup,
            "regulatory",
            {"credential": "medical", "reason": "Ops manual §4: medical required for this module."},
        )
        state = _item_state(setup, student, setup["item_b"])
        assert "Ops manual §4" in _why(state)

    def test_unknown_credential_is_refused(self, setup, instructor):
        response = _client(instructor).post(
            RULES_URL,
            {
                "content_item": setup["item_b"].id,
                "rule_type": "regulatory",
                "params": {"credential": "telepathy"},
            },
            format="json",
        )
        assert response.status_code == 400
        assert "credential" in str(response.data)

    def test_unauthenticated_evaluation_fails_closed(self, setup, student):
        _rule_for(setup, "regulatory", {"credential": "medical"})
        from django.contrib.auth.models import AnonymousUser

        from academic.services.content_delivery_service import item_state

        state = item_state(setup["item_b"], AnonymousUser(), None)
        assert state.available is False
