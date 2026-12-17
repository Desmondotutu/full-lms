"""
Phase C tests — course groups + group assignments + self-enrollment codes.

Blackboard parity Phase C (docs/compare/blackboard-gap-analysis.md):
- Rows #43–45: group sets (manual / random / self-enrollment), reuse (copy)
- Row #33/#46: group grades with individual overrides
- Row #47: single-set membership / max-size exceptions
- Row #12: self-enrollment with access codes
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

GROUPS_URL = "/api/group-sets/"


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
def instructor(db):
    return _user("grpcinstructor", "instructor")


@pytest.fixture
def students(db):
    return [_user(f"grpcstudent{i}", "student") for i in range(4)]


@pytest.fixture
def setup(db, instructor, students):
    """Offering with 4 enrolled students, no groups."""
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"Grp Inst {suffix}",
        short_name=f"GI{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"GR{suffix}",
        start_date=date(2026, 9, 1),
        end_date=date(2027, 12, 20),
        registration_open=date(2026, 8, 1),
        registration_close=date(2027, 9, 15),
        add_deadline=date(2027, 9, 10),
        drop_deadline=date(2027, 9, 20),
        grade_submission_deadline=date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"GRP{suffix}",
        title="Groups 101",
        institution=inst,
        credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )
    enrollments = [
        Enrollment.objects.create(
            student=s,
            course_offering=offering,
            status="active",
            enrollment_source="test",
        )
        for s in students
    ]
    return {
        "institution": inst,
        "term": term,
        "course": course,
        "offering": offering,
        "enrollments": enrollments,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Set lifecycle ────────────────────────────────────────────────────────────


class TestSetLifecycle:
    def test_instructor_creates_set(self, setup, instructor):
        c = _client(instructor)
        r = c.post(
            GROUPS_URL,
            {
                "offering": setup["offering"].id,
                "name": "Project teams",
                "enroll_type": "manual",
            },
            format="json",
        )
        assert r.status_code == 201, r.data
        assert r.data["enroll_type"] == "manual"

    def test_student_cannot_create_set(self, setup, students):
        c = _client(students[0])
        r = c.post(
            GROUPS_URL,
            {
                "offering": setup["offering"].id,
                "name": "Sneaky set",
            },
            format="json",
        )
        assert r.status_code == 403

    def test_copy_set_reuses_groups_not_members(self, setup, instructor):
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Lab pairs",
            enroll_type="manual",
            actor=instructor,
        )
        group = group_service.add_group(
            group_set=group_set,
            name="Pair A",
            actor=instructor,
        )
        group_service.assign_members(
            group=group,
            enrollments=setup["enrollments"][:2],
            actor=instructor,
        )

        c = _client(instructor)
        r = c.post(f"{GROUPS_URL}{group_set.id}/copy/", {"name": "Lab pairs 2"}, format="json")
        assert r.status_code == 201, r.data
        assert [g["name"] for g in r.data["groups"]] == ["Pair A"]
        assert all(g["member_count"] == 0 for g in r.data["groups"])  # members not copied


# ── Membership ───────────────────────────────────────────────────────────────


class TestMembership:
    def test_manual_assign_and_single_set_rule(self, setup, instructor):
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Set X",
            actor=instructor,
        )
        g1 = group_service.add_group(group_set=group_set, name="G1", actor=instructor)
        g2 = group_service.add_group(group_set=group_set, name="G2", actor=instructor)
        enrollment = setup["enrollments"][0]

        group_service.assign_members(
            group=g1,
            enrollments=[enrollment],
            actor=instructor,
        )
        with pytest.raises(ValidationError) as excinfo:
            group_service.assign_members(
                group=g2,
                enrollments=[enrollment],
                actor=instructor,
            )
        assert "already in a group" in str(excinfo.value)

    def test_random_distribution_covers_all_ungrouped(self, setup, instructor):
        from academic.models import GroupMembership
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Random set",
            actor=instructor,
        )
        c = _client(instructor)
        r = c.post(f"{GROUPS_URL}{group_set.id}/distribute/", {"group_count": 2}, format="json")
        assert r.status_code == 201, r.data
        assert len(r.data) == 2
        total = GroupMembership.objects.filter(
            group__group_set=group_set,
        ).count()
        assert total == 4  # everyone got a group

    def test_max_group_size_enforced(self, setup, instructor):
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Small groups",
            max_group_size=1,
            actor=instructor,
        )
        group = group_service.add_group(group_set=group_set, name="Solo", actor=instructor)
        group_service.assign_members(
            group=group,
            enrollments=[setup["enrollments"][0]],
            actor=instructor,
        )
        with pytest.raises(ValidationError) as excinfo:
            group_service.assign_members(
                group=group,
                enrollments=[setup["enrollments"][1]],
                actor=instructor,
            )
        assert "full" in str(excinfo.value)

    def test_self_join_window_and_rules(self, setup, instructor, students):
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Pick yours",
            enroll_type="self_enrollment",
            self_enroll_from=timezone.now() - timedelta(days=1),
            self_enroll_until=timezone.now() + timedelta(days=1),
            actor=instructor,
        )
        g1 = group_service.add_group(group_set=group_set, name="Team A", actor=instructor)
        g2 = group_service.add_group(group_set=group_set, name="Team B", actor=instructor)

        c = _client(students[0])
        r = c.post(f"{GROUPS_URL}{group_set.id}/join/", {"group_id": g1.id}, format="json")
        assert r.status_code == 200
        # second join in same set rejected
        r = c.post(f"{GROUPS_URL}{group_set.id}/join/", {"group_id": g2.id}, format="json")
        assert r.status_code == 400

        # my_group reflects membership
        r = c.get(f"{GROUPS_URL}{group_set.id}/my_group/")
        assert r.status_code == 200
        assert r.data["group"]["name"] == "Team A"

        # leave
        r = c.post(f"{GROUPS_URL}{group_set.id}/leave/")
        assert r.status_code == 200
        r = c.get(f"{GROUPS_URL}{group_set.id}/my_group/")
        assert r.data["group"] is None

    def test_self_join_blocked_for_manual_set(self, setup, instructor, students):
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Manual only",
            actor=instructor,
        )
        g1 = group_service.add_group(group_set=group_set, name="G", actor=instructor)
        c = _client(students[0])
        r = c.post(f"{GROUPS_URL}{group_set.id}/join/", {"group_id": g1.id}, format="json")
        assert r.status_code == 400

    def test_self_join_closed_window(self, setup, instructor, students):
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Closed window",
            enroll_type="self_enrollment",
            self_enroll_until=timezone.now() - timedelta(hours=1),
            actor=instructor,
        )
        g1 = group_service.add_group(group_set=group_set, name="G", actor=instructor)
        c = _client(students[0])
        r = c.post(f"{GROUPS_URL}{group_set.id}/join/", {"group_id": g1.id}, format="json")
        assert r.status_code == 400


# ── Group grading ────────────────────────────────────────────────────────────


class TestGroupGrading:
    def test_apply_group_grade_with_overrides(self, setup, instructor):
        from academic.models.gradebook import AssessmentComponent, ScoreEntry
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="Graded set",
            actor=instructor,
        )
        group = group_service.add_group(group_set=group_set, name="Team 1", actor=instructor)
        group_service.assign_members(
            group=group,
            enrollments=setup["enrollments"][:3],
            actor=instructor,
        )
        component = AssessmentComponent.objects.create(
            course_offering=setup["offering"],
            name="Group Project",
            max_score=Decimal("20"),
            weight=Decimal("20"),
        )
        written = group_service.apply_group_grade(
            group=group,
            component=component,
            score=Decimal("18"),
            overrides={
                setup["enrollments"][1].id: {"earned_score": Decimal("15")},
                setup["enrollments"][2].id: {"status": "excused"},
            },
            actor=instructor,
        )
        assert len(written) == 3
        entries = {e.student_id: e for e in ScoreEntry.objects.filter(component=component)}
        assert entries[setup["enrollments"][0].student_id].earned_score == Decimal("18.00")
        assert entries[setup["enrollments"][1].student_id].earned_score == Decimal("15.00")
        assert entries[setup["enrollments"][2].student_id].status == "excused"

    def test_group_grade_staff_only(self, setup, instructor, students):
        from academic.services import group_service

        group_set = group_service.create_set(
            offering=setup["offering"],
            name="S",
            actor=instructor,
        )
        group = group_service.add_group(group_set=group_set, name="G", actor=instructor)
        group_service.assign_members(
            group=group,
            enrollments=[setup["enrollments"][0]],
            actor=instructor,
        )
        from academic.models.gradebook import AssessmentComponent

        component = AssessmentComponent.objects.create(
            course_offering=setup["offering"],
            name="GP",
            max_score=Decimal("10"),
            weight=Decimal("10"),
        )
        with pytest.raises(PermissionError):
            group_service.apply_group_grade(
                group=group,
                component=component,
                score=Decimal("9"),
                actor=students[0],
            )


# ── Self-enrollment with access codes ────────────────────────────────────────


class TestSelfEnrollment:
    def test_self_enroll_without_code(self, setup, instructor):
        from academic.models import Enrollment

        setup["offering"].self_enrollment_enabled = True
        setup["offering"].save()
        newbie = _user("selfenroll1", "student")
        c = _client(newbie)
        r = c.post(f"/api/offerings/{setup['offering'].id}/self_enroll/")
        assert r.status_code == 201, r.data
        assert Enrollment.objects.filter(
            student=newbie,
            course_offering=setup["offering"],
            status="active",
        ).exists()

    def test_self_enroll_with_correct_code(self, setup):
        from academic.models import Enrollment

        setup["offering"].self_enrollment_enabled = True
        setup["offering"].access_code = "FALL26"
        setup["offering"].save()
        newbie = _user("selfenroll2", "student")
        c = _client(newbie)
        r = c.post(
            f"/api/offerings/{setup['offering'].id}/self_enroll/",
            {"access_code": "FALL26"},
            format="json",
        )
        assert r.status_code == 201
        assert Enrollment.objects.filter(student=newbie).exists()

    def test_self_enroll_wrong_code_rejected(self, setup):
        setup["offering"].self_enrollment_enabled = True
        setup["offering"].access_code = "FALL26"
        setup["offering"].save()
        newbie = _user("selfenroll3", "student")
        c = _client(newbie)
        r = c.post(
            f"/api/offerings/{setup['offering'].id}/self_enroll/",
            {"access_code": "WRONG"},
            format="json",
        )
        assert r.status_code == 400
        assert "code" in str(r.data).lower()

    def test_self_enroll_disabled_rejected(self, setup):
        newbie = _user("selfenroll4", "student")
        c = _client(newbie)
        r = c.post(f"/api/offerings/{setup['offering'].id}/self_enroll/")
        assert r.status_code == 400

    def test_duplicate_enrollment_rejected(self, setup, students):
        setup["offering"].self_enrollment_enabled = True
        setup["offering"].save()
        c = _client(students[0])  # already enrolled
        r = c.post(f"/api/offerings/{setup['offering'].id}/self_enroll/")
        assert r.status_code == 400
