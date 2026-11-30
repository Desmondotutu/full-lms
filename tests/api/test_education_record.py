"""
Education-record export tests — FERPA / GDPR §5.1
(docs/lms-upgrade/Unified_System_Upgrade.md, PART V).

Covers:
  * Service assembly — transcript (latest version per offering,
    instructor, credits, GPA), full grade history, assessment
    submissions, attendance summary + sessions, receipts
  * API behavior — student self-service GET (inline, FERPA
    access logged), POST (persisted, audited export), staff
    scope enforcement (tenant admin / course staff only),
    404 / authentication
  * FERPA breach prevention — rate limiting on all three
    endpoints, per-student access-frequency logging on the
    audit events, and burst alerting (ferpa_guard)
  * Printable PDF — ?format=pdf on both GET endpoints
    (reportlab renderer), with the same FERPA controls
"""
import datetime
import json
import re
import uuid
from decimal import Decimal

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from communications.models import AuditEvent
from core_platform import ferpa_guard

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

SELF_URL = "/api/student/education-record/"
STAFF_URL = "/api/students/{student_id}/education-record/"


# ── Fixtures & helpers ───────────────────────────────────────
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
    return _user("erinstructor", "instructor")


@pytest.fixture
def institution_admin(db):
    return _user("eradmin", "institution_admin", is_staff=True)


