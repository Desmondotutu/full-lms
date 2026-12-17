"""
Sprint 27 — group assessment attempts (Mapping §15.1 row #5).

Blackboard's gap item was *"Group assignment limitations: multiple
attempts, time limit unavailable"* — its group assignments cannot use the
quiz engine. What is pinned here is that the whole attempt engine is
reused instead: one shared attempt per group, opened, answered and
submitted by any member, scored once, and fanned out to every member's
gradebook row.

Assertions deliberately cover the failure modes, not just the happy path:

* a non-member cannot read or answer the group's shared attempt;
* an assessment marked as a group assignment whose student has no group
  refuses to start rather than silently writing a private attempt;
* start() is idempotent for a live group attempt (no second attempt
  invented when a member reloads the page);
* the group cap counts the group's attempts, not one member's.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def instructor(db):
    return _user("gainstr", "instructor")


@pytest.fixture
def students(db):
    return [_user(f"gastudent{i}", "student") for i in range(3)]


@pytest.fixture
def setup(db, instructor, students):
    """Offering with three enrolled students and a two-group set.

    Students 0 and 1 share Team A; student 2 is on their own. That is
    enough structure to prove both that a member reaches the shared
    attempt and that a non-member does not.
    """
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term
    from academic.services import group_service

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(name=f"GA Inst {suffix}", short_name=f"GA{suffix}")
    session = AcademicSession.objects.create(
        institution=institution,
        name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"GA{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"GA{suffix}", title="Groups 201", institution=institution, credits=3
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor, status="open", capacity=30
    )
    enrollments = [
        Enrollment.objects.create(
            student=s, course_offering=offering, status="active", enrollment_source="test"
        )
        for s in students
    ]
    group_set = group_service.create_set(offering=offering, name="Flight teams", actor=instructor)
    team_a = group_service.add_group(group_set=group_set, name="Team A", actor=instructor)
    group_service.add_group(group_set=group_set, name="Team B", actor=instructor)
    group_service.assign_members(group=team_a, enrollments=enrollments[:2], actor=instructor)

    return {
        "institution": institution,
        "term": term,
        "course": course,
        "offering": offering,
        "enrollments": enrollments,
        "group_set": group_set,
        "team_a": team_a,
    }


def _assessment(setup, instructor, **overrides):
    """A published group assessment with one auto-gradable question."""
    from assessment.models import (
        Assessment,
        AssessmentSection,
        AssessmentSectionQuestion,
        ObjectiveAnswerKey,
        Question,
        QuestionVersion,
    )

    fields = dict(
        course_offering=setup["offering"],
        title="Crew Resource Management",
        total_points=Decimal("10.00"),
        passing_score_pct=Decimal("50.00"),
        time_limit_minutes=45,
        max_attempts=3,
        show_results_after=True,
        status="published",
        created_by=instructor,
        assignment_type="flight_training",
        group_assignment=True,
        group_set=setup["group_set"],
    )
    fields.update(overrides)
    assessment = Assessment.objects.create(**fields)
    section = AssessmentSection.objects.create(assessment=assessment, title="Part 1")
    question = Question.objects.create(
        title="CRM callout",
        question_type="flight_scenario",
        difficulty="intermediate",
        owner=instructor,
        status="published",
    )
    version = QuestionVersion.objects.create(
        question=question,
        version_number=1,
        points=Decimal("10"),
        content={
            "stem": "Who calls the go-around?",
            "options": [
                {"id": "a", "text": "Captain", "is_correct": False},
                {"id": "b", "text": "Any crew member", "is_correct": True},
            ],
        },
    )
    AssessmentSectionQuestion.objects.create(section=section, question_version=version, order=0)
    ObjectiveAnswerKey.objects.create(
        question_version=version,
        correct_answer={"selected_option_id": "b"},
        partial_credit_rules={},
    )
    return assessment, version


def _start(client, assessment):
    return client.post("/api/attempts/start/", {"assessment_id": assessment.id}, format="json")


class TestSharedAttempt:
    def test_first_member_starts_creates_group_attempt(self, setup, instructor, students):
        assessment, _ = _assessment(setup, instructor)
        response = _start(_client(students[0]), assessment)
        assert response.status_code == 201, response.data
        assert response.data["group"] == setup["team_a"].id

    def test_start_is_idempotent_for_a_live_group_attempt(self, setup, instructor, students):
        """A member reloading must rejoin, not invent attempt #2."""
        from assessment.models import AssessmentAttempt

        assessment, _ = _assessment(setup, instructor)
        first = _start(_client(students[0]), assessment)
        second = _start(_client(students[1]), assessment)
        assert second.status_code == 200, second.data
        assert second.data["id"] == first.data["id"]
        assert (
            AssessmentAttempt.objects.filter(assessment=assessment, group=setup["team_a"]).count()
            == 1
        )

    def test_other_member_can_read_and_answer_the_shared_attempt(self, setup, instructor, students):
        assessment, version = _assessment(setup, instructor)
        attempt_id = _start(_client(students[0]), assessment).data["id"]

        member = _client(students[1])
        read = member.get(f"/api/attempts/{attempt_id}/")
        assert read.status_code == 200, read.data

        saved = member.post(
            f"/api/attempts/{attempt_id}/autosave/",
            {
                "idempotency_key": uuid.uuid4().hex,
                "answers": [
                    {
                        "question_version_id": version.id,
                        "answer_data": {"selected_option_id": "b"},
                        "status": "saved",
                    }
                ],
            },
            format="json",
        )
        assert saved.status_code == 200, saved.data

    def test_non_member_cannot_reach_the_shared_attempt(self, setup, instructor, students):
        """Student 2 is enrolled but on the other team."""
        assessment, _ = _assessment(setup, instructor)
        attempt_id = _start(_client(students[0]), assessment).data["id"]
        response = _client(students[2]).get(f"/api/attempts/{attempt_id}/")
        assert response.status_code == 404

    def test_no_group_refuses_rather_than_writing_a_private_attempt(
        self, setup, instructor, students
    ):
        """Unresolvable group is an authoring error, so it fails closed."""
        from assessment.models import AssessmentAttempt

        assessment, _ = _assessment(setup, instructor)
        response = _start(_client(students[2]), assessment)
        assert response.status_code == 403
        assert AssessmentAttempt.objects.filter(assessment=assessment).count() == 0

    def test_group_cap_counts_the_group_not_a_member(self, setup, instructor, students):
        assessment, _ = _assessment(setup, instructor, group_max_attempts=1)
        assert _start(_client(students[0]), assessment).status_code == 201
        # Submit ends the live attempt, so the cap is what stops attempt 2.
        attempt_id = _start(_client(students[1]), assessment).data["id"]
        submit = _client(students[1]).post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex},
            format="json",
        )
        assert submit.status_code == 200, submit.data

        blocked = _start(_client(students[0]), assessment)
        assert blocked.status_code == 400
        assert "group" in blocked.data["error"].lower()


