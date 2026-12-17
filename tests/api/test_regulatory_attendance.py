"""
Sprint 27 — flight/simulator session attendance and the regulatory hours
return (Mapping §15.3 rows #17–19).

Rows #17 and #18 are about the *session* being a first-class training
object: a flight hour and a simulator hour are what a regulator counts,
and they have to come from somewhere a teacher actually marked. Row #19
is the return that reads them back.

What is pinned:

* a flight session credits its block time to present *and* late
  attendees, nothing to absent/excused;
* ground, flight and simulator hours are reported separately so the
  three reconcile;
* a session with no recorded duration credits no hours and is *counted*
  as unattributed — the report says its figure is incomplete instead of
  quietly under-reporting training time;
* the regulatory endpoint is staff-only and audits every read/export.
"""

from __future__ import annotations

import datetime
import uuid

import pytest
from django.utils import timezone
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
    return _user("rfinstr", "instructor")


@pytest.fixture
def student(db):
    return _user("rfstudent", "student")


@pytest.fixture
def setup(db, instructor, student):
    """Offering with one enrolled student and one flight meeting."""
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(name=f"RF Inst {suffix}", short_name=f"RF{suffix}")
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
        code=f"RF{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"RF{suffix}", title="Flight Training", institution=institution, credits=3
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor, status="open", capacity=30
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active", enrollment_source="test"
    )
    return {
        "offering": offering,
        "enrollment": enrollment,
        "course": course,
        "term": term,
    }


def _meeting(setup, instructor, *, session_type, minutes, days_ago=0):
    from academic.models import AttendanceMeeting

    return AttendanceMeeting.objects.create(
        offering=setup["offering"],
        session_type=session_type,
        meeting_date=timezone.now().date() - datetime.timedelta(days=days_ago),
        duration_minutes=minutes,
        created_by=instructor,
    )


def _mark(setup, instructor, meeting, status):
    from academic.services import attendance_service

    return attendance_service.mark_attendance(
        meeting=meeting,
        entries=[{"enrollment_id": setup["enrollment"].id, "status": status}],
        actor=instructor,
    )


class TestHoursSummary:
    def test_flight_session_credits_present_and_late_but_not_absent(self, setup, instructor):
        from academic.services import attendance_service

        flight = _meeting(setup, instructor, session_type="flight", minutes=90, days_ago=3)
        _mark(setup, instructor, flight, "present")
        summary = attendance_service.hours_summary(setup["enrollment"])
        assert summary["flight_hours"] == 1.5
        assert summary["sessions_attended"] == 1

        # A late student still flew the sortie.
        _mark(setup, instructor, flight, "late")
        assert attendance_service.hours_summary(setup["enrollment"])["flight_hours"] == 1.5

        # An absent student did not.
        _mark(setup, instructor, flight, "absent")
        absent = attendance_service.hours_summary(setup["enrollment"])
        assert absent["flight_hours"] == 0.0
        assert absent["sessions_attended"] == 0

    def test_ground_flight_and_simulator_hours_are_separated(self, setup, instructor):
        from academic.services import attendance_service

        for offset, (session_type, minutes) in enumerate(
            (("classroom", 60), ("briefing", 30), ("flight", 120), ("simulator", 45))
        ):
            # One meeting per date: a date is unique per offering by
            # design, so each session sits on its own day.
            _mark(
                setup,
                instructor,
                _meeting(
                    setup,
                    instructor,
                    session_type=session_type,
                    minutes=minutes,
                    days_ago=5 + offset,
                ),
                "present",
            )
        summary = attendance_service.hours_summary(setup["enrollment"])
        assert summary["flight_hours"] == 2.0
        assert summary["simulator_hours"] == 0.75
        assert summary["ground_hours"] == 1.5
        assert summary["total_hours"] == 4.25
        assert summary["hours_by_type"]["flight"]["sessions_attended"] == 1

    def test_session_without_duration_is_counted_not_guessed(self, setup, instructor):
        """No duration must never read as 'zero hours flown' silently."""
        from academic.services import attendance_service

        _mark(
            setup,
            instructor,
            _meeting(setup, instructor, session_type="flight", minutes=None, days_ago=1),
            "present",
        )
        _mark(
            setup,
            instructor,
            _meeting(setup, instructor, session_type="flight", minutes=60, days_ago=2),
            "present",
        )
        summary = attendance_service.hours_summary(setup["enrollment"])
        assert summary["flight_hours"] == 1.0
        assert summary["sessions_without_duration"] == 1
        assert summary["sessions_attended"] == 2

    def test_attendance_summary_includes_hours(self, setup, instructor):
        """The dashboard roll-up and the report read the same numbers."""
        from academic.services import attendance_service

        _mark(
            setup,
            instructor,
            _meeting(setup, instructor, session_type="simulator", minutes=120, days_ago=1),
            "present",
        )
        summary = attendance_service.attendance_summary(setup["enrollment"])
        assert summary["total_meetings"] == 1
        assert summary["simulator_hours"] == 2.0
        assert summary["attendance_ratio"] == 1.0

    def test_meeting_credited_hours_property(self, setup, instructor):
        assert (
            _meeting(
                setup, instructor, session_type="flight", minutes=90, days_ago=1
            ).credited_hours
            == 1.5
        )
        assert (
            _meeting(
                setup, instructor, session_type="flight", minutes=None, days_ago=2
            ).credited_hours
            is None
        )
        assert (
            _meeting(
                setup, instructor, session_type="simulator", minutes=30, days_ago=3
            ).is_training_session
            is True
        )
        assert (
            _meeting(
                setup, instructor, session_type="classroom", minutes=60, days_ago=4
            ).is_training_session
            is False
        )


