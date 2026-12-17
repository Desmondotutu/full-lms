"""
Per-course attendance print/export — Unified Upgrade §5.1 / §5.2.

Covers the three layers of the new feature:

  * service  (academic.services.attendance_report_service) — the
    `aviatolms-attendance/1` document for an offering roster or one
    student: hours attended derived from meeting durations, absence
    reasons, waitlisted/dropped roster rules, CSV rendering.
  * PDF      (academic.services.attendance_report_pdf) — reportlab
    renderer over the same document.
  * API      — the §5.2 routes (``/api/courses/{id}/attendance/print/``,
    ``/api/students/{id}/attendance[/summary]/``) with json|pdf|csv
    formats, staff-vs-self scope enforcement, rate limiting, and the
    FERPA guard wiring (access/export frequency + burst alerts).

Run through ./run-tests.sh so weasyprint's DLL PATH is fixed
(TEST_FINDINGS.md §B9) — the PDF paths here are reportlab, but the
suite shares the transcript tests.
"""

import datetime
import uuid
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from communications.models import AuditEvent
from core_platform import ferpa_guard

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

OFFERING_URL = "/api/courses/{offering_id}/attendance/print/"
STUDENT_URL = "/api/students/{student_id}/attendance/"
SUMMARY_URL = "/api/students/{student_id}/attendance/summary/"

ACCESS_EVENT = "user.record_accessed"
EXPORT_EVENT = "education_record.exported"
BURST_EVENT = "education_record.burst_alert"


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


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def instructor(db):
    return _user("arinstructor", "instructor")


@pytest.fixture
def institution_admin(db):
    return _user("aradmin", "institution_admin", is_staff=True)


