"""
Gradebook / transcript / progress-report FERPA guard wiring.

Extends the ferpa_guard burst-detection pattern
(core_platform.ferpa_guard — unit-tested in
tests/security/test_ferpa_guard.py) to the other
sensitive student-data read endpoints:

  * gradebook — grade-records list/retrieve,
    score-entries list/retrieve, and the
    score-entries scoring grid (students x components)
  * transcripts — student/transcript/ (self),
    student/transcript/{student_id}/ (staff view),
    student/export_csv/ (complete grades CSV export)
  * progress reports — progress-reports/offering/
    (student x content-item matrix)

Covers per-student access-frequency logging on the
audit events, the actor-only budget for bulk reads
(lists / matrices spanning many students), and burst
alerting end-to-end — including the shared actor
budget that keeps rotating endpoints from diluting
a burst. Unlike the education-record endpoints,
these carry no separate rate limiter: the guard is
the only control, so no rate-limit mocking is
needed for the burst tests.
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

GRADE_RECORDS_URL = "/api/grade-records/"
SCORE_ENTRIES_URL = "/api/score-entries/"
SCORING_GRID_URL = "/api/score-entries/scoring_grid/"
TRANSCRIPT_URL = "/api/student/transcript/"
TRANSCRIPT_FOR_URL = "/api/student/transcript/{student_id}/"
EXPORT_CSV_URL = "/api/student/export_csv/"
PROGRESS_URL = "/api/progress-reports/offering/"

ACCESS_EVENT = "user.record_accessed"
EXPORT_EVENT = "education_record.exported"
BURST_EVENT = "education_record.burst_alert"


# ── Fixtures & helpers ───────────────────────────────────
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
    return _user("gbinstructor", "instructor")


@pytest.fixture
def institution_admin(db):
    return _user("gbadmin", "institution_admin", is_staff=True)


@pytest.fixture
def student(db):
    return _user("gbstudent", "student")


@pytest.fixture
def env(db, instructor, student):
    """Offering + enrollment + published grade + component/score."""
    from academic.models.course import Course, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import (
        AcademicSession, Institution, Term,
    )
    from academic.models.gradebook import (
        AssessmentComponent, GradeRecord, ScoreEntry,
    )

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"GB Inst {suffix}", short_name=f"GB{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"GB{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2026, 9, 10),
        drop_deadline=datetime.date(2026, 9, 20),
        grade_submission_deadline=datetime.date(2026, 12, 20),
    )
    course = Course.objects.create(
        code=f"GB{suffix}", title="Gradebook 101",
        institution=inst, credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open", capacity=30,
    )
    Enrollment.objects.create(
        student=student, course_offering=offering,
        status="active", enrollment_source="test",
    )
    grade_record = GradeRecord.objects.create(
        student=student, course_offering=offering,
        total_score=Decimal("91.00"), letter_grade="A-",
        state="published", version=2,
        published_at=datetime.datetime(2026, 12, 15, 12, 0),
    )
    component = AssessmentComponent.objects.create(
        course_offering=offering, name="Midterm Exam",
        max_score=Decimal("100.00"), weight=Decimal("40.00"),
        order=1,
    )
    score_entry = ScoreEntry.objects.create(
        student=student, component=component,
        earned_score=Decimal("88.00"), status="graded",
    )
    return {
        "institution": inst, "term": term, "course": course,
        "offering": offering, "grade_record": grade_record,
        "component": component, "score_entry": score_entry,
        "student": student,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


def _stub_transcript_pdf(monkeypatch):
    """Swap the weasyprint renderer for a stub.

    Only the burst tests use it — they replay one endpoint
    50x, and 50 real PDF renders is the slow part, not the
    thing under test (audit events + counters behave the
    same either way). Serving tests render the real PDF;
    run this suite via ./run-tests.sh so the mingw64
    Pango/HarfBuzz DLLs shadow the stale GTK2 ones
    (TEST_FINDINGS.md §B9) — weasyprint segfaults without
    that PATH order.
    """
    monkeypatch.setattr(
        "academic.services.student_service."
        "TranscriptService.generate_pdf",
        staticmethod(lambda user: b"%PDF-1.4 stub transcript"),
    )


class _DeadCache:
    """Cache backend that is always down."""

    def add(self, *args, **kwargs):
        raise ConnectionError("redis down")

    def incr(self, *args, **kwargs):
        raise ConnectionError("redis down")


# ── Gradebook: grade-records ─────────────────────────────
class TestGradeRecordReads:
    def test_list_is_bulk_read_and_logged(self, env, instructor):
        response = _client(instructor).get(GRADE_RECORDS_URL)

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(instructor.id),
        ).first()
        assert event is not None
        assert event.actor_id == instructor.id
        assert event.metadata["record_type"] == "grade_record"
        assert event.metadata["scope"] == "bulk"
        frequency = event.metadata["access_frequency"]
        assert frequency["actor_accesses"] == 1
        assert frequency["window_seconds"] == ferpa_guard.ACCESS_WINDOW
        # A bulk read has no single student to attribute.
        assert "student_accesses" not in frequency
        # One read is far below the burst threshold.
        assert not AuditEvent.objects.filter(
            action=BURST_EVENT).exists()

    def test_list_with_student_filter_is_student_scoped(
            self, env, instructor, student):
        response = _client(instructor).get(
            GRADE_RECORDS_URL, {"student_id": student.id})

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.actor_id == instructor.id
        assert event.metadata["scope"] == "student"
        assert event.metadata["student_id"] == str(student.id)
        frequency = event.metadata["access_frequency"]
        assert frequency["actor_accesses"] == 1
        assert frequency["student_accesses"] == 1
        assert frequency["pair_accesses"] == 1

    def test_retrieve_is_record_scoped(self, env, instructor, student):
        response = _client(instructor).get(
            f"{GRADE_RECORDS_URL}{env['grade_record'].id}/")

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.metadata["scope"] == "record"
        assert event.metadata["grade_record_id"] == (
            env["grade_record"].id)
        assert event.metadata["letter_grade"] == "A-"
        assert (event.metadata["access_frequency"]
                ["pair_accesses"] == 1)

    def test_student_can_read_own_gradebook(self, env, student):
        # Students hold GRADEBOOK_VIEW — they can list
        # their own records.
        response = _client(student).get(
            GRADE_RECORDS_URL, {"student_id": student.id})

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(student.id),
        ).first()
        assert event.metadata["scope"] == "student"

    def test_retrieve_burst_alerts(self, env, instructor, student):
        url = f"{GRADE_RECORDS_URL}{env['grade_record'].id}/"
        client = _client(instructor)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}
        student_alert = [
            a for a in alerts
            if a.metadata["kind"] == "read_student"][0]
        assert student_alert.target_id == str(student.id)
        assert student_alert.severity == "warning"
        assert student_alert.metadata["count"] == (
            ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)
        assert student_alert.metadata["threshold"] == (
            ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)
        assert student_alert.metadata["window_seconds"] == (
            ferpa_guard.ACCESS_WINDOW)
        assert "runbook" in student_alert.metadata

    def test_list_burst_is_actor_only(self, env, instructor):
        # Lists span many students — only the actor's
        # own frequency can flag the burst.
        client = _client(instructor)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD + 5):
            assert client.get(GRADE_RECORDS_URL).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.metadata["kind"] == "read_actor"
        assert alert.target_id == str(instructor.id)
        assert alert.metadata["count"] == (
            ferpa_guard.ACCESS_BURST_THRESHOLD)

    def test_below_threshold_no_alert(self, env, instructor, student):
        url = f"{GRADE_RECORDS_URL}{env['grade_record'].id}/"
        client = _client(instructor)
        for _ in range(
                ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD - 1):
            assert client.get(url).status_code == 200

        assert not AuditEvent.objects.filter(
            action=BURST_EVENT).exists()

    def test_many_actors_on_one_student_alert(self, env, student):
        # The classic snooping pattern: many distinct
        # officials each read the same student's record.
        snoopers = [
            _user(f"gbsnoop{i}", "instructor")
            for i in range(ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)
        ]
        url = f"{GRADE_RECORDS_URL}{env['grade_record'].id}/"
        for snooper in snoopers:
            assert _client(snooper).get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.metadata["kind"] == "read_student"
        assert alert.target_id == str(student.id)
        assert alert.metadata["count"] == (
            ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)


# ── Gradebook: score-entries ─────────────────────────────
class TestScoreEntryReads:
    def test_list_is_bulk_read_and_logged(self, env, instructor):
        response = _client(instructor).get(SCORE_ENTRIES_URL)

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(instructor.id),
        ).first()
        assert event is not None
        assert event.metadata["record_type"] == "score_entry"
        assert event.metadata["scope"] == "bulk"
        assert (event.metadata["access_frequency"]
                ["actor_accesses"] == 1)

    def test_list_with_student_filter_is_student_scoped(
            self, env, instructor, student):
        response = _client(instructor).get(
            SCORE_ENTRIES_URL,
            {"student_id": student.id,
             "offering_id": env["offering"].id})

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.metadata["scope"] == "student"
        assert event.metadata["offering_id"] == (
            str(env["offering"].id))
        frequency = event.metadata["access_frequency"]
        assert frequency["student_accesses"] == 1
        assert frequency["pair_accesses"] == 1

    def test_retrieve_is_record_scoped(self, env, instructor, student):
        entry = env["score_entry"]
        response = _client(instructor).get(
            f"{SCORE_ENTRIES_URL}{entry.id}/")

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.metadata["scope"] == "record"
        assert event.metadata["score_entry_id"] == entry.id

    def test_student_can_read_own_scores(self, env, student):
        response = _client(student).get(
            SCORE_ENTRIES_URL, {"student_id": student.id})
        assert response.status_code == 200

    def test_scoring_grid_is_offering_bulk_read(self, env, instructor):
        response = _client(instructor).get(
            SCORING_GRID_URL, {"offering_id": env["offering"].id})

        assert response.status_code == 200
        assert response.data["offering_id"] == env["offering"].id
        assert {c["id"] for c in response.data["components"]} == {
            env["component"].id}
        assert {s["id"] for s in response.data["students"]} == {
            env["student"].id}
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(instructor.id),
        ).first()
        assert event is not None
        assert event.metadata["record_type"] == "score_grid"
        assert event.metadata["scope"] == "offering"
        assert event.metadata["offering_id"] == env["offering"].id
        assert (event.metadata["access_frequency"]
                ["actor_accesses"] == 1)

    def test_scoring_grid_requires_offering_id(self, env, instructor):
        response = _client(instructor).get(SCORING_GRID_URL)
        assert response.status_code == 400

    def test_retrieve_burst_alerts(self, env, instructor, student):
        url = f"{SCORE_ENTRIES_URL}{env['score_entry'].id}/"
        client = _client(instructor)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}

    def test_scoring_grid_burst_alerts(self, env, instructor):
        client = _client(instructor)
        params = {"offering_id": env["offering"].id}
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(
                SCORING_GRID_URL, params).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "read_actor"


# ── Transcripts ──────────────────────────────────────────
class TestTranscriptReads:
    def test_self_transcript_served_and_logged(self, env, student):
        response = _client(student).get(TRANSCRIPT_URL)

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF-")
        assert "attachment" in response["Content-Disposition"]

        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.actor_id == student.id
        assert event.metadata["record_type"] == "transcript"
        assert event.metadata["scope"] == "self"
        # Reading your own transcript counts against
        # both the actor's and the student's budgets.
        frequency = event.metadata["access_frequency"]
        assert frequency["actor_accesses"] == 1
        assert frequency["student_accesses"] == 1
        assert frequency["pair_accesses"] == 1

    def test_export_csv_served_and_logged(self, env, student):
        response = _client(student).get(EXPORT_CSV_URL)

        assert response.status_code == 200
        assert response["Content-Type"] == "text/csv"
        assert response.content

        event = AuditEvent.objects.filter(
            action=EXPORT_EVENT,
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.actor_id == student.id
        assert event.metadata["record_type"] == "grades_csv"
        assert event.metadata["scope"] == "self"
        frequency = event.metadata["export_frequency"]
        assert frequency["actor_exports"] == 1
        assert frequency["window_seconds"] == ferpa_guard.ACCESS_WINDOW

    def test_staff_transcript_served_and_logged(
            self, env, instructor, student):
        response = _client(instructor).get(
            TRANSCRIPT_FOR_URL.format(student_id=student.id))

        assert response.status_code == 200
        assert response.content.startswith(b"%PDF-")

        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(student.id),
        ).first()
        assert event is not None
        assert event.actor_id == instructor.id
        assert event.metadata["record_type"] == "transcript"
        assert event.metadata["scope"] == "staff"
        assert event.metadata["viewer_role"] == "instructor"
        assert (event.metadata["access_frequency"]
                ["pair_accesses"] == 1)

    def test_staff_transcript_unknown_student_404(self, env, instructor):
        response = _client(instructor).get(
            TRANSCRIPT_FOR_URL.format(student_id=999999))
        assert response.status_code == 404

    def test_self_transcript_burst_alerts(
            self, env, student, monkeypatch):
        _stub_transcript_pdf(monkeypatch)
        client = _client(student)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(TRANSCRIPT_URL).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}

    def test_staff_transcript_burst_alerts(
            self, env, instructor, student, monkeypatch):
        _stub_transcript_pdf(monkeypatch)
        client = _client(instructor)
        url = TRANSCRIPT_FOR_URL.format(student_id=student.id)
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(url).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert {a.metadata["kind"] for a in alerts} == {
            "read_actor", "read_student"}
        student_alert = [
            a for a in alerts
            if a.metadata["kind"] == "read_student"][0]
        assert student_alert.target_id == str(student.id)

    def test_export_csv_burst_alerts(self, env, student):
        client = _client(student)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            assert client.get(EXPORT_CSV_URL).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.metadata["kind"] == "export"
        assert alert.target_id == str(student.id)
        assert alert.metadata["count"] == (
            ferpa_guard.EXPORT_BURST_THRESHOLD)


# ── Progress reports ─────────────────────────────────────
class TestProgressReportReads:
    def test_offering_matrix_served_and_logged(self, env, instructor):
        response = _client(instructor).get(
            PROGRESS_URL, {"offering_id": env["offering"].id})

        assert response.status_code == 200
        event = AuditEvent.objects.filter(
            action=ACCESS_EVENT,
            target_id=str(instructor.id),
        ).first()
        assert event is not None
        assert event.actor_id == instructor.id
        assert event.metadata["record_type"] == "progress_report"
        assert event.metadata["scope"] == "offering"
        assert event.metadata["offering_id"] == env["offering"].id
        assert (event.metadata["access_frequency"]
                ["actor_accesses"] == 1)

    def test_missing_offering_id_rejected(self, env, instructor):
        response = _client(instructor).get(PROGRESS_URL)
        assert response.status_code == 400

    def test_unknown_offering_404(self, env, instructor):
        response = _client(instructor).get(
            PROGRESS_URL, {"offering_id": 999999})
        assert response.status_code == 404

    def test_student_denied_despite_course_view(self, env, student):
        # Students hold COURSE_VIEW but are not offering
        # staff — the matrix spans every enrollee.
        response = _client(student).get(
            PROGRESS_URL, {"offering_id": env["offering"].id})
        assert response.status_code == 403

    def test_unrelated_instructor_denied(self, env):
        stranger = _user("gbstranger", "instructor")
        response = _client(stranger).get(
            PROGRESS_URL, {"offering_id": 999999})
        assert response.status_code == 404

    def test_matrix_burst_alerts(self, env, instructor):
        client = _client(instructor)
        params = {"offering_id": env["offering"].id}
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            assert client.get(PROGRESS_URL, params).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "read_actor"


# ── Shared actor budget ──────────────────────────────────
class TestSharedActorBudget:
    """The actor's read budget is shared across every
    guarded endpoint — guard_record_bulk_access draws
    on the same actor_read bucket as per-student reads,
    so rotating endpoints cannot dilute a burst."""

    def test_rotating_endpoints_cannot_dilute_burst(
            self, env, instructor, monkeypatch, frozen_rate_limit_clock):
        _stub_transcript_pdf(monkeypatch)
        client = _client(instructor)
        half = ferpa_guard.ACCESS_BURST_THRESHOLD // 2
        # Half the budget on per-student transcript
        # reads (self), half on bulk grade-record list
        # reads — neither alone reaches the threshold.
        for _ in range(half):
            assert client.get(TRANSCRIPT_URL).status_code == 200
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD - half):
            assert client.get(GRADE_RECORDS_URL).status_code == 200

        alerts = AuditEvent.objects.filter(action=BURST_EVENT)
        assert alerts.count() == 1
        alert = alerts.first()
        assert alert.metadata["kind"] == "read_actor"
        assert alert.metadata["count"] == (
            ferpa_guard.ACCESS_BURST_THRESHOLD)


# ── Fail-open wiring ─────────────────────────────────────
class TestWiringFailOpen:
    """The guard and the audit logging must never break
    a read — same contract as the education-record
    pipeline."""

    def test_cache_down_never_blocks(self, env, instructor,
                                     monkeypatch):
        monkeypatch.setattr(ferpa_guard, "cache", _DeadCache())

        response = _client(instructor).get(GRADE_RECORDS_URL)

        assert response.status_code == 200
        # No alert storm while the cache is down.
        assert not AuditEvent.objects.filter(
            action=BURST_EVENT).exists()

    def test_audit_down_never_breaks_read(self, env, instructor,
                                          monkeypatch):
        from core_platform.audit import AuditLogger

        def boom(*args, **kwargs):
            raise RuntimeError("audit pipeline down")

        monkeypatch.setattr(AuditLogger, "log", boom)

        response = _client(instructor).get(GRADE_RECORDS_URL)

        assert response.status_code == 200


# ── Authentication ───────────────────────────────────────
class TestAuth:
    def test_unauthenticated_grade_records(self):
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(
            GRADE_RECORDS_URL)
        assert response.status_code in (401, 403)

    def test_unauthenticated_score_entries(self):
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(
            SCORE_ENTRIES_URL)
        assert response.status_code in (401, 403)

    def test_unauthenticated_transcript(self):
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(
            TRANSCRIPT_URL)
        assert response.status_code in (401, 403)

    def test_unauthenticated_progress_report(self):
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(PROGRESS_URL)
        assert response.status_code in (401, 403)