class TestRegulatoryAttendanceReport:
    def _document(self, setup, instructor):
        from academic.services import attendance_service

        _mark(
            setup,
            instructor,
            _meeting(setup, instructor, session_type="flight", minutes=120, days_ago=1),
            "present",
        )
        _mark(
            setup,
            instructor,
            _meeting(setup, instructor, session_type="classroom", minutes=60, days_ago=2),
            "present",
        )
        return attendance_service.regulatory_attendance_report(offering=setup["offering"])

    def test_rows_and_totals(self, setup, instructor, student):
        document = self._document(setup, instructor)
        assert document["scope"] == "offering"
        assert document["totals"]["students"] == 1
        assert document["totals"]["flight_hours"] == 2.0
        assert document["totals"]["ground_hours"] == 1.0
        row = document["rows"][0]
        assert row["student_id"] == student.id
        assert row["flight_hours"] == 2.0
        assert row["sessions_attended"] == 2
        assert "sessions_without_duration" in document["totals"]

    def test_csv_matches_the_document(self, setup, instructor):
        from academic.services import attendance_service

        document = self._document(setup, instructor)
        csv_text = attendance_service.regulatory_attendance_csv(document)
        lines = csv_text.strip().splitlines()
        assert len(lines) == 2  # header + one candidate
        assert "Flight hours" in lines[0]
        assert "2.0" in lines[1]

    def test_endpoint_is_staff_only(self, setup, instructor, student):
        url = f"/api/courses/{setup['offering'].id}/attendance/regulatory/"
        denied = _client(student).get(url)
        assert denied.status_code in (403, 404)

        allowed = _client(instructor).get(url)
        assert allowed.status_code == 200, allowed.data
        assert allowed.data["format"] == "aviatolms-regulatory-attendance/1"

    def test_csv_export_is_audited(self, setup, instructor):
        from communications.models import AuditEvent

        url = f"/api/courses/{setup['offering'].id}/attendance/regulatory/?format=csv"
        response = _client(instructor).get(url)
        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/csv")
        assert AuditEvent.objects.filter(
            action="education_record.exported",
        ).exists()