class TestGroupScoreFanOut:
    def test_group_score_reaches_every_member(self, setup, instructor, students):
        """The shared attempt's score becomes every member's gradebook row."""
        from academic.models.gradebook import AssessmentComponent, ScoreEntry

        assessment, version = _assessment(setup, instructor)
        attempt_id = _start(_client(students[0]), assessment).data["id"]
        member = _client(students[1])
        member.post(
            f"/api/attempts/{attempt_id}/autosave/",
            {
                "idempotency_key": uuid.uuid4().hex,
                "answers": [
                    {
                        "question_version_id": version.id,
                        "answer_data": {"selected_option_id": "b"},
                        "status": "submitted",
                    }
                ],
            },
            format="json",
        )
        submitted = member.post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex},
            format="json",
        )
        assert submitted.status_code == 200, submitted.data
        assert submitted.data["total_score"] == "10.00"

        component = AssessmentComponent.objects.create(
            course_offering=setup["offering"],
            name="CRM",
            max_score=Decimal("10"),
            weight=Decimal("20"),
        )
        applied = _client(instructor).post(
            f"/api/attempts/{attempt_id}/apply-group-score/",
            {"component": component.id},
            format="json",
        )
        assert applied.status_code == 200, applied.data
        assert applied.data["members_graded"] == 2

        scores = {
            e.student_id: e.earned_score for e in ScoreEntry.objects.filter(component=component)
        }
        assert scores == {
            students[0].id: Decimal("10.00"),
            students[1].id: Decimal("10.00"),
        }

    def test_only_staff_may_apply_the_group_score(self, setup, instructor, students):
        from academic.models.gradebook import AssessmentComponent

        assessment, version = _assessment(setup, instructor)
        attempt_id = _start(_client(students[0]), assessment).data["id"]
        client = _client(students[1])
        client.post(
            f"/api/attempts/{attempt_id}/autosave/",
            {
                "idempotency_key": uuid.uuid4().hex,
                "answers": [
                    {
                        "question_version_id": version.id,
                        "answer_data": {"selected_option_id": "a"},
                        "status": "submitted",
                    }
                ],
            },
            format="json",
        )
        client.post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex},
            format="json",
        )
        component = AssessmentComponent.objects.create(
            course_offering=setup["offering"],
            name="CRM2",
            max_score=Decimal("10"),
            weight=Decimal("20"),
        )
        denied = client.post(
            f"/api/attempts/{attempt_id}/apply-group-score/",
            {"component": component.id},
            format="json",
        )
        assert denied.status_code == 403

    def test_member_can_read_the_group_result(self, setup, instructor, students):
        """A member's own result *is* the group's shared attempt."""
        from assessment.services import assessment_result_service as ars

        assessment, version = _assessment(setup, instructor)
        attempt_id = _start(_client(students[0]), assessment).data["id"]
        member = _client(students[1])
        member.post(
            f"/api/attempts/{attempt_id}/autosave/",
            {
                "idempotency_key": uuid.uuid4().hex,
                "answers": [
                    {
                        "question_version_id": version.id,
                        "answer_data": {"selected_option_id": "b"},
                        "status": "submitted",
                    }
                ],
            },
            format="json",
        )
        member.post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex},
            format="json",
        )

        document = ars.build_assessment_result(
            assessment=assessment, student=students[1], requester=students[1], attempt=None
        )
        assert document["result"]["total_score"] == "10.00"
        assert document["group"]["id"] == setup["team_a"].id
        assert document["group"]["members"] == 2

    def test_stranger_cannot_render_the_group_result(self, setup, instructor, students):
        from assessment.services import assessment_result_service as ars

        assessment, version = _assessment(setup, instructor)
        attempt_id = _start(_client(students[0]), assessment).data["id"]
        client = _client(students[1])
        client.post(
            f"/api/attempts/{attempt_id}/autosave/",
            {
                "idempotency_key": uuid.uuid4().hex,
                "answers": [
                    {
                        "question_version_id": version.id,
                        "answer_data": {"selected_option_id": "b"},
                        "status": "submitted",
                    }
                ],
            },
            format="json",
        )
        client.post(
            f"/api/attempts/{attempt_id}/submit/",
            {"idempotency_key": uuid.uuid4().hex},
            format="json",
        )
        with pytest.raises(LookupError):
            ars.build_assessment_result(
                assessment=assessment, student=students[2], requester=students[2], attempt=None
            )


