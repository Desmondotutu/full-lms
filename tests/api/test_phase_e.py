"""
Phase E tests — ICS feed, activity stream, receipt PDF, SCORM, originality.

Blackboard parity Phase E (docs/compare/blackboard-gap-analysis.md):
- Rows #6–7: token-authenticated ICS calendar feed + rotation
- Row #1: cross-course activity stream
- Row #65: submission receipt PDF
- Row #18: SCORM package import
- Row #34: originality check with provider interface
"""
from datetime import date, timedelta
from decimal import Decimal
import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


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
    return _user("peinstructor", "instructor")


@pytest.fixture
def student(db):
    return _user("pestudent", "student")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import Institution, AcademicSession, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"PE Inst {suffix}", short_name=f"PE{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2027, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"PE{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2027, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2027, 1, 15),
        add_deadline=date(2027, 1, 15), drop_deadline=date(2027, 2, 1),
        grade_submission_deadline=date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"PE{suffix}", title="Phase E 101", institution=inst, credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor,
        status="open", capacity=30,
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
        enrollment_source="test",
    )
    return {
        "inst": inst, "term": term, "course": course,
        "offering": offering, "enrollment": enrollment,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _submitted_attempt(offering, student, instructor, assessment=None):
    from assessment.models import Assessment, AssessmentAttempt

    if assessment is None:
        assessment = Assessment.objects.create(
            course_offering=offering, title="Essay Quiz",
            max_attempts=1, show_results_after=True,
            created_by=instructor, status="published",
        )
    return AssessmentAttempt.objects.create(
        assessment=assessment, student=student,
        attempt_number=1, status="submitted",
        submitted_at=timezone.now(),
        deadline_at=timezone.now() + timedelta(days=1),
    ), assessment


# ── ICS feed (rows #6–7) ─────────────────────────────────────────────────────

class TestICSFeed:
    def test_token_created_and_feed_downloads(self, setup, student):
        c = _client(student)
        r = c.get("/api/calendar-feed-token/")
        assert r.status_code == 200
        token = r.data["token"]
        assert token

        # unauthenticated fetch with token works
        anon = APIClient(SERVER_NAME=TEST_DOMAIN)
        r2 = anon.get(f"/api/calendar-feed.ics?token={token}")
        assert r2.status_code == 200
        assert r2["Content-Type"].startswith("text/calendar")
        body = r2.content.decode()
        assert "BEGIN:VCALENDAR" in body
        assert "VERSION:2.0" in body

    def test_invalid_token_404(self, db):
        anon = APIClient(SERVER_NAME=TEST_DOMAIN)
        r = anon.get("/api/calendar-feed.ics?token=bogus")
        assert r.status_code == 404

    def test_rotation_invalidates_old_token(self, setup, student):
        c = _client(student)
        old = c.get("/api/calendar-feed-token/").data["token"]
        new = c.post("/api/calendar-feed-token/").data["token"]
        assert new != old
        anon = APIClient(SERVER_NAME=TEST_DOMAIN)
        assert anon.get(f"/api/calendar-feed.ics?token={old}").status_code == 404
        assert anon.get(f"/api/calendar-feed.ics?token={new}").status_code == 200

    def test_feed_contains_course_event(self, setup, student):
        from academic.models import CalendarEvent

        CalendarEvent.objects.create(
            title="Midterm week", event_type="exam",
            start_datetime=timezone.now() + timedelta(days=3),
            end_datetime=timezone.now() + timedelta(days=5),
            tenant_wide=True,
        )
        c = _client(student)
        token = c.get("/api/calendar-feed-token/").data["token"]
        body = APIClient(SERVER_NAME=TEST_DOMAIN).get(
            f"/api/calendar-feed.ics?token={token}",
        ).content.decode()
        assert "Midterm week" in body

    def test_ics_escapes_commas(self):
        from academic.services.ics_service import build_ics
        out = build_ics([{
            "uid": "u1", "summary": "A,B;C", "description": "line1\nline2",
            "start": timezone.now(),
        }])
        assert "A\\,B\\;C" in out
        assert "line1\\nline2" in out


# ── Activity stream (row #1) ─────────────────────────────────────────────────

class TestActivityStream:
    def test_student_sees_upcoming_deadline(self, setup, student, instructor):
        from assessment.models import Assessment

        Assessment.objects.create(
            course_offering=setup["offering"], title="Quiz Soon",
            max_attempts=1, status="published",
            deadline=timezone.now() + timedelta(days=5),
            created_by=instructor,
        )
        c = _client(student)
        r = c.get("/api/activity-stream/")
        assert r.status_code == 200
        kinds = [i["kind"] for i in r.data["items"]]
        assert "deadline" in kinds
        deadline_item = next(
            i for i in r.data["items"] if i["kind"] == "deadline"
        )
        assert "Quiz Soon" in deadline_item["title"]

    def test_staff_sees_recent_submissions(self, setup, student, instructor):
        _submitted_attempt(setup["offering"], student, instructor)
        c = _client(instructor)
        r = c.get("/api/activity-stream/")
        assert r.status_code == 200
        kinds = [i["kind"] for i in r.data["items"]]
        assert "submission" in kinds

    def test_unauthenticated_rejected(self):
        anon = APIClient(SERVER_NAME=TEST_DOMAIN)
        r = anon.get("/api/activity-stream/")
        assert r.status_code in (401, 403)


# ── Receipt PDF (row #65) ────────────────────────────────────────────────────

class TestReceiptPdf:
    def test_owner_downloads_receipt_pdf(self, setup, student, instructor):
        from assessment.models import SubmissionReceipt

        attempt, _assg = _submitted_attempt(setup["offering"], student, instructor)
        receipt = SubmissionReceipt.objects.create(
            attempt=attempt, receipt_id=uuid.uuid4().hex,
            total_questions=5, questions_answered=5,
            time_spent_total_seconds=615,
        )
        c = _client(student)
        r = c.get(f"/api/receipts/{receipt.id}/pdf/")
        assert r.status_code == 200, r.data
        assert r["Content-Type"] == "application/pdf"
        assert r.content[:4] == b"%PDF"

    def test_receipt_pdf_renders_non_latin_name(self, setup, instructor):
        from assessment.models import SubmissionReceipt

        student = _user(
            "pecyrillic", "student",
            first_name="Мария", last_name="Иванова",
        )
        attempt, _assg = _submitted_attempt(setup["offering"], student, instructor)
        receipt = SubmissionReceipt.objects.create(
            attempt=attempt, receipt_id=uuid.uuid4().hex,
            total_questions=5, questions_answered=5,
            time_spent_total_seconds=615,
        )
        c = _client(student)
        r = c.get(f"/api/receipts/{receipt.id}/pdf/")
        assert r.status_code == 200, r.data
        assert r.content[:4] == b"%PDF"
        assert b"NotoSans" in r.content

    def test_other_student_cannot_download(self, setup, student, instructor):
        from assessment.models import SubmissionReceipt

        attempt, _assg = _submitted_attempt(setup["offering"], student, instructor)
        receipt = SubmissionReceipt.objects.create(attempt=attempt)
        stranger = _user("pestranger", "student")
        c = _client(stranger)
        r = c.get(f"/api/receipts/{receipt.id}/pdf/")
        assert r.status_code == 403


# ── SCORM import (row #18) ───────────────────────────────────────────────────

class TestSCORM:
    def test_instructor_imports_package(self, setup, instructor):
        c = _client(instructor)
        r = c.post("/api/scorm-packages/", {
            "course": setup["course"].id,
            "title": "Safety Training Module",
            "version": "1.2",
            "manifest_identifier": "MANIFEST-123",
            "launch_file": "index_lms.html",
        }, format="json")
        assert r.status_code == 201, r.data
        assert r.data["version"] == "1.2"

    def test_student_cannot_import(self, setup, student):
        c = _client(student)
        r = c.post("/api/scorm-packages/", {
            "course": setup["course"].id, "title": "Nope",
        }, format="json")
        assert r.status_code in (403, 404)

    def test_listing_scoped_to_course_staff(self, setup, instructor, student):
        from academic.models import SCORMPackage

        SCORMPackage.objects.create(
            course=setup["course"], title="P1", uploaded_by=instructor,
        )
        c = _client(instructor)
        r = c.get("/api/scorm-packages/")
        assert r.status_code == 200
        data = r.data["results"] if isinstance(r.data, dict) else r.data
        assert any(p["title"] == "P1" for p in data)

        stranger = _user("pestranger2", "instructor")
        r2 = _client(stranger).get("/api/scorm-packages/")
        data2 = r2.data["results"] if isinstance(r2.data, dict) else r2.data
        assert not any(p["title"] == "P1" for p in data2)


# ── Originality (row #34) ────────────────────────────────────────────────────

class TestOriginality:
    def _make_question_version(self, setup, instructor):
        from assessment.models import Question, QuestionVersion

        question = Question.objects.create(
            title="Barometric formula essay",
            question_type="essay",
        )
        return QuestionVersion.objects.create(
            question=question, version_number=1,
            content={"stem": "Explain the barometric formula."},
        )

    def test_internal_check_detects_similarity(self, setup, student, instructor):
        from assessment.models import AttemptAnswer

        attempt_a, shared = _submitted_attempt(setup["offering"], student, instructor)
        student_b = _user("peorig_b", "student")
        attempt_b, shared = _submitted_attempt(setup["offering"], student_b, instructor, assessment=shared)
        qv = self._make_question_version(setup, instructor)
        long_text = (
            "The atmospheric pressure at sea level decreases exponentially "
            "with altitude according to the barometric formula, which models "
            "how each layer of air contributes to the total weight above."
        )
        AttemptAnswer.objects.create(
            attempt=attempt_a, question_version=qv,
            answer_data={"text": long_text}, status="submitted",
        )
        AttemptAnswer.objects.create(
            attempt=attempt_b, question_version=qv,
            answer_data={"text": long_text}, status="submitted",
        )

        from academic.services.originality_service import check_attempt
        report = check_attempt(attempt_b)
        assert report.status == "complete"
        assert report.similarity_score is not None
        assert report.similarity_score > 50
        assert any(
            m["attempt_id"] == attempt_a.id for m in report.matches
        )

    def test_api_run_and_list(self, setup, student, instructor):
        attempt, _assg = _submitted_attempt(setup["offering"], student, instructor)
        c = _client(instructor)
        r = c.post("/api/originality/check_attempt/", {
            "attempt_id": attempt.id,
        }, format="json")
        assert r.status_code == 200, r.data
        assert r.data["status"] == "complete"

        r2 = c.get("/api/originality/", {"attempt": attempt.id})
        assert r2.status_code == 200
        assert len(r2.data) >= 1

    def test_student_cannot_run_check(self, setup, student, instructor):
        attempt, _assg = _submitted_attempt(setup["offering"], student, instructor)
        c = _client(student)
        r = c.post("/api/originality/check_attempt/", {
            "attempt_id": attempt.id,
        }, format="json")
        assert r.status_code in (403, 404)
