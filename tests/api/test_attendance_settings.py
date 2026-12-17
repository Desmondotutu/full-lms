"""
Attendance settings panel — INSTRUCTOR-COURSE-VIEW-SPEC §5.3.

Covers the three layers behind the panel:

  * model/service — the per-offering AttendancePolicy: the value each status
    counts for, whether excused sessions are counted, and the recalculation
    the panel promises on save.
  * API — ``GET/PATCH /api/courses/{id}/attendance/settings/``: defaults for
    an offering that has never opened the panel, persistence, validation
    (0–100, and excused counting with no excused value), staff-only access.
  * gradebook integration — "Use attendance as a grade" creates, reweights
    and removes the attendance column, and the column's scores move when the
    values do.
  * grading-scale conversion — the scale chosen in §5.3.4 is applied, not
    just stored: the same overall figure is reported as a letter, a grade
    point, Complete/Incomplete, or a percentage, and converting it never
    rewrites the figure itself.

The default path is deliberately pinned: an offering that never opens the
panel must keep the long-standing contract
``(present + late × 0.5) / (marked − excused)``.
"""

import datetime
import uuid
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser
from communications.models import AuditEvent

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

SETTINGS_URL = "/api/courses/{offering_id}/attendance/settings/"
POLICY_EVENT = "attendance.policy_updated"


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
    return _user("asinstructor", "instructor")


@pytest.fixture
def other_instructor(db):
    return _user("asother", "instructor")


@pytest.fixture
def student(db):
    return _user("asstudent", "student")


@pytest.fixture
def institution_admin(db):
    """Holds AUDIT_VIEW — the role that reads the admin audit trail."""
    return _user("asauditor", "institution_admin")


def _make_offering(instructor, suffix):
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import (
        AcademicSession,
        GradingScale,
        Institution,
        Term,
    )

    institution, _ = Institution.objects.get_or_create(
        short_name=f"AS{suffix}",
        defaults={"name": f"AS Inst {suffix}"},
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
        code=f"AS{suffix}",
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
    scale = GradingScale.objects.create(
        institution=institution,
        name=f"AS {suffix} Letter",
        scale_type="letter",
        is_default=True,
    )
    course = Course.objects.create(
        code=f"AS{suffix}",
        title=f"Attendance Settings {suffix}",
        institution=institution,
        credits=3,
        grading_scale=scale,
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


def _enroll(student, offering):
    from academic.models import Enrollment

    return Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
        enrollment_source="test",
    )


def _meeting(offering, date):
    from academic.models import AttendanceMeeting

    return AttendanceMeeting.objects.create(
        offering=offering,
        meeting_date=date,
        topic="Session",
    )


def _mark(meeting, enrollment, status):
    from academic.models import AttendanceRecord

    return AttendanceRecord.objects.create(
        meeting=meeting,
        enrollment=enrollment,
        status=status,
    )


def _earned_for(offering, student):
    """The attendance column's score for one student, or None."""
    from academic.models.gradebook import ScoreEntry
    from academic.services.attendance_service import ATTENDANCE_COMPONENT_NAME

    entry = ScoreEntry.objects.filter(
        student=student,
        component__course_offering=offering,
        component__name=ATTENDANCE_COMPONENT_NAME,
    ).first()
    return entry.earned_score if entry else None


@pytest.fixture
def env(db, instructor, student):
    """One offering, one enrollee, two meetings marked present then late."""
    suffix = uuid.uuid4().hex[:6]
    offering = _make_offering(instructor, suffix)
    enrollment = _enroll(student, offering)
    first = _meeting(offering, datetime.date(2026, 9, 14))
    second = _meeting(offering, datetime.date(2026, 9, 16))
    _mark(first, enrollment, "present")
    _mark(second, enrollment, "late")
    return offering, enrollment, first, second


# ── defaults ────────────────────────────────────────────────────────────────


def test_defaults_are_the_historic_contract(db, instructor, student):
    """No policy row: 100 / 50 / 0, excused excluded, 10% column, on."""
    suffix = uuid.uuid4().hex[:6]
    offering = _make_offering(instructor, suffix)

    response = _client(instructor).get(SETTINGS_URL.format(offering_id=offering.id))
    assert response.status_code == 200
    settings = response.data["settings"]
    assert Decimal(settings["present_value"]) == Decimal("100")
    assert Decimal(settings["late_value"]) == Decimal("50")
    assert Decimal(settings["absent_value"]) == Decimal("0")
    assert settings["excused_value"] is None
    assert settings["include_excused"] is False
    assert settings["use_as_grade"] is True
    assert Decimal(settings["gradebook_weight"]) == Decimal("10")
    # Reading must not have written a row.
    from academic.models import AttendancePolicy

    assert not AttendancePolicy.objects.filter(offering=offering).exists()
    assert response.data["gradebook"]["exists"] is False


def test_grading_scale_menu_comes_from_the_institution(db, instructor):
    suffix = uuid.uuid4().hex[:6]
    offering = _make_offering(instructor, suffix)

    response = _client(instructor).get(SETTINGS_URL.format(offering_id=offering.id))
    assert response.status_code == 200
    scales = response.data["grading_scales"]
    assert len(scales) == 1
    assert scales[0]["name"] == f"AS {suffix} Letter"
    assert scales[0]["scale_type"] == "letter"
    assert scales[0]["scale_type_display"]
    # Unset resolves to the course's own scale, not to a hard-coded default.
    assert response.data["effective_grading_scale_id"] == offering.course.grading_scale_id


def test_student_cannot_read_the_panel(db, instructor, student):
    suffix = uuid.uuid4().hex[:6]
    offering = _make_offering(instructor, suffix)
    response = _client(student).get(SETTINGS_URL.format(offering_id=offering.id))
    assert response.status_code == 403


def test_other_instructor_cannot_change_settings(db, env, other_instructor):
    offering, _e, _m1, _m2 = env
    response = _client(other_instructor).patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"late_value": "10"},
        format="json",
    )
    assert response.status_code == 403


