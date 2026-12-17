"""
Phase D tests — access codes, peer review, calculations, preview, activity.

Blackboard parity Phase D (docs/compare/blackboard-gap-analysis.md):
- Row #29: assessment access codes gate attempt starts
- Row #32: peer review distribution + anonymized submission
- Row #67: safe-formula calculation columns
- Row #41: student preview (learner-eyes view for staff)
- Row #51: course activity report (weekly buckets)
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError as DjangoVE
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

PEER_URL = "/api/peer-reviews/"
CALC_URL = "/api/calculation-columns/"
ACTIVITY_URL = "/api/activity-reports/course/"
PREVIEW_URL = "/api/progress-reports/student-preview/"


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
    return _user("phinstructor", "instructor")


@pytest.fixture
def setup(db, instructor):
    from academic.models import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"PD Inst {suffix}",
        short_name=f"PD{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2027, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Spring 2027",
        code=f"SP{suffix}",
        start_date=date(2027, 1, 10),
        end_date=date(2027, 5, 20),
        registration_open=date(2026, 12, 1),
        registration_close=date(2027, 1, 31),
        add_deadline=date(2027, 1, 31),
        drop_deadline=date(2027, 2, 10),
        grade_submission_deadline=date(2027, 5, 20),
    )
    course = Course.objects.create(
        code=f"PD{suffix}",
        title="Phase D 101",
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
    return {"inst": inst, "term": term, "course": course, "offering": offering}


def _enroll(offering, student):
    from academic.models import Enrollment

    return Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
        enrollment_source="test",
    )


def _assessment(offering, instructor, **kw):
    from assessment.models import Assessment

    return Assessment.objects.create(
        course_offering=offering,
        title=kw.pop("title", "Quiz"),
        max_attempts=1,
        show_results_after=True,
        created_by=instructor,
        **kw,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Access codes on assessments (#29) ────────────────────────────────────────


class TestAssessmentAccessCode:
    def test_start_blocked_without_code(self, setup, instructor):
        student = _user("pdstudent", "student")
        _enroll(setup["offering"], student)
        assessment = _assessment(
            setup["offering"],
            instructor,
            access_code="SECRET",
            status="published",
        )
        c = _client(student)
        r = c.post(
            "/api/attempts/start/",
            {
                "assessment_id": assessment.id,
            },
            format="json",
        )
        assert r.status_code == 403, r.data
        assert "code" in str(r.data).lower()

    def test_start_with_wrong_code_blocked(self, setup, instructor):
        student = _user("pdstudent2", "student")
        _enroll(setup["offering"], student)
        assessment = _assessment(
            setup["offering"],
            instructor,
            access_code="SECRET",
            status="published",
        )
        c = _client(student)
        r = c.post(
            "/api/attempts/start/",
            {
                "assessment_id": assessment.id,
                "access_code": "nope",
            },
            format="json",
        )
        assert r.status_code == 403

    def test_start_with_correct_code_allowed(self, setup, instructor):
        student = _user("pdstudent3", "student")
        _enroll(setup["offering"], student)
        assessment = _assessment(
            setup["offering"],
            instructor,
            access_code="SECRET",
            status="published",
        )
        c = _client(student)
        r = c.post(
            "/api/attempts/start/",
            {
                "assessment_id": assessment.id,
                "access_code": "SECRET",
            },
            format="json",
        )
        assert r.status_code == 201, r.data

    def test_no_code_unchanged(self, setup, instructor):
        student = _user("pdstudent4", "student")
        _enroll(setup["offering"], student)
        assessment = _assessment(setup["offering"], instructor, status="published")
        c = _client(student)
        r = c.post("/api/attempts/start/", {"assessment_id": assessment.id}, format="json")
        assert r.status_code == 201


# ── Peer review (#32) ────────────────────────────────────────────────────────


class TestPeerReview:
    def _submitted_attempt(self, assessment, student):
        from assessment.models import AssessmentAttempt

        return AssessmentAttempt.objects.create(
            assessment=assessment,
            student=student,
            attempt_number=1,
            status="submitted",
            submitted_at=timezone.now(),
            deadline_at=timezone.now() + timedelta(days=1),
        )

    def test_distribute_creates_reviews(self, setup, instructor):
        students = [_user(f"prstudent{i}", "student") for i in range(4)]
        for s in students:
            _enroll(setup["offering"], s)
        assessment = _assessment(
            setup["offering"],
            instructor,
            peer_review_enabled=True,
            peer_review_count=2,
        )
        [self._submitted_attempt(assessment, s) for s in students]

        c = _client(instructor)
        r = c.post(
            f"{PEER_URL}distribute/",
            {
                "assessment_id": assessment.id,
            },
            format="json",
        )
        assert r.status_code == 200, r.data
        assert r.data["created"] == 8  # 4 attempts × 2 reviewers

        from assessment.models import PeerReview

        # no one reviews their own attempt
        assert not PeerReview.objects.filter(
            reviewer=F_outer("reviewee_attempt__student"),
        ).exists()

    def test_my_reviews_and_submit(self, setup, instructor):
        students = [_user(f"prs2_{i}", "student") for i in range(3)]
        for s in students:
            _enroll(setup["offering"], s)
        assessment = _assessment(
            setup["offering"],
            instructor,
            peer_review_enabled=True,
            peer_review_count=1,
        )
        for s in students:
            self._submitted_attempt(assessment, s)
        c = _client(instructor)
        c.post(f"{PEER_URL}distribute/", {"assessment_id": assessment.id}, format="json")

        reviewer = students[0]
        c2 = _client(reviewer)
        r = c2.get(f"{PEER_URL}my_reviews/")
        assert r.status_code == 200
        assert len(r.data) >= 1
        review_id = r.data[0]["review_id"]

        # payload is anonymized: no student name fields
        r = c2.get(f"{PEER_URL}{review_id}/payload/")
        assert r.status_code == 200
        assert "student" not in str(r.data.get("sections", "")).lower()

        # submit
        r = c2.post(
            f"{PEER_URL}{review_id}/submit/",
            {
                "score": "15",
                "comments": "Good structure.",
            },
            format="json",
        )
        assert r.status_code == 200, r.data
        assert r.data["status"] == "submitted"

        # double submit rejected
        r = c2.post(f"{PEER_URL}{review_id}/submit/", {"score": "18"}, format="json")
        assert r.status_code == 400

    def test_reviewer_cannot_submit_others_review(self, setup, instructor):
        students = [_user(f"prs3_{i}", "student") for i in range(3)]
        for s in students:
            _enroll(setup["offering"], s)
        assessment = _assessment(
            setup["offering"],
            instructor,
            peer_review_enabled=True,
            peer_review_count=1,
        )
        for s in students:
            self._submitted_attempt(assessment, s)
        _client(instructor).post(
            f"{PEER_URL}distribute/",
            {"assessment_id": assessment.id},
            format="json",
        )
        from assessment.models import PeerReview

        some_review = PeerReview.objects.first()
        outsider = _user("prs3_out", "student")
        c = _client(outsider)
        r = c.post(f"{PEER_URL}{some_review.id}/submit/", {"score": "5"}, format="json")
        assert r.status_code in (403, 404)


# ── Calculation columns (#67) ────────────────────────────────────────────────


class TestCalculationColumns:
    def test_safe_eval_accepts_valid_formula(self):
        from academic.services.gradebook_formula import safe_eval

        assert safe_eval("[A] * 0.4 + [B] * 0.6", {"A": 0.9, "B": 0.7}) == 0.78
        assert safe_eval("([A] + [B]) / 2", {"A": 1, "B": 0.5}) == 0.75

    def test_safe_eval_rejects_injection(self):
        from academic.services.gradebook_formula import safe_eval

        with pytest.raises(DjangoVE):
            safe_eval("__import__('os').system('ls')", {})
        with pytest.raises(DjangoVE):
            safe_eval("[A].__class__", {"A": 1})
        with pytest.raises(DjangoVE):
            safe_eval("[X] + 1", {})  # unknown column

    def test_column_crud_and_values(self, setup, instructor):
        from academic.models.gradebook import AssessmentComponent, ScoreEntry

        students = [_user(f"cc_{i}", "student") for i in range(2)]
        for s in students:
            _enroll(setup["offering"], s)
        comp = AssessmentComponent.objects.create(
            course_offering=setup["offering"],
            name="Midterm",
            max_score=Decimal("10"),
            weight=Decimal("50"),
        )
        for s, score in zip(students, ("8", "6"), strict=False):
            ScoreEntry.objects.create(
                student=s,
                component=comp,
                earned_score=Decimal(score),
                status="graded",
            )
        c = _client(instructor)
        r = c.post(
            CALC_URL,
            {
                "offering": setup["offering"].id,
                "name": "Best of",
                "formula": "[Midterm] * 0.8",
            },
            format="json",
        )
        assert r.status_code == 201, r.data
        column_id = r.data["id"]

        r = c.get(f"{CALC_URL}{column_id}/values/")
        assert r.status_code == 200
        by_name = {row["student_name"]: row["value"] for row in r.data["rows"]}
        # ratios: 8/10 = 0.8 and 6/10 = 0.6; formula multiplies by 0.8
        assert by_name[students[0].get_full_name()] == pytest.approx(0.64)
        assert by_name[students[1].get_full_name()] == pytest.approx(0.48)

    def test_invalid_formula_rejected(self, setup, instructor):
        c = _client(instructor)
        r = c.post(
            CALC_URL,
            {
                "offering": setup["offering"].id,
                "name": "Bad",
                "formula": "__import__('os')",
            },
            format="json",
        )
        assert r.status_code == 400


# ── Student preview (#41) ────────────────────────────────────────────────────


class TestStudentPreview:
    def test_staff_preview_shows_locked_items(self, setup, instructor):
        from academic.models import ContentItem, CourseModule
        from academic.models.content_delivery import ContentAvailabilityRule

        module = CourseModule.objects.create(
            course=setup["course"],
            title="M1",
            order=1,
            is_published=True,
        )
        ContentItem.objects.create(
            module=module,
            title="Open item",
            content_type="rich_text",
            order=1,
            is_published=True,
        )
        locked_item = ContentItem.objects.create(
            module=module,
            title="Gated item",
            content_type="rich_text",
            order=2,
            is_published=True,
        )
        ContentAvailabilityRule.objects.create(
            content_item=locked_item,
            rule_type="user",
            params={"user_ids": [987654]},
        )
        c = _client(instructor)
        r = c.get(PREVIEW_URL, {"course_id": setup["course"].id})
        assert r.status_code == 200, r.data
        items = r.data["modules"][0]["content_items"]
        by_title = {i["title"]: i for i in items}
        assert by_title["Open item"]["locked"] is False
        assert by_title["Gated item"]["locked"] is True

    def test_student_cannot_preview(self, setup):
        student = _user("pdprev_student", "student")
        c = _client(student)
        r = c.get(PREVIEW_URL, {"course_id": setup["course"].id})
        assert r.status_code == 403


# ── Activity report (#51) ────────────────────────────────────────────────────


class TestActivityReport:
    def test_report_counts_completions_and_submissions(self, setup, instructor):
        from academic.models import ContentItem, ContentProgress, CourseModule
        from assessment.models import AssessmentAttempt

        student = _user("pdact_student", "student")
        _enroll(setup["offering"], student)
        module = CourseModule.objects.create(
            course=setup["course"],
            title="M1",
            order=1,
            is_published=True,
        )
        item = ContentItem.objects.create(
            module=module,
            title="Reading",
            content_type="rich_text",
            order=1,
            is_published=True,
        )
        enrollment = _enroll(setup["offering"], student) if False else None
        from academic.models import Enrollment

        enrollment = Enrollment.objects.get(
            student=student,
            course_offering=setup["offering"],
        )
        ContentProgress.objects.create(
            enrollment=enrollment,
            content_item=item,
            started_at=timezone.now(),
            completed_at=timezone.now(),
        )
        assessment = _assessment(setup["offering"], instructor, status="published")
        AssessmentAttempt.objects.create(
            assessment=assessment,
            student=student,
            attempt_number=1,
            status="submitted",
            submitted_at=timezone.now(),
            deadline_at=timezone.now() + timedelta(days=1),
        )

        c = _client(instructor)
        r = c.get(ACTIVITY_URL, {"offering_id": setup["offering"].id})
        assert r.status_code == 200, r.data
        assert len(r.data["weeks"]) == 8
        total_completions = sum(len(w["completions"]) for w in r.data["weeks"])
        assert total_completions >= 1

    def test_report_staff_only(self, setup):
        student = _user("pdact_s2", "student")
        c = _client(student)
        r = c.get(ACTIVITY_URL, {"offering_id": setup["offering"].id})
        assert r.status_code == 403


def F_outer(x):
    """Field expr helper for the self-review exclusion assertion."""
    from django.db.models import F

    return F(x)