@pytest.fixture
def student(db):
    return _user("erstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("erother", "student")


@pytest.fixture
def env(db, instructor, student, other_student):
    """Offering + enrollment + grade + attempt/receipt + attendance."""
    from academic.models.course import Course, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import Institution, AcademicSession, Term
    from academic.models.gradebook import GradeRecord
    from academic.models.attendance import AttendanceMeeting, AttendanceRecord
    from assessment.models.assessment_config import Assessment
    from assessment.models.attempt import AssessmentAttempt, SubmissionReceipt

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"ER Inst {suffix}", short_name=f"ER{suffix}"
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"ER{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2026, 9, 10),
        drop_deadline=datetime.date(2026, 9, 20),
        grade_submission_deadline=datetime.date(2026, 12, 20),
    )
    course = Course.objects.create(
        code=f"ER{suffix}", title="Records 101",
        institution=inst, credits=3,
    )
    off = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor,
        status="open", capacity=30,
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=off, status="active",
        enrollment_source="test",
    )

    # Published grade (latest version wins in the transcript)
    GradeRecord.objects.create(
        student=student, course_offering=off,
        total_score=Decimal("88.50"), letter_grade="B+",
        state="draft", version=1,
    )
    GradeRecord.objects.create(
        student=student, course_offering=off,
        total_score=Decimal("91.00"), letter_grade="A-",
        state="published", version=2,
        published_at=datetime.datetime(2026, 12, 15, 12, 0),
    )

    # Submitted assessment attempt + submission receipt
    assessment = Assessment.objects.create(
        course_offering=off, title="Midterm Exam",
        total_points=Decimal("100.00"),
    )
    attempt = AssessmentAttempt.objects.create(
        assessment=assessment, student=student, attempt_number=1,
        status="submitted",
        deadline_at=datetime.datetime(2026, 11, 1, 23, 59),
        submitted_at=datetime.datetime(2026, 10, 30, 10, 30),
        total_score=Decimal("76.00"), percentage=Decimal("76.00"),
        passed=True, accumulated_time_seconds=2760,
    )
    SubmissionReceipt.objects.create(
        attempt=attempt,
        sections_completed=2, total_questions=20,
        questions_answered=20, questions_flagged=1,
        time_spent_total_seconds=2760,
    )

    # Attendance: one present, one late, one absent
    for date, status in [
        (datetime.date(2026, 9, 14), "present"),
        (datetime.date(2026, 9, 16), "late"),
        (datetime.date(2026, 9, 18), "absent"),
    ]:
        meeting = AttendanceMeeting.objects.create(
            offering=off, meeting_date=date, topic=f"Week of {date}",
        )
        AttendanceRecord.objects.create(
            meeting=meeting, enrollment=enrollment, status=status,
        )

    return {
        "institution": inst, "term": term, "course": course,
        "offering": off, "enrollment": enrollment,
        "assessment": assessment, "attempt": attempt,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Service ──────────────────────────────────────────────────
class TestBuildEducationRecord:
    def test_assembles_all_sections(self, env, student):
        from academic.services import education_record_service as ers

        doc = ers.build_education_record(student)

        assert doc["format"] == "aviatolms-education-record/1"
        assert doc["student"]["id"] == student.id
        assert doc["student"]["email"] == student.email
        # transcript: latest grade version only
        assert len(doc["transcript"]) == 1
        row = doc["transcript"][0]
        assert row["total_score"] == "91.00"
        assert row["letter_grade"] == "A-"
        assert row["credits"] == 3
        assert row["instructor"] == env["offering"].instructor.get_full_name()
        # full history keeps both versions
        assert len(doc["grade_records"]) == 2
        assert {r["version"] for r in doc["grade_records"]} == {1, 2}
        # submissions
        assert len(doc["assessment_submissions"]) == 1
        sub = doc["assessment_submissions"][0]
        assert sub["assessment_title"] == "Midterm Exam"
        assert sub["percentage"] == "76.00"
        assert sub["passed"] is True
        assert sub["status"] == "submitted"
        # attendance: 3 meetings, 2 attended (present + late)
        att = doc["attendance"]
        assert len(att["summary"]) == 1
        assert att["summary"][0]["meetings"] == 3
        assert att["summary"][0]["present"] == 1
        assert att["summary"][0]["late"] == 1
        assert att["summary"][0]["absent"] == 1
        assert att["summary"][0]["attendance_pct"] == 66.7
        assert len(att["sessions"]) == 3
        # receipts
        assert len(doc["receipts"]) == 1
        assert doc["receipts"][0]["questions_answered"] == 20
        assert doc["receipts"][0]["time_spent"] == "46m 0s"

    def test_course_never_marked_reports_no_attendance_figure(self, env, student):
        """An enrolled course with no sessions marked still exports.

        A student who files for their education record before anyone has
        taken attendance has exactly this shape: enrollments, no attendance
        rows. The summary must say there is no figure (``None``, both raw and
        converted) rather than fail the export or reduce "nothing marked" to
        0% — the crash this test guards against lost the whole record, which
        is the one artifact a FERPA request asks for.
        """
        from academic.models.attendance import AttendanceRecord
        from academic.services import education_record_service as ers

        AttendanceRecord.objects.all().delete()

        doc = ers.build_education_record(student)

        summary = doc["attendance"]["summary"]
        assert len(summary) == 1
        row = summary[0]
        assert row["meetings"] == 0
        assert row["attendance_pct"] is None
        assert row["attendance_grade"]["percentage"] is None
        assert row["attendance_grade"]["display"] is None
        assert doc["attendance"]["sessions"] == []

    def test_gpa_and_credits(self, env, student):
        from academic.services import education_record_service as ers

        doc = ers.build_education_record(student)
        # A- = 3.67 on the 4.0 scale
        assert doc["gpa"] == "3.67"
        assert doc["credits_earned"] == 3

    def test_gpa_none_without_grades(self, other_student):
        from academic.services import education_record_service as ers

        doc = ers.build_education_record(other_student)
        assert doc["gpa"] is None
        assert doc["credits_earned"] == 0
        assert doc["transcript"] == []

    def test_in_progress_attempts_excluded(self, env, student):
        from assessment.models.attempt import AssessmentAttempt
        from academic.services import education_record_service as ers

        AssessmentAttempt.objects.create(
            assessment=env["assessment"], student=student,
            attempt_number=2, status="in_progress",
            deadline_at=datetime.datetime(2030, 1, 1),
        )
        doc = ers.build_education_record(student)
        assert len(doc["assessment_submissions"]) == 1


class TestExportEducationRecord:
    def test_writes_json_file_and_summary(self, env, student, tmp_path,
                                          monkeypatch):
        monkeypatch.setattr(settings, "BASE_DIR", str(tmp_path))
        from academic.services import education_record_service as ers

        path, summary = ers.export_education_record(student)

        assert path.startswith("er-")
        assert (tmp_path / "privacy_exports" / path).exists()
        assert summary["courses"] == 1
        assert summary["grade_records"] == 2
        assert summary["assessment_submissions"] == 1
        assert summary["attendance_meetings"] == 3
        assert summary["receipts"] == 1
        assert summary["gpa"] == "3.67"
        assert summary["bytes"] > 0


# ── API ──────────────────────────────────────────────────────
class TestSelfService:
    def test_student_gets_own_record(self, env, student):
        response = _client(student).get(SELF_URL)

        assert response.status_code == 200
        data = response.data
        assert data["student"]["id"] == student.id
        assert {k for k in data} >= {
            "transcript", "grade_records", "assessment_submissions",
            "attendance", "receipts", "gpa",
        }
        assert data["transcript"][0]["course_title"] == "Records 101"

    def test_get_is_ferpa_access_logged(self, env, student):
        _client(student).get(SELF_URL)

        event = AuditEvent.objects.filter(
            action="user.record_accessed",
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.metadata["record_type"] == "education_record"
        assert event.metadata["scope"] == "self"

    def test_post_generates_audited_export(self, env, student, tmp_path,
                                           monkeypatch):
        monkeypatch.setattr(settings, "BASE_DIR", str(tmp_path))
        client = _client(student)

        response = client.post(SELF_URL)

        assert response.status_code == 201
        assert response.data["courses"] == 1
        assert response.data["attendance_meetings"] == 3
        assert (tmp_path / "privacy_exports" /
                response.data["path"]).exists()

        event = AuditEvent.objects.filter(
            action="education_record.exported",
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.actor_id == student.id
        assert event.metadata["courses"] == 1

    def test_student_cannot_export_for_another(self, env, student,
                                               other_student):
        # The self endpoint only ever exports the caller's record —
        # no student_id parameter exists to abuse.
        response = _client(student).post(
            SELF_URL, {"student_id": other_student.id},
        )
        assert response.status_code == 201
        assert response.data["courses"] == 1


class TestStaffScope:
    def test_instructor_sees_student_record(self, env, instructor, student):
        response = _client(instructor).get(
            STAFF_URL.format(student_id=student.id),
        )

        assert response.status_code == 200
        assert response.data["student"]["id"] == student.id

        event = AuditEvent.objects.filter(
            action="user.record_accessed",
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.actor_id == instructor.id
        assert event.metadata["scope"] == "staff"

    def test_institution_admin_sees_student_record(self, env, institution_admin,
                                              student):
        response = _client(institution_admin).get(
            STAFF_URL.format(student_id=student.id),
        )
        assert response.status_code == 200

    def test_other_student_denied(self, env, student, other_student):
        response = _client(other_student).get(
            STAFF_URL.format(student_id=student.id),
        )
        assert response.status_code == 403

    def test_unrelated_staff_denied(self, env, student):
        # Instructor with no teaching relationship to the student.
        stranger = _user("erstranger", "instructor")
        response = _client(stranger).get(
            STAFF_URL.format(student_id=student.id),
        )
        assert response.status_code == 403

    def test_unknown_student_404(self, env, instructor):
        response = _client(instructor).get(
            STAFF_URL.format(student_id=999999),
        )
        assert response.status_code == 404


class TestAuth:
    def test_unauthenticated_self(self):
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(SELF_URL)
        assert response.status_code in (401, 403)

    def test_unauthenticated_staff(self):
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(
            STAFF_URL.format(student_id=1),
        )
        assert response.status_code in (401, 403)


# ── Rate limiting (FERPA breach prevention) ────────────
class TestRateLimiting:
    """Every education-record endpoint is rate-limited before
    any record data is assembled (core_platform.api buckets)."""

    def test_self_read_429_when_bucket_exhausted(self, env, student,
                                                  monkeypatch):
        from academic.api import education_record_views as views

        def deny(request, limit_key):
            assert limit_key == "education_record_read"
            return False, 60

        monkeypatch.setattr(views, "check_rate_limit", deny)

        response = _client(student).get(SELF_URL)

        assert response.status_code == 429
        assert response.get("Retry-After") == "60"
        body = json.loads(response.content)
        assert body["title"] == "Rate Limit Exceeded"
        assert "education_record_read" in body["detail"]

    def test_self_export_429_when_bucket_exhausted(self, env, student,
                                                    monkeypatch):
        from academic.api import education_record_views as views

        def deny(request, limit_key):
            assert limit_key == "education_record_export"
            return False, 3600

        monkeypatch.setattr(views, "check_rate_limit", deny)

        response = _client(student).post(SELF_URL)

        assert response.status_code == 429
        assert response.get("Retry-After") == "3600"

    def test_staff_read_429_before_record_lookup(self, env, instructor,
                                                  monkeypatch):
        # The rate check runs before get_object_or_404, so an
        # exhausted bucket 429s even for an unknown student —
        # no record metadata leaks past the limiter.
        from academic.api import education_record_views as views

        def deny(request, limit_key):
            assert limit_key == "education_record_staff_read"
            return False, 30

        monkeypatch.setattr(views, "check_rate_limit", deny)

        response = _client(instructor).get(
            STAFF_URL.format(student_id=999999))

        assert response.status_code == 429
        assert response.get("Retry-After") == "30"

    def test_self_read_bucket_enforced_end_to_end(self, env, student,
                                                   frozen_rate_limit_clock):
        # 30 reads/60s on the real fixed-window counter.
        client = _client(student)
        for _ in range(30):
            assert client.get(SELF_URL).status_code == 200

        limited = client.get(SELF_URL)

        assert limited.status_code == 429
        assert limited.get("Retry-After")

    def test_staff_bucket_spans_all_students(self, env, institution_admin,
                                              student, other_student,
                                              frozen_rate_limit_clock):
        # per_endpoint=False: one bucket across the whole
        # endpoint, so rotating students cannot bypass the
        # per-official limit.
        client = _client(institution_admin)
        statuses = [
            client.get(STAFF_URL.format(
                student_id=student.id)).status_code
            for _ in range(30)
        ] + [
            client.get(STAFF_URL.format(
                student_id=other_student.id)).status_code
            for _ in range(31)
        ]
        assert statuses[:60] == [200] * 60
        assert statuses[60] == 429


# ── Per-student access-frequency logging ───────────────
class TestAccessFrequencyLogging:
    """Every FERPA access audit event carries the current
    window's access counters (ferpa_guard)."""

    def test_self_access_carries_frequency(self, env, student):
        _client(student).get(SELF_URL)

        event = AuditEvent.objects.filter(
            action="user.record_accessed",
            target_id=str(student.id),
        ).first()
        freq = event.metadata["access_frequency"]
        assert freq["actor_accesses"] == 1
        assert freq["student_accesses"] == 1
        assert freq["pair_accesses"] == 1
        assert freq["window_seconds"] == ferpa_guard.ACCESS_WINDOW

    def test_frequency_counters_increment_per_access(self, env, student):
        client = _client(student)
        client.get(SELF_URL)
        client.get(SELF_URL)

        events = AuditEvent.objects.filter(
            action="user.record_accessed",
            target_id=str(student.id),
        ).order_by("created_at")
        assert events.count() == 2
        assert (events[0].metadata["access_frequency"]
                ["actor_accesses"] == 1)
        assert (events[1].metadata["access_frequency"]
                ["actor_accesses"] == 2)
        assert (events[1].metadata["access_frequency"]
                ["pair_accesses"] == 2)

    def test_staff_access_carries_frequency(self, env, instructor,
                                             student):
        _client(instructor).get(
            STAFF_URL.format(student_id=student.id))

        event = AuditEvent.objects.filter(
            action="user.record_accessed",
            target_id=str(student.id),
        ).first()
        assert event.metadata["scope"] == "staff"
        freq = event.metadata["access_frequency"]
        assert freq["actor_accesses"] == 1
        assert freq["student_accesses"] == 1

    def test_export_carries_frequency(self, env, student, tmp_path,
                                       monkeypatch):
        monkeypatch.setattr(settings, "BASE_DIR", str(tmp_path))
        _client(student).post(SELF_URL)

        event = AuditEvent.objects.filter(
            action="education_record.exported",
            target_id=str(student.id),
        ).first()
        freq = event.metadata["export_frequency"]
        assert freq["actor_exports"] == 1
        assert freq["window_seconds"] == ferpa_guard.ACCESS_WINDOW


# ── Burst alerting (FERPA breach prevention) ───────────
class TestBurstAlerts:
    """Unusual access/export bursts raise an
    education_record.burst_alert audit event — the runbook's
    first triage source (§3). The rate limiter is a separate
    control, so it is mocked out to let the guard's own
    thresholds trip."""

    @staticmethod
    def _allow_all(request, limit_key):
        return True, 0

    def test_actor_read_burst_raises_warning_alert(self, env, student,
                                                    monkeypatch):
        from academic.api import education_record_views as views
        monkeypatch.setattr(
            views, "check_rate_limit", self._allow_all)

        client = _client(student)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(SELF_URL).status_code == 200

        # Reading one's own record 50x trips the actor's
        # budget — and, on the self endpoint, the record's
        # budget too (same student). One alert per kind.
        alerts = AuditEvent.objects.filter(
            action="education_record.burst_alert")
        assert alerts.count() == 2
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}
        alert = alerts.get(metadata__kind="read_actor")
        assert alert.severity == "warning"
        assert alert.actor_id == student.id
        assert alert.target_id == str(student.id)
        assert (alert.metadata["count"]
                == ferpa_guard.ACCESS_BURST_THRESHOLD)
        assert (alert.metadata["threshold"]
                == ferpa_guard.ACCESS_BURST_THRESHOLD)
        assert (alert.metadata["window_seconds"]
                == ferpa_guard.ACCESS_WINDOW)
        assert "runbook" in alert.metadata

    def test_alert_latched_once_per_window(self, env, student,
                                            monkeypatch):
        from academic.api import education_record_views as views
        monkeypatch.setattr(
            views, "check_rate_limit", self._allow_all)

        client = _client(student)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD + 5):
            client.get(SELF_URL)

        # One burst — one alert per kind, not one per
        # request (55 reads would otherwise alert ~55x).
        alerts = AuditEvent.objects.filter(
            action="education_record.burst_alert")
        assert alerts.count() == 2
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}

    def test_student_read_burst_raises_alert(self, env, student):
        # Many distinct officials reading one student's record
        # is the classic snooping pattern. Each official has
        # their own rate-limit bucket, so no mocking needed.
        admins = [
            _user(f"ersnoop{i}", "institution_admin", is_staff=True)
            for i in range(ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)
        ]
        for admin in admins:
            assert _client(admin).get(
                STAFF_URL.format(student_id=student.id),
            ).status_code == 200

        alerts = AuditEvent.objects.filter(
            action="education_record.burst_alert")
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.metadata["kind"] == "read_student"
        assert alert.target_id == str(student.id)
        assert (alert.metadata["count"]
                == ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)

    def test_export_burst_raises_alert(self, env, student, tmp_path,
                                        monkeypatch):
        from academic.api import education_record_views as views
        monkeypatch.setattr(settings, "BASE_DIR", str(tmp_path))
        monkeypatch.setattr(
            views, "check_rate_limit", self._allow_all)

        client = _client(student)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            assert client.post(SELF_URL).status_code == 201

        alerts = AuditEvent.objects.filter(
            action="education_record.burst_alert")
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.metadata["kind"] == "export"
        assert (alert.metadata["count"]
                == ferpa_guard.EXPORT_BURST_THRESHOLD)


# ── Printable PDF (?format=pdf, reportlab) ───────
class TestPdfFormat:
    """?format=pdf serves the same record as a printable PDF.

    The FERPA pipeline is unchanged: rate limit, access guard
    and audit logging all run before the PDF is rendered.
    """

    def test_self_pdf_served_as_attachment(self, env, student):
        response = _client(student).get(SELF_URL, {"format": "pdf"})

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF-")
        disposition = response["Content-Disposition"]
        assert "attachment" in disposition
        assert f"education-record-{student.id}.pdf" in disposition

    def test_pdf_read_is_ferpa_access_logged(self, env, student):
        _client(student).get(SELF_URL, {"format": "pdf"})

        event = AuditEvent.objects.filter(
            action="user.record_accessed",
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.metadata["scope"] == "self"
        assert event.metadata["format"] == "pdf"

    def test_pdf_read_is_rate_limited(self, env, student,
                                            monkeypatch):
        from academic.api import education_record_views as views

        def deny(request, limit_key):
            assert limit_key == "education_record_read"
            return False, 60

        monkeypatch.setattr(views, "check_rate_limit", deny)

        response = _client(student).get(SELF_URL, {"format": "pdf"})

        assert response.status_code == 429
        assert response.get("Retry-After") == "60"

    def test_pdf_read_burst_still_alerts(self, env, student,
                                                monkeypatch):
        from academic.api import education_record_views as views
        monkeypatch.setattr(
            views, "check_rate_limit", lambda r, k: (True, 0))

        client = _client(student)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(
                SELF_URL, {"format": "pdf"}).status_code == 200

        alerts = AuditEvent.objects.filter(
            action="education_record.burst_alert")
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}

    def test_staff_pdf_served_and_logged(self, env, instructor,
                                               student):
        response = _client(instructor).get(
            STAFF_URL.format(student_id=student.id),
            {"format": "pdf"},
        )

        assert response.status_code == 200
        assert response.content.startswith(b"%PDF-")
        event = AuditEvent.objects.filter(
            action="user.record_accessed",
            target_id=str(student.id),
        ).first()
        assert event.metadata["scope"] == "staff"
        assert event.metadata["format"] == "pdf"
        assert event.actor_id == instructor.id

    def test_staff_pdf_scope_enforced(self, env, student,
                                            other_student):
        response = _client(other_student).get(
            STAFF_URL.format(student_id=student.id),
            {"format": "pdf"},
        )
        assert response.status_code == 403

    def test_unknown_format_rejected(self, env, student):
        response = _client(student).get(SELF_URL, {"format": "docx"})
        assert response.status_code == 400

    def test_json_still_default(self, env, student):
        response = _client(student).get(SELF_URL)

        assert response.status_code == 200
        assert response["Content-Type"].startswith(
            "application/json")
        assert response.data["student"]["id"] == student.id


class TestPdfRenderer:
    """The reportlab renderer itself (pure function over the
    document dict). Tests render with uncompressed content
    streams so section content can be asserted directly."""

    @staticmethod
    def _render(document):
        from academic.services.education_record_pdf import (
            NumberedCanvas, render_education_record_pdf,
        )
        from reportlab.pdfgen import canvas as pdf_canvas

        class PlainCanvas(NumberedCanvas):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.setPageCompression(0)

        assert issubclass(PlainCanvas, pdf_canvas.Canvas)
        return render_education_record_pdf(
            document, canvasmaker=PlainCanvas)

    @staticmethod
    def _drawn_text(pdf: bytes) -> bytes:
        """Concatenate every text-show operator's string.

        reportlab may split one line into several ``Tj``
        runs, so a contiguous byte search can miss text
        that was plainly rendered — the drawn text is
        the concatenation of all ``(...) Tj`` literals
        (compression is off, so the stream is plain).
        """
        import re

        shown = re.findall(
            rb"\((?:[^()\\]|\\.)*\)\s*Tj", pdf)
        return b"".join(
            chunk[1:chunk.rindex(b")")]
            for chunk in shown
        ).replace(b"\\(", b"(").replace(
            b"\\)", b")").replace(b"\\\\", b"\\")

    def test_renders_all_sections(self, env, student):
        from academic.services import education_record_service as ers

        document = ers.build_education_record(student)
        pdf = self._render(document)

        assert pdf.startswith(b"%PDF-")
        # header / student block
        assert b"Education Record" in pdf
        assert b"Erstudent Tester" in pdf
        assert b"Aviatolms LMS" in pdf
        # academic summary
        assert b"3.67" in pdf  # GPA (A-)
        assert b"Credits earned" in pdf
        # transcript row
        assert b"Records 101" in pdf
        assert b"Fall 2026" in pdf
        assert b"A-" in pdf
        # grade history (audit trail keeps the draft v1)
        assert b"Grade History" in pdf
        # assessment submission
        assert b"Midterm Exam" in pdf
        assert b"76.00" in pdf
        # attendance: 3 meetings, 66.7%
        assert b"Attendance" in pdf
        assert b"66.7%" in pdf
        # receipts
        assert b"Submission Receipts" in pdf
        # FERPA footer with page numbering on every page
        assert b"CONFIDENTIAL" in pdf
        assert b"FERPA" in pdf
        assert re.search(rb"Page 1 of \d+", pdf)

    def test_renders_empty_record(self, other_student):
        from academic.services import education_record_service as ers

        document = ers.build_education_record(other_student)
        pdf = self._render(document)

        assert pdf.startswith(b"%PDF-")
        assert b"Education Record" in pdf
        assert b"No published grades on record." in pdf
        assert b"Not yet graded" in pdf

    def test_escapes_markup_in_cell_text(self):
        # Course titles with & / < must not break Paragraph
        # markup parsing (reportlab cells are XML-ish).
        document = {
            "generated_at": "2026-10-30T10:30:00",
            "student": {
                "id": "s-1", "email": "s@example.com",
                "first_name": "Ada", "last_name": "Lovelace",
                "full_name": "Ada Lovelace", "role": "student",
                "staff_id": None,
            },
            "transcript": [{
                "course_code": "X&Y", "course_title": "R&D <Adv>",
                "section": "01", "term": "Fall 2026", "credits": 3,
                "total_score": "95.00", "letter_grade": "A",
                "grading_scale": "standard",
                "published_at": None, "completion_date": None,
                "instructor": "Dr. <Script> & Co",
            }],
            "gpa": "4.00", "credits_earned": 3,
            "grade_records": [], "assessment_submissions": [],
            "attendance": {"summary": [], "sessions": []},
            "receipts": [],
        }
        pdf = self._render(document)
        # The markup was escaped for the Paragraph parser and
        # rendered back to the literal characters — the render
        # neither crashes on the markup nor leaks entity syntax.
        drawn = self._drawn_text(pdf)
        assert b"R&D" in drawn
        assert b"<Adv>" in drawn
        assert b"&amp;" not in drawn
        assert b"&lt;" not in drawn