# ── saving ──────────────────────────────────────────────────────────────────


def test_patch_persists_values_and_audits(db, env):
    offering, _e, _m1, _m2 = env
    from academic.models import AttendancePolicy

    response = _client(offering.instructor).patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"late_value": "25", "gradebook_weight": "20"},
        format="json",
    )
    assert response.status_code == 200, response.data

    policy = AttendancePolicy.objects.get(offering=offering)
    assert policy.late_value == Decimal("25")
    assert policy.gradebook_weight == Decimal("20")
    assert policy.updated_by_id == offering.instructor_id

    # The trail records who changed which offering's values, and what they
    # were before — not just the new values.
    event = AuditEvent.objects.filter(action=POLICY_EVENT).latest("id")
    assert event.actor_id == offering.instructor_id
    assert event.target_type == "course_offering"
    assert event.target_id == str(offering.id)
    assert event.before_state["late_value"] == "50.00"
    assert event.after_state["late_value"] == "25.00"
    assert event.before_state["gradebook_weight"] == "10.00"
    assert event.after_state["gradebook_weight"] == "20.00"
    assert event.metadata["changes"] == {
        "late_value": {"from": "50.00", "to": "25.00"},
        "gradebook_weight": {"from": "10.00", "to": "20.00"},
    }
    assert offering.course.code in event.metadata["offering"]

    # Saving with "use as grade" on created the column at the saved weight.
    from academic.models.gradebook import AssessmentComponent

    component = AssessmentComponent.objects.get(
        course_offering=offering,
        name="Attendance",
    )
    assert component.weight == Decimal("20")