class TestConfigValidation:
    def test_group_assignment_needs_a_set(self, setup, instructor):
        from django.core.exceptions import ValidationError

        from assessment.models import Assessment

        assessment = Assessment(
            course_offering=setup["offering"],
            title="Bad config",
            total_points=Decimal("10"),
            group_assignment=True,
            created_by=instructor,
        )
        with pytest.raises(ValidationError):
            assessment.full_clean()

    def test_group_set_must_belong_to_the_offering(self, setup, instructor):
        from django.core.exceptions import ValidationError

        from academic.models import Course, CourseOffering
        from academic.models.institution import AcademicSession, Institution
        from academic.services import group_service
        from assessment.models import Assessment

        suffix = uuid.uuid4().hex[:6]
        other_inst = Institution.objects.create(name=f"GA Other {suffix}", short_name=f"GO{suffix}")
        AcademicSession.objects.create(
            institution=other_inst,
            name="2026",
            start_date=datetime.date(2026, 1, 1),
            end_date=datetime.date(2026, 12, 31),
            is_current=True,
        )
        term = setup["term"]
        # Reuse the term but a different offering, so the set cannot match.
        course = Course.objects.create(
            code=f"GO{suffix}", title="Other", institution=other_inst, credits=3
        )
        offering = CourseOffering.objects.create(
            course=course,
            term=term,
            section="02",
            instructor=instructor,
            status="open",
            capacity=10,
        )
        foreign_set = group_service.create_set(
            offering=offering, name="Foreign set", actor=instructor
        )

        assessment = Assessment(
            course_offering=setup["offering"],
            title="Cross-offering",
            total_points=Decimal("10"),
            group_assignment=True,
            group_set=foreign_set,
            created_by=instructor,
        )
        with pytest.raises(ValidationError):
            assessment.full_clean()

    def test_plain_assessment_is_unaffected(self, setup, instructor):
        """Regression: non-group assessments still start normally."""
        from assessment.models import AssessmentAttempt

        assessment, _ = _assessment(setup, instructor, group_assignment=False, group_set=None)
        attempt_id = _start(_client(setup_student(setup)), assessment)
        assert attempt_id.status_code == 201
        assert attempt_id.data["group"] is None
        assert AssessmentAttempt.objects.filter(assessment=assessment).count() == 1


def setup_student(setup):
    return setup["enrollments"][0].student