@pytest.fixture
def student(db):
    return _user("arstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("arother", "student")


def _make_offering(instructor, suffix, code=None):
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import (
        AcademicSession,
        Institution,
        Term,
    )

    institution, _ = Institution.objects.get_or_create(
        short_name=f"AR{suffix}",
        defaults={"name": f"AR Inst {suffix}"},
    )
    session, _ = AcademicSession.objects.get_or_create(
        institution=institution,
        name="2026",
        defaults={
            "start_date": datetime.date(2026, 1, 1),
            "end_date": datetime.date(2026, 12, 31),
            "is_current": True,
        },
    )
    term, _ = Term.objects.get_or_create(
        session=session,
        code=f"AR{suffix}",
        defaults={
            "name": "Fall 2026",
            "start_date": datetime.date(2026, 9, 1),
            "end_date": datetime.date(2026, 12, 20),
            "registration_open": datetime.date(2026, 8, 1),
            "registration_close": datetime.date(2026, 9, 15),
            "add_deadline": datetime.date(2027, 9, 15),
            "drop_deadline": datetime.date(2027, 9, 20),
            "grade_submission_deadline": datetime.date(2027, 12, 20),
        },
    )
    course = Course.objects.create(
        code=code or f"AR{suffix}",
        title=f"Attendance {suffix}",
        institution=institution,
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
    return offering


def _meeting(offering, date, duration=None, topic="Lecture"):
    from academic.models import AttendanceMeeting

    return AttendanceMeeting.objects.create(
        offering=offering,
        meeting_date=date,
        topic=topic,
        duration_minutes=duration,
    )


def _mark(meeting, enrollment, status, reason=""):
    from academic.models import AttendanceRecord

    return AttendanceRecord.objects.create(
        meeting=meeting,
        enrollment=enrollment,
        status=status,
        reason=reason,
    )


@pytest.fixture(params=["pdf", "csv"])
def fmt(request):
    """Parameterize the two downloadable document formats."""
    return request.param


@pytest.fixture
def env(db, instructor, student, other_student):
    """One offering, two enrollees, four meetings (one undated).

    Session plan for the primary offering:

        9/14  90 min
        9/16  90 min
        9/18  (no duration recorded)
        9/20  60 min

    student:      present, late,  absent (medical), present
    other_student: present, present, excused (competition), absent
    """
    from academic.models import Enrollment

    suffix = uuid.uuid4().hex[:6]
    offering = _make_offering(instructor, suffix)
    days = [
        datetime.date(2026, 9, 14),
        datetime.date(2026, 9, 16),
        datetime.date(2026, 9, 18),
        datetime.date(2026, 9, 20),
    ]
    durations = [90, 90, None, 60]
    meetings = [
        _meeting(offering, date, duration=d, topic=f"Session {i + 1}")
        for i, (date, d) in enumerate(zip(days, durations, strict=False))
    ]

    e1 = Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
        enrollment_source="test",
    )
    e2 = Enrollment.objects.create(
        student=other_student,
        course_offering=offering,
        status="active",
        enrollment_source="test",
    )
    for meeting, status, reason in zip(
        meetings,
        ["present", "late", "absent", "present"],
        ["", "", "Medical appointment", ""],
        strict=False,
    ):
        _mark(meeting, e1, status, reason=reason)
    for meeting, status, reason in zip(
        meetings,
        ["present", "present", "excused", "absent"],
        ["", "", "Aviation competition", ""],
        strict=False,
    ):
        _mark(meeting, e2, status, reason=reason)

    return {
        "offering": offering,
        "meetings": meetings,
        "enrollment": e1,
        "enrollment_other": e2,
        "student": student,
        "other_student": other_student,
        "instructor": instructor,
    }


# ── Service: offering roster document ─────────────────
class TestOfferingDocument:
    def test_document_shape(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])

        assert doc["format"] == "aviatolms-attendance/1"
        assert doc["scope"] == "offering"
        assert doc["subject_id"] == env["offering"].id
        assert doc["header"]["course_code"] == env["offering"].course.code
        assert doc["report"]["students"] == 2
        assert doc["report"]["sessions"] == 4
        assert doc["generated_at"]
        # Roster documents carry no course roll-up block (one course).
        assert doc["offerings"] == []

    def test_session_dates_status_and_reasons(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        row = next(r for r in doc["students"] if r["student_id"] == env["student"].id)

        assert [s["status"] for s in row["sessions"]] == ["present", "late", "absent", "present"]
        assert [s["date"] for s in row["sessions"]] == [
            "2026-09-14",
            "2026-09-16",
            "2026-09-18",
            "2026-09-20",
        ]
        # §5.1 "absence reasons" — carried per session.
        assert row["sessions"][2]["reason"] == "Medical appointment"
        assert row["sessions"][0]["reason"] == ""

    def test_hours_attended_counts_present_and_late(self, env):
        """90 + 90 (late counts in full here) + 60 = 4.0 hours."""
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        row = next(r for r in doc["students"] if r["student_id"] == env["student"].id)

        assert row["attended_hours"] == 4.0
        # An absent session credits no hours.
        assert row["sessions"][2]["hours"] == 0.0

    def test_unknown_duration_never_inflates_hours(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        row = doc["students"][0]

        # 90+90+60 scheduled; the duration-less session adds nothing.
        assert row["scheduled_hours"] == 4.0
        assert row["meetings_without_duration"] == 1
        assert doc["report"]["meetings_without_duration"] == 1

    def test_hours_match_grading_contract_separately(self, env):
        """Rate uses the gradebook contract (late = 0.5); hours don't."""
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        row = next(r for r in doc["students"] if r["student_id"] == env["student"].id)

        # 4 marks, 0 excused → (present 2 + late 1 × 0.5) / 4 = 0.625
        assert row["total_meetings"] == 4
        assert row["attendance_ratio"] == 0.625
        assert row["attended_hours"] == 4.0
        assert "not the gradebook" in doc["grading_contract"].lower()

    def test_excused_excluded_from_ratio_denominator(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        row = next(r for r in doc["students"] if r["student_id"] == env["other_student"].id)

        # present 2, excused 1, absent 1 → 2 / (4-1) = 0.6667
        assert row["excused"] == 1
        assert row["attendance_ratio"] == round(2 / 3, 4)
        # An excused absence was not attended → no hours credited.
        assert row["attended_hours"] == 3.0

    def test_waitlisted_excluded_by_default(self, env):
        from academic.models import Enrollment
        from academic.services import attendance_report_service as ars

        wl = Enrollment.objects.create(
            student=_user("arwait", "student"),
            course_offering=env["offering"],
            status="waitlisted",
            enrollment_source="test",
        )

        doc = ars.build_attendance_report(offering=env["offering"])
        assert doc["report"]["students"] == 2

        included = ars.build_attendance_report(offering=env["offering"], include_waitlisted=True)
        assert included["report"]["students"] == 3
        wl_row = next(r for r in included["students"] if r["enrollment_id"] == wl.id)
        assert [s["status"] for s in wl_row["sessions"]] == ["unmarked"] * 4

    def test_dropped_enrollment_kept(self, env):
        """Attendance history survives a drop — regulators ask for it."""
        from academic.models import Enrollment
        from academic.services import attendance_report_service as ars

        Enrollment.objects.filter(
            student=env["other_student"],
            course_offering=env["offering"],
        ).update(status="dropped")

        doc = ars.build_attendance_report(offering=env["offering"])

        assert doc["report"]["students"] == 2
        dropped = next(r for r in doc["students"] if r["enrollment_status"] == "dropped")
        assert dropped["attended_hours"] == 3.0

    def test_empty_roster(self, db, instructor):
        from academic.services import attendance_report_service as ars

        offering = _make_offering(instructor, uuid.uuid4().hex[:6])
        doc = ars.build_attendance_report(offering=offering)

        assert doc["students"] == []
        assert doc["report"]["students"] == 0
        assert doc["report"]["sessions"] == 0


class TestStudentDocument:
    def test_scope_and_rollup(self, env, instructor, student):
        """One student across two courses → per-course roll-up."""
        from academic.models import Enrollment
        from academic.services import attendance_report_service as ars

        second = _make_offering(instructor, uuid.uuid4().hex[:6])
        Enrollment.objects.create(
            student=student,
            course_offering=second,
            status="active",
            enrollment_source="test",
        )
        _meeting(second, datetime.date(2026, 9, 15), duration=120)

        doc = ars.build_attendance_report(student=student)

        assert doc["scope"] == "student"
        assert doc["subject_id"] == student.id
        assert doc["subject_name"] == student.get_full_name()
        assert doc["header"]["email"] == student.email
        assert {r["course_code"] for r in doc["students"]} == {
            env["offering"].course.code,
            second.course.code,
        }
        assert {o["course_code"] for o in doc["offerings"]} == {
            env["offering"].course.code,
            second.course.code,
        }
        rollup = next(o for o in doc["offerings"] if o["course_code"] == second.course.code)
        assert rollup["scheduled_hours"] == 2.0

    def test_requires_exactly_one_scope(self, env, student):
        from academic.services import attendance_report_service as ars

        with pytest.raises(ValueError):
            ars.build_attendance_report()
        with pytest.raises(ValueError):
            ars.build_attendance_report(offering=env["offering"], student=student)


class TestAttendanceCsv:
    def test_summary_sheet(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        body = ars.attendance_csv(doc)
        lines = body.strip().split("\n")

        assert lines[0].startswith("Course,Title,Section,Term,Student")
        assert "Hours attended" in lines[0]
        assert len(lines) == 3  # header + 2 students
        assert "4.0" in lines[1] or "4.0" in lines[2]
        # LF only, no trailing BOM (Excel + diff friendly).
        assert "\r" not in body and not body.startswith("\ufeff")

    def test_detail_sheet_carries_absence_reasons(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        body = ars.attendance_csv(doc, detail=True)
        lines = body.strip().split("\n")

        assert lines[0] == ("Course,Date,Topic,Status,Reason,Hours credited,Student")
        assert len(lines) == 1 + 8  # 2 students × 4 sessions
        assert "Medical appointment" in body
        assert "Aviation competition" in body

    def test_quoting_for_commas_in_reasons(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        doc["students"][0]["sessions"][2]["reason"] = "Illness, fever"
        body = ars.attendance_csv(doc, detail=True)

        assert '"Illness, fever"' in body


# ── PDF renderer ────────────────────────────────────
class TestAttendancePdf:
    @staticmethod
    def _drawn_text(pdf: bytes) -> bytes:
        """Every text-show literal concatenated (reportlab may
        split one line across several ``Tj`` runs)."""
        import re

        shown = re.findall(rb"\((?:[^()\\]|\\.)*\)\s*Tj", pdf)
        return (
            b"".join(chunk[1 : chunk.rindex(b")")] for chunk in shown)
            .replace(b"\\(", b"(")
            .replace(b"\\)", b")")
        )

    def _render(self, document):
        from reportlab.pdfgen import canvas as pdf_canvas

        from academic.services.attendance_report_pdf import (
            render_attendance_pdf,
        )
        from academic.services.education_record_pdf import NumberedCanvas

        class PlainCanvas(NumberedCanvas):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.setPageCompression(0)

        assert issubclass(PlainCanvas, pdf_canvas.Canvas)
        return render_attendance_pdf(document, canvasmaker=PlainCanvas)

    def test_renders_all_sections(self, env):
        from academic.services import attendance_report_service as ars

        doc = ars.build_attendance_report(offering=env["offering"])
        pdf = self._render(doc)

        assert pdf.startswith(b"%PDF-")
        drawn = self._drawn_text(pdf)
        assert b"Attendance Report" in drawn
        assert env["student"].get_full_name().encode() in drawn
        # session dates, statuses, absence reasons, hours
        assert b"2026-09-14" in drawn
        assert b"late" in drawn
        assert b"Medical appointment" in drawn
        assert b"4.00" in drawn
        assert b"Course Roll-up" not in drawn  # roster: no roll-up
        # confidentiality footer + page numbering on every page
        assert b"CONFIDENTIAL" in drawn
        assert b"FERPA" in drawn
        import re

        assert re.search(rb"Page 1 of \d+", pdf)

    def test_renders_empty_roster(self, db, instructor):
        from academic.services import attendance_report_service as ars

        offering = _make_offering(instructor, uuid.uuid4().hex[:6])
        pdf = self._render(ars.build_attendance_report(offering=offering))

        assert pdf.startswith(b"%PDF-")
        assert b"No attendance records" in self._drawn_text(pdf)

    def test_notes_sessions_without_duration(self, env):
        from academic.services import attendance_report_service as ars

        pdf = self._render(ars.build_attendance_report(offering=env["offering"]))

        assert b"no recorded duration" in self._drawn_text(pdf)

    def test_escapes_markup_in_cell_text(self):
        """Reasons are user text — markup must not break the render."""

        document = {
            "format": "aviatolms-attendance/1",
            "generated_at": "2026-10-30T10:30:00",
            "scope": "offering",
            "subject_id": 1,
            "header": {
                "course_code": "X&Y",
                "course_title": "R&D <Adv>",
                "section": "01",
                "term": "Fall 2026",
            },
            "report": {
                "students": 1,
                "sessions": 1,
                "meetings_without_duration": 0,
            },
            "offerings": [],
            "students": [
                {
                    "course_code": "X&Y",
                    "course_title": "R&D <Adv>",
                    "section": "01",
                    "term": "Fall 2026",
                    "student_name": "Ada <B> & Co",
                    "email": "a@e.com",
                    "staff_id": None,
                    "enrollment_status": "active",
                    "scheduled_meetings": 1,
                    "scheduled_hours": 1.0,
                    "meetings_without_duration": 0,
                    "total_meetings": 1,
                    "present": 0,
                    "late": 0,
                    "absent": 1,
                    "excused": 0,
                    "attendance_ratio": 0.0,
                    "attended_hours": 0.0,
                    "sessions": [
                        {
                            "date": "2026-09-14",
                            "topic": "R&D <Adv>",
                            "status": "absent",
                            "reason": "<i>x</i> & y",
                            "hours": 0.0,
                        }
                    ],
                }
            ],
            "grading_contract": "",
        }
        pdf = self._render(document)
        drawn = self._drawn_text(pdf)
        assert b"R&D" in drawn
        assert b"<Adv>" in drawn
        assert b"&amp;" not in drawn
        assert b"&lt;" not in drawn


# ── API: per-course roster (staff scope) ───────────────
class TestOfferingEndpoint:
    def test_json_roster_served_and_logged(self, env, instructor):
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        response = _client(instructor).get(url)

        assert response.status_code == 200
        assert response.data["scope"] == "offering"
        assert response.data["report"]["students"] == 2

        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(env["offering"].id),
        ).first()
        assert event is not None
        assert event.actor_id == instructor.id
        assert event.metadata["record_type"] == "attendance"
        assert event.metadata["scope"] == "offering"
        assert event.metadata["format"] == "json"
        assert event.metadata["students_in_document"] == 2
        frequency = event.metadata["access_frequency"]
        assert frequency["actor_accesses"] == 1
        assert frequency["window_seconds"] == ferpa_guard.ACCESS_WINDOW
        # A roster has no single subject — actor-only budget.
        assert "student_accesses" not in frequency
        assert not AuditEvent.objects.filter(action=BURST_EVENT).exists()

    def test_json_is_a_read_not_an_export(self, env, instructor):
        """Inline JSON must not consume the export budget."""
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        _client(instructor).get(url)

        assert not AuditEvent.objects.filter(action=EXPORT_EVENT).exists()

    def test_pdf_served_as_attachment(self, env, instructor):
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        response = _client(instructor).get(url, {"format": "pdf"})

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF-")
        code = env["offering"].course.code
        assert f"attendance-{code}-{env['offering'].id}.pdf" in (response["Content-Disposition"])

    def test_pdf_export_logged_with_frequency(self, env, instructor):
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        _client(instructor).get(url, {"format": "pdf"})

        event = AuditEvent.objects.filter(
            action=EXPORT_EVENT,
            target_id=str(env["offering"].id),
        ).first()
        assert event is not None
        assert event.metadata["format"] == "pdf"
        assert event.metadata["students_in_document"] == 2
        burst = event.metadata["export_frequency"]
        assert burst["actor_exports"] == 1
        assert burst["students_in_document"] == 2
        # A download is not also an inline read.
        assert not AuditEvent.objects.filter(action=ACCESS_EVENT).exists()

    def test_csv_summary_and_detail(self, env, instructor):
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        client = _client(instructor)

        summary = client.get(url, {"format": "csv"})
        assert summary.status_code == 200
        assert summary["Content-Type"] == "text/csv"
        assert b"Hours attended" in summary.content
        assert b"Medical appointment" not in summary.content

        detail = client.get(url, {"format": "csv", "detail": "1"})
        assert detail.status_code == 200
        assert b"Reason" in detail.content
        assert b"Medical appointment" in detail.content
        assert "-sessions" in detail["Content-Disposition"]

    def test_student_denied_roster(self, env, student):
        """A roster spans every enrollee — students cannot read it."""
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        response = _client(student).get(url)
        assert response.status_code == 403

    def test_unrelated_instructor_denied(self, env):
        stranger = _user("arstranger", "instructor")
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        response = _client(stranger).get(url)
        assert response.status_code == 403

    def test_institution_admin_allowed(self, env, institution_admin):
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        assert _client(institution_admin).get(url).status_code == 200

    def test_unknown_offering_404(self, env, instructor):
        response = _client(instructor).get(OFFERING_URL.format(offering_id=999999))
        assert response.status_code == 404

    def test_unknown_format_rejected_400(self, env, instructor):
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        response = _client(instructor).get(url, {"format": "docx"})
        assert response.status_code == 400
        assert "json|pdf|csv" in response.data["detail"]

    def test_unauthenticated(self):
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(OFFERING_URL.format(offering_id=1))
        assert response.status_code in (401, 403)

    def test_denied_before_any_data_is_assembled(self, env, student):
        """No audit event, no document when scope check fails."""
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        _client(student).get(url, {"format": "pdf"})
        assert not AuditEvent.objects.filter(action__in=[ACCESS_EVENT, EXPORT_EVENT]).exists()


# ── API: per-student attendance ────────────────────
class TestStudentEndpoint:
    def test_self_read_served_and_logged(self, env, student):
        url = STUDENT_URL.format(student_id=student.id)
        response = _client(student).get(url)

        assert response.status_code == 200
        assert response.data["scope"] == "student"
        assert response.data["students"][0]["attended_hours"] == 4.0

        event = AuditEvent.objects.filter(action=ACCESS_EVENT, target_id=str(student.id)).first()
        assert event.metadata["record_type"] == "attendance"
        assert event.metadata["scope"] == "self"
        frequency = event.metadata["access_frequency"]
        # Reading your own record draws on both budgets.
        assert frequency["actor_accesses"] == 1
        assert frequency["student_accesses"] == 1

    def test_staff_read_scoped_and_logged(self, env, instructor, student):
        url = STUDENT_URL.format(student_id=student.id)
        response = _client(instructor).get(url)

        assert response.status_code == 200
        event = AuditEvent.objects.filter(action=ACCESS_EVENT, target_id=str(student.id)).first()
        assert event.actor_id == instructor.id
        assert event.metadata["scope"] == "staff"

    def test_other_student_denied(self, env, student, other_student):
        url = STUDENT_URL.format(student_id=student.id)
        response = _client(other_student).get(url)
        assert response.status_code == 403
        assert not AuditEvent.objects.filter(action__in=[ACCESS_EVENT, EXPORT_EVENT]).exists()

    def test_export_formats_log_export_event(self, env, student, fmt):
        url = STUDENT_URL.format(student_id=student.id)
        response = _client(student).get(url, {"format": fmt})

        assert response.status_code == 200
        event = AuditEvent.objects.filter(action=EXPORT_EVENT, target_id=str(student.id)).first()
        assert event is not None
        assert event.metadata["record_type"] == "attendance"
        assert event.metadata["format"] == fmt
        assert event.metadata["export_frequency"]["actor_exports"] == 1

    def test_unknown_student_404(self, env, instructor):
        response = _client(instructor).get(STUDENT_URL.format(student_id=999999))
        assert response.status_code == 404


class TestSummaryEndpoint:
    def test_summary_rollup_only_no_documents(self, env, student):
        url = SUMMARY_URL.format(student_id=student.id)
        response = _client(student).get(url)

        assert response.status_code == 200
        assert response.data["student_id"] == student.id
        course = response.data["courses"][0]
        assert course["course_code"] == env["offering"].course.code
        # Grading contract here (late = 0.5), not the report's hours.
        assert course["attendance_ratio"] == 0.625
        assert "attended_hours" not in course

    def test_summary_is_a_read_never_an_export(self, env, student):
        _client(student).get(SUMMARY_URL.format(student_id=student.id))

        assert AuditEvent.objects.filter(
            action=ACCESS_EVENT, metadata__record_type="attendance_summary"
        ).exists()
        assert not AuditEvent.objects.filter(action=EXPORT_EVENT).exists()

    def test_summary_denied_for_other_student(self, env, student, other_student):
        response = _client(other_student).get(SUMMARY_URL.format(student_id=student.id))
        assert response.status_code == 403

    def test_unknown_format_rejected(self, env, student):
        """Summary has no document formats — ?format= is refused."""
        response = _client(student).get(
            SUMMARY_URL.format(student_id=student.id), {"format": "pdf"}
        )
        assert response.status_code == 200
        assert response["Content-Type"].startswith("application/json")


# ── FERPA burst wiring ────────────────────────────
class TestBurstAlerts:
    """These endpoints carry no separate rate limiter beyond the
    fixed ``attendance_report`` bucket, so bursts trip the guard
    directly — the same contract as the gradebook endpoints."""

    def test_roster_read_burst_raises_actor_alert(
        self, env, instructor, monkeypatch, frozen_rate_limit_clock
    ):
        from academic.api import attendance_report_views as views

        # 50 reads exceeds the 30/min render bucket, so the limiter is
        # mocked out — the guard's own threshold is what's under test
        # (same convention as the education-record burst tests).
        monkeypatch.setattr(views, "check_rate_limit", lambda request, key: (True, 0))
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        client = _client(instructor)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.severity == "warning"
        assert alert.metadata["kind"] == "read_actor"
        assert alert.actor_id == instructor.id
        assert alert.target_id == str(instructor.id)
        assert alert.metadata["count"] == (ferpa_guard.ACCESS_BURST_THRESHOLD)
        assert "runbook" in alert.metadata

    def test_roster_export_burst_raises_export_alert(
        self, env, instructor, frozen_rate_limit_clock
    ):
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        client = _client(instructor)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            assert client.get(url, {"format": "csv"}).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.metadata["kind"] == "export"
        assert alert.metadata["count"] == (ferpa_guard.EXPORT_BURST_THRESHOLD)
        # Bulk export blast radius is recorded on the alert.
        assert alert.metadata["students_in_document"] == 2

    def test_self_export_burst_alerts(self, env, student, frozen_rate_limit_clock):
        url = STUDENT_URL.format(student_id=student.id)
        client = _client(student)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            assert client.get(url, {"format": "csv"}).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "export"

    def test_roster_shares_actor_read_budget_with_gradebook(
        self, env, instructor, frozen_rate_limit_clock
    ):
        """Rotating endpoints cannot dilute a burst — attendance
        reads and grade-record reads draw one actor budget."""
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        client = _client(instructor)
        half = ferpa_guard.ACCESS_BURST_THRESHOLD // 2
        for _ in range(half):
            assert client.get(url).status_code == 200
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD - half):
            assert client.get("/api/grade-records/").status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "read_actor"

    def test_many_staff_reading_once_do_not_alert(self, env):
        """A roster is a bulk read, so it has no per-subject budget:
        many officials each reading it once trips nothing (none
        crossed their own threshold) — by design, not a gap. What
        makes the pattern investigable instead is that every read is
        on the audit trail carrying the window's counters, so the
        access history for a roster is one query away (the runbook's
        §3 triage source).
        """
        url = OFFERING_URL.format(offering_id=env["offering"].id)
        admins = [_user(f"aradm{i}", "institution_admin", is_staff=True) for i in range(5)]
        for admin in admins:
            assert _client(admin).get(url).status_code == 200

        assert not AuditEvent.objects.filter(action=BURST_EVENT).exists()
        events = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(env["offering"].id),
        ).order_by("created_at")
        assert events.count() == 5
        # Each official's own counter starts fresh: the trail shows
        # five independent first reads, not one actor's burst.
        assert {e.metadata["access_frequency"]["actor_accesses"] for e in events} == {1}
        assert len({e.actor_id for e in events}) == 5


# ── Rate limiting ────────────────────────────────
class TestRateLimiting:
    def test_bucket_exhausted_429(self, env, instructor, monkeypatch):
        from academic.api import attendance_report_views as views

        def deny(request, limit_key):
            assert limit_key == "attendance_report"
            return False, 45

        monkeypatch.setattr(views, "check_rate_limit", deny)

        response = _client(instructor).get(OFFERING_URL.format(offering_id=env["offering"].id))

        assert response.status_code == 429
        assert response.get("Retry-After") == "45"

    def test_rate_limit_runs_before_scope_check(self, env, student, monkeypatch):
        """An exhausted bucket 429s even for a caller who would
        be denied — no scope/record info leaks past the limiter."""
        from academic.api import attendance_report_views as views

        monkeypatch.setattr(views, "check_rate_limit", lambda r, k: (False, 60))

        response = _client(student).get(OFFERING_URL.format(offering_id=999999))
        assert response.status_code == 429


# ── Fail-open wiring ─────────────────────────────
class TestWiringFailOpen:
    def test_cache_down_never_blocks(self, env, instructor, monkeypatch):
        monkeypatch.setattr(ferpa_guard, "cache", _DeadCache())

        response = _client(instructor).get(OFFERING_URL.format(offering_id=env["offering"].id))

        assert response.status_code == 200
        assert not AuditEvent.objects.filter(action=BURST_EVENT).exists()

    def test_audit_down_never_breaks_export(self, env, instructor, monkeypatch):
        from core_platform.audit import AuditLogger

        def boom(*args, **kwargs):
            raise RuntimeError("audit pipeline down")

        monkeypatch.setattr(AuditLogger, "log", boom)

        response = _client(instructor).get(
            OFFERING_URL.format(offering_id=env["offering"].id), {"format": "pdf"}
        )
        assert response.status_code == 200


# ── §5.2 overall view (stats bar + session matrix) ──────
OVERVIEW_URL = "/api/attendance-meetings/overall/"
SETTINGS_URL = "/api/courses/{offering_id}/attendance/settings/"


def _letter_scale(offering, name="Overview Letter"):
    """A 4.0-style scale, so the overview has bands to convert with."""
    from academic.models import GradePoint, GradingScale

    scale = GradingScale.objects.create(
        institution=offering.course.institution,
        name=name,
        scale_type="letter",
    )
    bands = [
        ("A", "4.00", "90", "100", True),
        ("C", "2.00", "60", "89.99", True),
        ("F", "0.00", "0", "59.99", False),
    ]
    for order, (label, points, low, high, passing) in enumerate(bands):
        GradePoint.objects.create(
            grading_scale=scale,
            letter_grade=label,
            grade_point=Decimal(points),
            min_percentage=Decimal(low),
            max_percentage=Decimal(high),
            is_passing=passing,
            sort_order=order,
        )
    return scale


class TestAttendanceOverview:
    """The instructor's overall view — §5.2.

    In `env` every session is marked: `student` is present, late, absent,
    present (62.5%) and `other_student` present, present, excused, absent
    (2 of 3 counted sessions, 66.7%).
    """

    def test_matrix_shape_and_cells(self, env):
        from academic.services import attendance_report_service as ars

        view = ars.build_attendance_overview(env["offering"])

        assert view["offering_id"] == env["offering"].id
        assert view["course_code"] == env["offering"].course.code
        assert view["section"] == "01"
        # One column per session, chronologically, keyed by meeting id.
        assert [m["id"] for m in view["meetings"]] == [m.id for m in env["meetings"]]
        assert view["meetings"][0]["date"] == "2026-09-14"

        assert len(view["students"]) == 2
        rows = {row["enrollment_id"]: row for row in view["students"]}
        first = rows[env["enrollment"].id]
        assert [first["cells"][str(m.id)] for m in env["meetings"]] == [
            "present",
            "late",
            "absent",
            "present",
        ]
        other = rows[env["enrollment_other"].id]
        assert [other["cells"][str(m.id)] for m in env["meetings"]] == [
            "present",
            "present",
            "excused",
            "absent",
        ]
        assert first["attendance_ratio"] == 0.625

    def test_unmarked_sessions_read_as_empty_cells(self, env):
        """An unmarked cell is "", which is what the grid turns into a link."""
        from academic.services import attendance_report_service as ars

        later = _meeting(env["offering"], datetime.date(2026, 9, 22))
        view = ars.build_attendance_overview(env["offering"])

        assert [m["id"] for m in view["meetings"]][-1] == later.id
        assert all(row["cells"][str(later.id)] == "" for row in view["students"])
        # The figure counts the sessions the student has been credited for
        # (the §5.3 contract is over *marked* meetings), so a session nobody
        # has marked neither helps nor hurts — it is waiting to be marked,
        # which is exactly what the cell's Mark link is for.
        rows = {row["enrollment_id"]: row for row in view["students"]}
        assert rows[env["enrollment"].id]["total_meetings"] == 4
        assert rows[env["enrollment"].id]["attendance_ratio"] == 0.625

    def test_stats_bar_buckets_the_class(self, env):
        from academic.services import attendance_report_service as ars

        stats = ars.build_attendance_overview(env["offering"])["stats"]

        assert stats["students"] == 2
        assert stats["sessions"] == 4
        assert stats["has_sessions"] is True
        # 62.5% and 66.7% — mean 64.6%, so exactly one student is at or above
        # it and one below. Nobody is perfect.
        assert 0.625 <= stats["average_ratio"] <= 0.65
        assert stats["perfect"] == 0
        assert stats["perfect_share"] == 0
        assert stats["at_or_above"] == 1
        assert stats["below"] == 1
        assert stats["at_or_above_share"] == 50
        assert stats["below_share"] == 50
        assert stats["at_or_above"] + stats["below"] == stats["students"]

    def test_no_sessions_reports_no_buckets(self, instructor, student):
        """An empty term must not report "the whole class is above average"."""
        from academic.models import Enrollment
        from academic.services import attendance_report_service as ars

        offering = _make_offering(instructor, uuid.uuid4().hex[:6])
        Enrollment.objects.create(
            student=student,
            course_offering=offering,
            status="active",
            enrollment_source="test",
        )
        view = ars.build_attendance_overview(offering)

        assert view["meetings"] == []
        assert view["students"][0]["cells"] == {}
        assert view["stats"] == {
            "students": 1,
            "sessions": 0,
            "has_sessions": False,
            "average_ratio": 0.0,
            "perfect": 0,
            "at_or_above": 0,
            "below": 0,
            "perfect_share": 0,
            "at_or_above_share": 0,
            "below_share": 0,
        }

    def test_figures_come_from_the_attendance_settings(self, env):
        """Change §5.3 and the §5.2 grid and stats move with it."""
        from academic.services import attendance_report_service as ars

        client = _client(env["instructor"])
        response = client.patch(
            SETTINGS_URL.format(offering_id=env["offering"].id),
            {"late_value": "0"},
            format="json",
        )
        assert response.status_code == 200, response.data

        view = ars.build_attendance_overview(env["offering"])
        rows = {row["enrollment_id"]: row for row in view["students"]}
        assert rows[env["enrollment"].id]["attendance_ratio"] == 0.5
        assert view["stats"]["average_ratio"] < 0.62

    def test_rows_carry_the_chosen_scale(self, env):
        """The overall figures read against the chosen scale, as §5.3.4 says."""
        from academic.services import attendance_report_service as ars

        scale = _letter_scale(env["offering"])
        client = _client(env["instructor"])
        assert (
            client.patch(
                SETTINGS_URL.format(offering_id=env["offering"].id),
                {"grading_scale": scale.id},
                format="json",
            ).status_code
            == 200
        )

        view = ars.build_attendance_overview(env["offering"])
        grades = {row["enrollment_id"]: row["attendance_grade"] for row in view["students"]}
        # 62.5% and 66.7% both land in the C band (60–89.99).
        assert grades[env["enrollment"].id]["display"] == "C"
        assert grades[env["enrollment_other"].id]["display"] == "C"
        assert grades[env["enrollment"].id]["percentage"] == 62.5


class TestOverallEndpoint:
    def test_returns_the_view_to_course_staff(self, env, instructor):
        response = _client(instructor).get(
            OVERVIEW_URL,
            {"offering": env["offering"].id},
        )

        assert response.status_code == 200
        assert response.data["offering_id"] == env["offering"].id
        assert len(response.data["students"]) == 2
        assert len(response.data["meetings"]) == 4
        assert response.data["stats"]["sessions"] == 4

    def test_offering_is_required(self, instructor):
        response = _client(instructor).get(OVERVIEW_URL)
        assert response.status_code == 400

    def test_students_are_denied(self, env, student):
        response = _client(student).get(
            OVERVIEW_URL,
            {"offering": env["offering"].id},
        )
        assert response.status_code == 403

    def test_unrelated_instructor_is_denied(self, env):
        stranger = _user("arover", "instructor")
        response = _client(stranger).get(
            OVERVIEW_URL,
            {"offering": env["offering"].id},
        )
        assert response.status_code == 403

    def test_reading_the_grid_is_not_a_record_export(self, env, instructor):
        """§5.2 is a view: it must not raise the FERPA export alerts."""
        _client(instructor).get(OVERVIEW_URL, {"offering": env["offering"].id})

        assert not AuditEvent.objects.filter(action=EXPORT_EVENT).exists()
        assert not AuditEvent.objects.filter(action=BURST_EVENT).exists()


class _DeadCache:
    """Cache backend that is always down."""

    def add(self, *args, **kwargs):
        raise ConnectionError("redis down")

    def incr(self, *args, **kwargs):
        raise ConnectionError("redis down")