def test_audit_diffs_against_the_previous_save(db, env):
    """A second save reports "from" the value the first one left behind."""
    offering, _e, _m1, _m2 = env
    client = _client(offering.instructor)
    url = SETTINGS_URL.format(offering_id=offering.id)

    client.patch(url, {"late_value": "25"}, format="json")
    client.patch(url, {"late_value": "10"}, format="json")

    latest = AuditEvent.objects.filter(action=POLICY_EVENT).latest("id")
    assert latest.before_state["late_value"] == "25.00"
    assert latest.after_state["late_value"] == "10.00"
    assert latest.metadata["changes"] == {
        "late_value": {"from": "25.00", "to": "10.00"},
    }
    # Untouched fields are not reported as changed …
    assert "present_value" not in latest.metadata["changes"]
    # … but are still snapshotted, so the state can be reconstructed.
    assert latest.after_state["present_value"] == "100.00"


def test_admin_audit_trail_shows_the_offering_history(db, env, institution_admin):
    """The admin trail answers: who, which offering, when, from what to what."""
    offering, _e, _m1, _m2 = env
    _client(offering.instructor).patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"late_value": "25"},
        format="json",
    )

    trail = _client(institution_admin).get(
        "/api/audit/events/",
        {"action": POLICY_EVENT, "target_id": str(offering.id)},
    )
    assert trail.status_code == 200, trail.data
    assert trail.data["total"] == 1
    row = trail.data["results"][0]
    assert row["actor_email"] == offering.instructor.email
    assert row["target_type"] == "course_offering"
    assert row["target_id"] == str(offering.id)
    assert row["before_state"]["late_value"] == "50.00"
    assert row["after_state"]["late_value"] == "25.00"
    assert row["metadata"]["changes"]["late_value"] == {
        "from": "50.00",
        "to": "25.00",
    }
    assert offering.course.code in row["metadata"]["offering"]


def test_saved_values_drive_the_grade(db, env):
    """Late 50% scores 75 on present+late; late 0% scores 50."""
    offering, _e, _m1, _m2 = env
    client = _client(offering.instructor)

    client.patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"late_value": "50"},
        format="json",
    )
    assert _earned_for(offering, env[1].student) == Decimal("75.00")

    client.patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"late_value": "0"},
        format="json",
    )
    assert _earned_for(offering, env[1].student) == Decimal("50.00")


def test_include_excused_requires_a_value(db, env):
    offering, _e, _m1, _m2 = env
    response = _client(offering.instructor).patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"include_excused": True},
        format="json",
    )
    assert response.status_code == 400
    assert "excused_value" in response.data

    from academic.models import AttendancePolicy

    assert not AttendancePolicy.objects.filter(offering=offering).exists()


def test_excused_counts_once_included(db, instructor, student):
    """present + excused is 100% by default, 50% when excused counts as 0."""
    suffix = uuid.uuid4().hex[:6]
    offering = _make_offering(instructor, suffix)
    enrollment = _enroll(student, offering)
    _mark(_meeting(offering, datetime.date(2026, 9, 14)), enrollment, "present")
    _mark(_meeting(offering, datetime.date(2026, 9, 16)), enrollment, "excused")
    client = _client(instructor)
    url = SETTINGS_URL.format(offering_id=offering.id)

    client.patch(url, {"late_value": "50"}, format="json")
    assert _earned_for(offering, student) == Decimal("100.00")

    response = client.patch(
        url,
        {"include_excused": True, "excused_value": "0"},
        format="json",
    )
    assert response.status_code == 200, response.data
    assert _earned_for(offering, student) == Decimal("50.00")


def test_use_as_grade_off_removes_the_column_and_back_on_restores_it(db, env):
    offering, _e, _m1, _m2 = env
    from academic.models.gradebook import AssessmentComponent

    client = _client(offering.instructor)
    url = SETTINGS_URL.format(offering_id=offering.id)

    client.patch(url, {"use_as_grade": True}, format="json")
    assert AssessmentComponent.objects.filter(course_offering=offering, name="Attendance").exists()

    response = client.patch(url, {"use_as_grade": False}, format="json")
    assert response.status_code == 200, response.data
    assert not AssessmentComponent.objects.filter(
        course_offering=offering, name="Attendance"
    ).exists()
    assert response.data["gradebook"]["exists"] is False

    client.patch(url, {"use_as_grade": True}, format="json")
    assert AssessmentComponent.objects.filter(course_offering=offering, name="Attendance").exists()


def test_out_of_range_value_is_rejected(db, env):
    offering, _e, _m1, _m2 = env
    response = _client(offering.instructor).patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"present_value": "150"},
        format="json",
    )
    assert response.status_code == 400
    assert "present_value" in response.data


def test_blank_excused_is_allowed_while_excluded(db, env):
    """The spec's 'Excused = blank %' must be a legal saved state."""
    offering, _e, _m1, _m2 = env
    response = _client(offering.instructor).patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"excused_value": None},
        format="json",
    )
    assert response.status_code == 200, response.data
    assert response.data["settings"]["excused_value"] is None


def test_report_ratio_follows_the_panel(db, env):
    """The attendance report reads the same values, not a hard-coded 50%.

    The report computes its Attendance % from the already-loaded marks, so
    it cannot drift from the panel: both resolve the offering's policy and
    both fall back to the defaults that predate it.
    """
    offering, enrollment, _m1, _m2 = env  # one present, one late
    from academic.services import attendance_report_service
    from academic.services.attendance_service import attendance_summary

    def report_ratio():
        report = attendance_report_service.build_attendance_report(
            offering=offering,
        )
        return report["students"][0]["attendance_ratio"]

    # Defaults: (1 + 0.5) / 2 — the contract an untouched offering had.
    assert report_ratio() == 0.75

    response = _client(offering.instructor).patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"late_value": "0"},
        format="json",
    )
    assert response.status_code == 200, response.data

    assert report_ratio() == 0.5
    assert report_ratio() == attendance_summary(enrollment)["attendance_ratio"]


# ── grading-scale conversion (§5.3.4) ───────────────────────────────────────
#
# The `env` fixture marks one meeting present and one late, so every test here
# starts from the same overall figure: (100 + 50) / 2 = 75%.


def _scale(offering, name, scale_type):
    from academic.models import GradingScale

    return GradingScale.objects.create(
        institution=offering.course.institution,
        name=name,
        scale_type=scale_type,
    )


def _bands(scale, pairs):
    """Give a scale its bands: (letter, points, low %, high %, passing)."""
    from academic.models import GradePoint

    for order, (letter, points, low, high, passing) in enumerate(pairs):
        GradePoint.objects.create(
            grading_scale=scale,
            letter_grade=letter,
            grade_point=Decimal(points),
            min_percentage=Decimal(low),
            max_percentage=Decimal(high),
            is_passing=passing,
            sort_order=order,
        )
    return scale


LETTER_BANDS = [
    ("A", "4.00", "90", "100", True),
    ("C", "2.00", "70", "79.99", True),
    ("F", "0.00", "0", "69.99", False),
]


def _choose(client, offering, scale):
    return client.patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"grading_scale": scale.id},
        format="json",
    )


def test_letter_scale_converts_the_overall_figure(db, env):
    """Choosing Letter reports the figure as the band's letter, with its band."""
    offering, enrollment, _m1, _m2 = env
    from academic.services.attendance_service import attendance_summary

    letter = _bands(_scale(offering, "Letter", "letter"), LETTER_BANDS)
    assert (
        _choose(
            _client(offering.instructor),
            offering,
            letter,
        ).status_code
        == 200
    )

    grade = attendance_summary(enrollment)["attendance_grade"]
    assert grade["display"] == "C"
    assert grade["letter_grade"] == "C"
    assert grade["grade_point"] == "2.00"
    assert grade["is_passing"] is True
    assert grade["scale_type"] == "letter"
    assert grade["scale_name"] == "Letter"
    assert grade["band"] == {
        "min_percentage": "70.00",
        "max_percentage": "79.99",
    }
    # The percentage is never lost in the conversion.
    assert grade["percentage"] == 75.0


def test_a_student_with_no_sessions_has_no_figure(db, env):
    """Converting an absent figure reports an absent figure, not 0%.

    The education record hands ``None`` to the converter for a course with
    no recorded sessions (education_record_service). That is a statement
    that nothing has been marked, and answering it with a zero would invent
    a claim about the student; answering it with a crash would lose the
    export. The figure and everything derived from it stay ``None``.
    """
    offering, _enrollment, _m1, _m2 = env
    from academic.services.attendance_service import attendance_grade

    letter = _bands(_scale(offering, "Letter", "letter"), LETTER_BANDS)
    grade = attendance_grade(letter, None)
    assert grade["percentage"] is None
    assert grade["display"] is None
    assert grade["letter_grade"] is None
    assert grade["band"] is None
    assert grade["is_passing"] is None
    # The scale it would have been read against is still reported.
    assert grade["scale_name"] == "Letter"
    assert grade["scale_type"] == "letter"
    # No scale at all answers the same way.
    assert attendance_grade(None, None)["display"] is None


def test_points_and_complete_incomplete_scales_convert(db, env):
    """A points scale reports its grade point; completion reports the verdict."""
    offering, enrollment, _m1, _m2 = env
    from academic.services.attendance_service import attendance_summary

    client = _client(offering.instructor)

    points = _bands(
        _scale(offering, "Points", "custom"),
        [("MEETS", "3.00", "70", "100", True), ("BELOW", "0.00", "0", "69.99", False)],
    )
    _choose(client, offering, points)
    assert attendance_summary(enrollment)["attendance_grade"]["display"] == "3.00"

    completion = _bands(
        _scale(offering, "Completion", "pass_fail"),
        [("PASS", "1.00", "70", "100", True), ("FAIL", "0.00", "0", "69.99", False)],
    )
    _choose(client, offering, completion)
    grade = attendance_summary(enrollment)["attendance_grade"]
    assert grade["display"] == "Complete"
    assert grade["is_passing"] is True
    assert grade["letter_grade"] == "PASS"

    # The same scale has to answer the other way for a failing figure — an
    # attendance of 50% is an incomplete, not a quiet pass.
    patch = client.patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"late_value": "0"},
        format="json",
    )
    assert patch.status_code == 200, patch.data
    grade = attendance_summary(enrollment)["attendance_grade"]
    assert grade["display"] == "Incomplete"
    assert grade["is_passing"] is False
    assert grade["percentage"] == 50.0


def test_unsaved_scale_reads_the_course_scale_then_a_percentage(db, env):
    """No choice meets a band-less course scale: the figure stays a percentage.

    The panel's empty option is not a conversion it can perform on its own —
    until the course's own scale has bands, 75% reads as 75%. Bands on either
    the chosen scale or the course's scale are what turn it into a grade.
    """
    offering, enrollment, _m1, _m2 = env
    from academic.services.attendance_service import attendance_summary

    # The course's own scale is resolved — it is simply band-less, so there
    # is nothing to convert the figure into and it stays a percentage.
    grade = attendance_summary(enrollment)["attendance_grade"]
    assert grade["display"] == "75%"
    assert grade["letter_grade"] is None
    assert grade["scale_name"] == offering.course.grading_scale.name

    _bands(offering.course.grading_scale, LETTER_BANDS)
    grade = attendance_summary(enrollment)["attendance_grade"]
    assert grade["display"] == "C"
    assert grade["scale_name"] == offering.course.grading_scale.name


def test_converting_the_figure_does_not_rewrite_it(db, env):
    """The scale reads the figure; the recorded score stays the percentage.

    A letter cannot go into the weighted gradebook, so the column keeps the
    number the weights consume — the conversion is what the figure is
    *reported* as. Choosing a scale must therefore leave every earned score
    exactly where it was.
    """
    offering, enrollment, _m1, _m2 = env
    from academic.services.attendance_service import attendance_summary

    client = _client(offering.instructor)
    assert (
        _choose(
            client,
            offering,
            _bands(_scale(offering, "Letter", "letter"), LETTER_BANDS),
        ).status_code
        == 200
    )

    grade = attendance_summary(enrollment)["attendance_grade"]
    assert grade["display"] == "C"
    assert grade["percentage"] == 75.0
    assert attendance_summary(enrollment)["attendance_ratio"] == 0.75
    assert _earned_for(offering, enrollment.student) == Decimal("75.00")


def test_grid_rows_carry_the_converted_grade(db, env):
    """The instructor's meeting grid shows the figure in the chosen scale."""
    offering, enrollment, first, _m2 = env

    letter = _bands(_scale(offering, "Letter", "letter"), LETTER_BANDS)
    _choose(_client(offering.instructor), offering, letter)

    response = _client(offering.instructor).get(
        f"/api/attendance-meetings/{first.id}/grid/",
    )
    assert response.status_code == 200, response.data
    row = next(r for r in response.data["rows"] if r["enrollment_id"] == enrollment.id)
    assert row["attendance_grade"]["display"] == "C"
    assert row["attendance_grade"]["scale_name"] == "Letter"
    assert row["attendance_ratio"] == 0.75


def test_settings_api_returns_the_bands_the_picker_converts_with(db, env):
    """The panel can only show the conversion if the API sends the bands."""
    offering, *_ = env

    letter = _bands(_scale(offering, "Letter", "letter"), LETTER_BANDS)
    data = (
        _client(offering.instructor)
        .get(
            SETTINGS_URL.format(offering_id=offering.id),
        )
        .data
    )

    scale = next(s for s in data["grading_scales"] if s["id"] == letter.id)
    assert scale["scale_type"] == "letter"
    assert scale["scale_type_display"]
    assert [b["letter_grade"] for b in scale["grade_points"]] == ["A", "C", "F"]
    assert scale["grade_points"][0]["grade_point"] == "4.00"
    assert scale["grade_points"][0]["min_percentage"] == "90.00"


def test_roster_export_carries_the_converted_grade(db, env):
    """A registrar's roster reads the grade, beside the percentage."""
    import csv
    import io

    offering, _enrollment, _m1, _m2 = env
    from academic.services import attendance_report_service

    letter = _bands(_scale(offering, "Letter", "letter"), LETTER_BANDS)
    _choose(_client(offering.instructor), offering, letter)

    report = attendance_report_service.build_attendance_report(offering=offering)
    assert report["students"][0]["attendance_grade"]["display"] == "C"

    rows = list(csv.reader(io.StringIO(attendance_report_service.attendance_csv(report))))
    headers, first = rows[0], rows[1]
    assert first[headers.index("Attendance %")] == "75.0%"
    assert first[headers.index("Grade")] == "C"


def test_explicit_weight_on_resync_wins(db, env):
    """A resync with no weight keeps the panel's weight, not a hard-coded 10."""
    offering, _e, _m1, _m2 = env
    from academic.models.gradebook import AssessmentComponent
    from academic.services import attendance_service

    client = _client(offering.instructor)
    client.patch(
        SETTINGS_URL.format(offering_id=offering.id),
        {"gradebook_weight": "30"},
        format="json",
    )
    component = attendance_service.sync_to_gradebook(
        offering,
        actor=offering.instructor,
    )
    assert component.weight == Decimal("30")

    refreshed = AssessmentComponent.objects.get(pk=component.pk)
    assert refreshed.weight == Decimal("30")
