"""
Tests for the Suggested-Features implementation bundle.

Covers:
- 3.2 offering auto-freeze task + management command
- 4.2 course copy smart date shifting
- 4.3 grade-entry soft-locking
- 4.1 CSV gradebook export / diff / apply
- 3.1 async PDF batch job lifecycle (create → poll, FERPA gate)
- 5.3 audit chain nightly verify (valid + tampered)
- 5.1 AI provider health probe task

Factory-free: data objects are created directly (see the _make_* helpers),
matching the pattern in tests/api/test_viewsets.py.
"""
import datetime
import sys
from decimal import Decimal
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone as dj_tz

User = get_user_model()

TEST_DOMAIN = "test.localhost"  # tenant host the middleware resolves to "test"


# ── Helpers ────────────────────────────────────────────────────────────────

def _make_user(role: str, email: str = "test@aviatolms.com"):
    """Create a test user with the given role."""
    return User.objects.create(
        email=email,
        first_name="Test",
        last_name=role.title(),
        role=role,
        is_active=True,
    )


def _make_term(session):
    """Create a Term with future deadlines (same shape as test_viewsets)."""
    from academic.models import Term
    now = dj_tz.now().date()
    return _term(
        session, name="Fall 2025", code="F25",
        start_date=now, end_date=now + datetime.timedelta(days=120),
    )


def _term(session, *, name, code, start_date, end_date):
    """Create a Term filling registration/deadline fields from sane defaults."""
    from academic.models import Term
    start = start_date if isinstance(start_date, datetime.date) else dj_tz.now().date()
    end = end_date if isinstance(end_date, datetime.date) else start + datetime.timedelta(days=120)
    return Term.objects.create(
        session=session, name=name, code=code,
        start_date=start, end_date=end,
        registration_open=start - datetime.timedelta(days=30),
        registration_close=end,
        add_deadline=start + datetime.timedelta(days=14),
        drop_deadline=end + datetime.timedelta(days=7),
        grade_submission_deadline=end + datetime.timedelta(days=14),
    )


def _make_school():
    """Return (institution, session, term) with a future-safe term."""
    from academic.models import AcademicSession, Institution
    institution = Institution.objects.create(name="Test University", short_name="TU")
    session = AcademicSession.objects.create(
        institution=institution, name="2025-2026", code="AY25",
        start_date="2025-09-01", end_date="2026-06-15",
    )
    term = _make_term(session)
    return institution, session, term


def _offering(course, term, instructor=None, status="open", section="01"):
    from academic.models import CourseOffering
    return CourseOffering.objects.create(
        course=course, term=term, section=section,
        instructor=instructor, status=status,
    )


# ── 3.2 offering auto-freeze ────────────────────────────────────────────────

@pytest.mark.django_db
def test_freeze_offerings_for_ended_terms():
    from academic.models import Course, CourseOffering
    from academic.tasks import freeze_offerings_for_ended_terms

    instructor = _make_user("instructor")
    institution, session, _ = _make_school()
    # A term that ended well in the past (within grace period).
    ended_term = _term(
        session, name="Spring 2026", code="S26",
        start_date=datetime.date(2026, 1, 10),
        end_date=datetime.date(2026, 5, 20),
    )
    course = Course.objects.create(
        institution=institution, code="CS101", title="Intro", credits=3,
        level="undergraduate",
    )
    old_open = _offering(course, ended_term, instructor=instructor, status="open")
    old_draft = _offering(
        course, ended_term, instructor=instructor, status="draft", section="02",
    )
    summary = freeze_offerings_for_ended_terms(grace_days=7, now=dj_tz.now())
    old_open.refresh_from_db()
    old_draft.refresh_from_db()
    assert old_open.status == "complete"
    assert old_draft.status == "draft"  # drafts untouched
    assert summary["frozen_count"] == 1


@pytest.mark.django_db
def test_freeze_skip_recent_terms():
    from academic.models import Course, CourseOffering
    from academic.tasks import freeze_offerings_for_ended_terms

    institution, session, term = _make_school()
    course = Course.objects.create(
        institution=institution, code="CS102", title="Data Structures",
        credits=3, level="undergraduate",
    )
    offering = _offering(course, term, status="open")
    freeze_offerings_for_ended_terms(grace_days=7, now=dj_tz.now())
    offering.refresh_from_db()
    assert offering.status == "open"


@pytest.mark.django_db
def test_freeze_management_command_dry_run(capsys):
    from django.core.management import call_command

    call_command("freeze_completed_offerings", "--dry-run")
    out = capsys.readouterr().out
    assert "Dry run" in out


# ── 4.2 course copy date shifting ───────────────────────────────────────────

@pytest.mark.django_db
def test_course_copy_shifts_content_dates():
    from academic.models import ContentItem, Course, CourseModule
    from academic.services.course_copy_service import copy_course

    instructor = _make_user("instructor")
    institution, _session, _ = _make_school()
    old_term = _term(
        _session, name="Spring 2026", code="S26",
        start_date=datetime.date(2026, 1, 10),
        end_date=datetime.date(2026, 5, 20),
    )
    new_term = _term(
        _session, name="Fall 2026", code="F26",
        start_date=datetime.date(2026, 8, 24),
        end_date=datetime.date(2026, 12, 18),
    )
    course = Course.objects.create(
        institution=institution, code="CS103", title="AI", credits=3,
        level="undergraduate",
    )
    offering = _offering(course, old_term, instructor=instructor)
    module = CourseModule.objects.create(course=course, title="M1", order=1)
    release = dj_tz.make_aware(datetime.datetime(2026, 1, 15, 9, 0))
    ContentItem.objects.create(
        module=module, title="I1", content_type="rich_text", order=1,
        release_at=release,
    )

    # Cross-course copy duplicates content; same-course shares modules, so
    # copy into a different course via target_course to force duplication.
    other = Course.objects.create(
        institution=institution, code="CS104", title="Robotics", credits=3,
        level="undergraduate",
    )
    _new_offering, result = copy_course(
        source_offering=offering, target_term=new_term, target_course=other,
        actor=instructor,
    )
    shifted = ContentItem.objects.get(module__course=other, title="I1")
    expected = release + datetime.timedelta(days=(new_term.start_date - old_term.start_date).days)
    assert shifted.release_at == expected
    assert result.dates_shifted == 1


# ── 4.3 grade-entry soft-lock ───────────────────────────────────────────────

@pytest.mark.django_db
def test_grade_lock_acquire_release():
    from academic.services.grade_lock_service import (
        acquire_grade_lock, current_lock_holder, release_grade_lock,
    )

    cache.clear()
    assert acquire_grade_lock(offering_id=1, holder="user:1")
    assert not acquire_grade_lock(offering_id=1, holder="user:2")
    assert current_lock_holder(offering_id=1) == "user:1"
    release_grade_lock(offering_id=1, holder="user:2")  # wrong holder: no-op
    assert current_lock_holder(offering_id=1) == "user:1"
    release_grade_lock(offering_id=1, holder="user:1")
    assert current_lock_holder(offering_id=1) is None
    assert acquire_grade_lock(offering_id=1, holder="user:2")


@pytest.mark.django_db
def test_bulk_scores_409_when_locked():
    from academic.models import (
        AssessmentComponent, Course, CourseOffering, Enrollment,
    )
    from academic.services.grade_lock_service import acquire_grade_lock

    cache.clear()
    instructor = _make_user("instructor")
    institution, _session, term = _make_school()
    course = Course.objects.create(
        institution=institution, code="CS201", title="OS", credits=3,
        level="undergraduate",
    )
    offering = _offering(course, term, instructor=instructor)
    component = AssessmentComponent.objects.create(
        course_offering=offering, name="Midterm", max_score=100, weight=30,
        order=1,
    )
    student = _make_user("student", "stu1@x.edu")
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )

    from rest_framework.test import APIClient
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=instructor)

    # Another grader holds the lock
    acquire_grade_lock(offering_id=offering.id, holder="user:999")
    resp = client.post(
        "/api/score-entries/bulk_scores/",
        {"offering_id": offering.id,
         "scores": [{"student_id": student.id, "component_id": component.id,
                     "earned_score": "50"}]},
        format="json",
    )
    assert resp.status_code == 409

    # force bypasses the lock
    resp2 = client.post(
        "/api/score-entries/bulk_scores/",
        {"offering_id": offering.id, "force": "true",
         "scores": [{"student_id": student.id, "component_id": component.id,
                     "earned_score": "50"}]},
        format="json",
    )
    assert resp2.status_code == 200
    assert resp2.data["created"] == 1


@pytest.mark.django_db
def test_bulk_scores_free_path_still_works():
    from academic.models import (
        AssessmentComponent, Course, Enrollment,
    )

    instructor = _make_user("instructor")
    institution, _session, term = _make_school()
    course = Course.objects.create(
        institution=institution, code="CS202", title="Networks", credits=3,
        level="undergraduate",
    )
    offering = _offering(course, term, instructor=instructor)
    component = AssessmentComponent.objects.create(
        course_offering=offering, name="Quiz 1", max_score=100, weight=20,
        order=1,
    )
    student = _make_user("student", "stu2@x.edu")
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )

    from rest_framework.test import APIClient
    cache.clear()
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=instructor)
    resp = client.post(
        "/api/score-entries/bulk_scores/",
        {"offering_id": offering.id,
         "scores": [{"student_id": student.id, "component_id": component.id,
                     "earned_score": "88.5"}]},
        format="json",
    )
    assert resp.status_code == 200
    assert resp.data["created"] == 1


@pytest.mark.django_db
def test_grade_lock_is_reentrant_for_the_holder():
    """The same grader re-taking their own lock succeeds (toolbar Lock
    button must never turn into self-lockout on the next save)."""
    from academic.services.grade_lock_service import (
        acquire_grade_lock, current_lock_holder,
    )

    cache.clear()
    assert acquire_grade_lock(offering_id=42, holder="user:1")
    # Re-acquire by the SAME holder → still True (TTL refreshed).
    assert acquire_grade_lock(offering_id=42, holder="user:1")
    assert current_lock_holder(offering_id=42) == "user:1"
    # A different holder is still refused.
    assert not acquire_grade_lock(offering_id=42, holder="user:2")


@pytest.mark.django_db
def test_lock_status_get_endpoint():
    """GET /score-entries/lock/ reports holder + whether it is ours —
    the gradebook toolbar badge reads this."""
    from academic.models import Course
    from academic.services.grade_lock_service import acquire_grade_lock
    from rest_framework.test import APIClient

    cache.clear()
    instructor = _make_user("instructor")
    other = _make_user("instructor", "other2@x.edu")
    institution, _session, term = _make_school()
    course = Course.objects.create(
        institution=institution, code="CS404", title="ML", credits=3,
        level="undergraduate",
    )
    offering = _offering(course, term, instructor=instructor)

    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=instructor)

    # Free
    resp = client.get(f"/api/score-entries/lock/?offering_id={offering.id}")
    assert resp.status_code == 200
    assert resp.data == {"locked": False, "lock_holder": None, "mine": False}

    # Held by us
    acquire_grade_lock(offering_id=offering.id, holder=f"user:{instructor.id}")
    resp = client.get(f"/api/score-entries/lock/?offering_id={offering.id}")
    assert resp.data["locked"] is True
    assert resp.data["mine"] is True
    assert resp.data["lock_holder"] == f"user:{instructor.id}"

    # Another grader on the SAME course sees it as someone else's
    from academic.models import TeachingAssignment
    TeachingAssignment.objects.create(
        offering=offering, user=other, role="grader",
    )
    client2 = APIClient(SERVER_NAME=TEST_DOMAIN)
    client2.force_authenticate(user=other)
    resp = client2.get(f"/api/score-entries/lock/?offering_id={offering.id}")
    assert resp.data["locked"] is True
    assert resp.data["mine"] is False
    # …and POSTing their own lock gets a 409 carrying a human detail.
    resp = client2.post(
        "/api/score-entries/lock/", {"offering_id": offering.id}, format="json"
    )
    assert resp.status_code == 409
    assert resp.data["lock_holder"] == f"user:{instructor.id}"
    assert "editing grades" in resp.data["detail"]


@pytest.mark.django_db
def test_bulk_scores_keeps_an_explicit_lock_after_save():
    """Saving while holding the toolbar lock must not release it — the
    grader is still editing; only transient per-save locks are dropped."""
    from academic.models import AssessmentComponent, Course, Enrollment
    from academic.services.grade_lock_service import (
        acquire_grade_lock, current_lock_holder,
    )
    from rest_framework.test import APIClient

    cache.clear()
    instructor = _make_user("instructor")
    institution, _session, term = _make_school()
    course = Course.objects.create(
        institution=institution, code="CS405", title="AI", credits=3,
        level="undergraduate",
    )
    offering = _offering(course, term, instructor=instructor)
    component = AssessmentComponent.objects.create(
        course_offering=offering, name="Final", max_score=100, weight=50,
        order=1,
    )
    student = _make_user("student", "stu3@x.edu")
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )

    holder = f"user:{instructor.id}"
    assert acquire_grade_lock(offering_id=offering.id, holder=holder)

    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=instructor)
    resp = client.post(
        "/api/score-entries/bulk_scores/",
        {"offering_id": offering.id,
         "scores": [{"student_id": student.id, "component_id": component.id,
                     "earned_score": "77"}]},
        format="json",
    )
    assert resp.status_code == 200  # re-entrant: own lock never blocks us
    assert current_lock_holder(offering_id=offering.id) == holder  # kept!

    # Release through the API, then the lock is gone.
    resp = client.post(
        "/api/score-entries/unlock/", {"offering_id": offering.id}, format="json"
    )
    assert resp.status_code == 200
    assert current_lock_holder(offering_id=offering.id) is None


# ── 4.1 CSV gradebook export / diff / apply ─────────────────────────────────

@pytest.fixture
def gradebook_setup():
    from academic.models import (
        AssessmentComponent, Course, Enrollment,
    )
    instructor = _make_user("instructor")
    institution, _session, term = _make_school()
    course = Course.objects.create(
        institution=institution, code="CS301", title="DB", credits=3,
        level="undergraduate",
    )
    offering = _offering(course, term, instructor=instructor)
    comp1 = AssessmentComponent.objects.create(
        course_offering=offering, name="Midterm", max_score=100, weight=30,
        order=1,
    )
    comp2 = AssessmentComponent.objects.create(
        course_offering=offering, name="Final", max_score=100, weight=40,
        order=2,
    )
    s1 = _make_user("student", email="s1@x.edu")
    s2 = _make_user("student", email="s2@x.edu")
    Enrollment.objects.create(course_offering=offering, student=s1, status="active")
    Enrollment.objects.create(course_offering=offering, student=s2, status="active")
    return instructor, offering, comp1, comp2, s1, s2


@pytest.mark.django_db
def test_csv_export_and_diff_roundtrip(gradebook_setup):
    from academic.models import ScoreEntry
    from academic.services.gradebook_csv_service import (
        diff_gradebook_csv, export_gradebook_csv,
    )

    instructor, offering, comp1, comp2, s1, s2 = gradebook_setup
    ScoreEntry.objects.create(
        student=s1, component=comp1, earned_score=Decimal("80"),
        status="graded",
    )
    csv_text = export_gradebook_csv(offering=offering)
    assert "student_id" in csv_text and f"[id={comp1.id}]" in csv_text

    # Modify s1 comp1 to 90 and add s2 comp2 = 75
    lines = csv_text.strip().splitlines()
    header = lines[0].split(",")
    idx_c1 = next(i for i, h in enumerate(header) if f"[id={comp1.id}]" in h)
    idx_c2 = next(i for i, h in enumerate(header) if f"[id={comp2.id}]" in h)
    rows = [line.split(",") for line in lines[1:]]
    for row in rows:
        if row[0] == str(s1.id):
            row[idx_c1] = "90"
        if row[0] == str(s2.id):
            row[idx_c2] = "75"
    modified = "\n".join([",".join(header)] + [",".join(r) for r in rows])

    diff = diff_gradebook_csv(offering=offering, csv_text=modified)
    assert diff.updates == 1 and diff.creates == 1
    cell_map = {(c.student_id, c.component_id): c for c in diff.cells}
    assert cell_map[(s1.id, comp1.id)].current_score == "80.00"
    assert cell_map[(s1.id, comp1.id)].new_score == "90"
    assert cell_map[(s2.id, comp2.id)].action == "create"


@pytest.mark.django_db
def test_csv_apply_commits_reviewed_cells(gradebook_setup):
    from academic.models import ScoreEntry
    from academic.services.gradebook_csv_service import apply_gradebook_csv

    instructor, offering, comp1, comp2, s1, s2 = gradebook_setup
    result = apply_gradebook_csv(
        offering=offering,
        cells=[
            {"student_id": s1.id, "component_id": comp1.id, "earned_score": "92"},
            {"student_id": s2.id, "component_id": comp1.id, "earned_score": "999"},
        ],
        actor=instructor,
    )
    assert result.applied == 1
    assert result.rejected == 1  # 999 > max 100
    entry = ScoreEntry.objects.get(student=s1, component=comp1)
    assert entry.earned_score == Decimal("92")
    assert entry.graded_by == instructor


@pytest.mark.django_db
def test_csv_endpoints_auth_and_flow(gradebook_setup):
    instructor, offering, comp1, comp2, s1, s2 = gradebook_setup
    from rest_framework.test import APIClient
    cache.clear()
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=instructor)

    resp = client.get(f"/api/score-entries/csv_export/?offering_id={offering.id}")
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("text/csv")

    csv_text = resp.content.decode()
    resp2 = client.post(
        f"/api/score-entries/csv_diff/?offering_id={offering.id}",
        {"csv": csv_text},
        format="json",
    )
    assert resp2.status_code == 200
    assert resp2.data["updates"] == 0 and resp2.data["creates"] == 0


# ── 3.1 async PDF batch ─────────────────────────────────────────────────────

@pytest.mark.django_db
def test_batch_pdf_job_lifecycle_and_ferpa():
    from academic.models import Course, Enrollment
    from academic.services import pdf_batch_service as pbs

    instructor = _make_user("instructor")
    student = _make_user("student", email="s3@x.edu")
    institution, _session, term = _make_school()
    course = Course.objects.create(
        institution=institution, code="CS401", title="AI", credits=3,
        level="undergraduate",
    )
    offering = _offering(course, term)
    Enrollment.objects.create(
        course_offering=offering, student=student, status="active",
    )

    job = pbs.create_job(
        kind="education_record", requested_by_id=instructor.id,
        params={"student_ids": [student.id]},
    )
    assert job["status"] == "pending"

    # Simulate the worker
    pbs.update_job(
        job["job_id"], status="complete",
        download_url="/media/pdf_jobs/x.pdf",
    )
    fetched = pbs.get_job(job["job_id"])
    assert fetched["status"] == "complete"
    assert fetched["download_url"].endswith(".pdf")

    # Unknown job → None
    assert pbs.get_job("nonexistent") is None


@pytest.mark.django_db
def test_batch_pdf_endpoint_ferpa_gate():
    from rest_framework.test import APIClient

    instructor = _make_user("instructor")
    stranger = _make_user("student", email="far@x.edu")
    cache.clear()
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=instructor)

    resp = client.post(
        "/api/students/education-record/batch-pdf/",
        {"student_ids": [stranger.id]},
        format="json",
    )
    assert resp.status_code == 403


# ── 5.3 audit chain nightly verify ──────────────────────────────────────────

@pytest.mark.django_db
def test_audit_chain_verify_valid_and_tampered():
    from communications.models import AuditEvent
    from communications.tasks import verify_audit_chain
    from core_platform.audit import AuditLogger

    user = _make_user("tenant_admin")
    AuditLogger().log(
        actor=user, action="test.a", target_type="x", target_id="1",
    )
    AuditLogger().log(
        actor=user, action="test.b", target_type="x", target_id="1",
    )
    result = verify_audit_chain()
    assert result["valid"] is True
    # The schema is shared with the dev server, so it may already hold audit
    # rows from seeded/browser activity; only require our two to be verified.
    assert result["checked"] >= 2

    # Tamper with a row in place
    row = AuditEvent.objects.order_by("id").first()
    AuditEvent.objects.filter(pk=row.pk).update(actor_email="tamperer@evil.example")
    result2 = verify_audit_chain()
    assert result2["valid"] is False
    assert result2["unverified_payload"]


@pytest.mark.django_db
def test_audit_chain_tamper_task_logs_critical():
    from communications.models import AuditEvent
    from communications.tasks import verify_audit_chain_nightly
    from core_platform.audit import AuditLogger

    user = _make_user("tenant_admin")
    AuditLogger().log(actor=user, action="test.c", target_type="x", target_id="1")
    row = AuditEvent.objects.order_by("id").first()
    AuditEvent.objects.filter(pk=row.pk).update(action="forged.action")
    result = verify_audit_chain_nightly()
    assert result["valid"] is False
    verdicts = AuditEvent.objects.filter(
        action__in=("audit.trail_verified", "audit.trail_tampered"),
    )
    assert verdicts.filter(action="audit.trail_tampered").exists()
    assert verdicts.latest("id").severity == "critical"


# ── 5.1 AI provider health probe ────────────────────────────────────────────

@pytest.mark.django_db
def test_ai_provider_probe_reports_failures():
    from ai.models import AIProviderCredential
    from ai.tasks import probe_provider_health

    provider = AIProviderCredential(
        provider_type="openai", display_name="OpenAI Prod", enabled=True,
    )
    provider.set_api_key("sk-test-123", actor=None)
    provider.save()

    with mock.patch("httpx.Client", side_effect=Exception("network down")):
        result = probe_provider_health()
    provider.refresh_from_db()
    assert result["checked"] == 1
    assert result["failed"] == 1
    assert provider.last_check_ok is False
    assert "network down" in provider.last_check_message


@pytest.mark.django_db
def test_ai_provider_probe_success():
    from ai.models import AIProviderCredential
    from ai.tasks import probe_provider_health

    provider = AIProviderCredential(
        provider_type="anthropic", display_name="Anthropic", enabled=True,
    )
    provider.set_api_key("sk-ant-test", actor=None)
    provider.save()

    mock_instance = mock.MagicMock()
    mock_instance.head.return_value.status_code = 200
    mock_instance.__enter__.return_value = mock_instance
    with mock.patch("httpx.Client", return_value=mock_instance):
        result = probe_provider_health()
    provider.refresh_from_db()
    assert result["failed"] == 0
    assert provider.last_check_ok is True


# ── 1.2 audit severity triage filter ─────────────────────────────────────

@pytest.mark.django_db
def test_audit_events_severity_filter_accepts_list():
    from communications.models import AuditEvent
    from core_platform.audit import AuditLogger
    from rest_framework.test import APIClient

    user = _make_user("tenant_admin")
    logger = AuditLogger()
    logger.log(actor=user, action="sev.info.a", target_type="x", target_id="1")
    logger.log(
        actor=user, action="sev.warn.a", target_type="x", target_id="1",
        severity="warning",
    )
    logger.log(
        actor=user, action="sev.crit.a", target_type="x", target_id="1",
        severity="critical",
    )

    cache.clear()
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=user)

    # Default triage view: warning + critical only (runbook §3).
    resp = client.get("/api/audit/events/?severity=warning,critical")
    assert resp.status_code == 200
    actions = {r["action"] for r in resp.data["results"]}
    assert "sev.info.a" not in actions
    assert {"sev.warn.a", "sev.crit.a"} <= actions

    # Single severity still works (backwards compatible).
    resp2 = client.get("/api/audit/events/?severity=critical")
    assert resp2.status_code == 200
    assert {r["action"] for r in resp2.data["results"]} == {"sev.crit.a"}


# ── 5.2 per-tenant telemetry ─────────────────────────────────────────────

def test_telemetry_middleware_sets_contextvar_and_tags_span():
    from django.http import HttpResponse
    from core_platform import tenant_telemetry as tt

    span = mock.MagicMock()
    trace_mod = mock.MagicMock()
    trace_mod.get_current_span.return_value = span
    otel_mod = mock.MagicMock()
    otel_mod.trace = trace_mod

    seen = {}

    def inner(request):
        # Contextvar is live while the view runs.
        seen["schema"] = tt.get_active_tenant_schema()
        return HttpResponse("ok")

    request = mock.MagicMock()
    request.tenant.schema_name = "test"

    with mock.patch.dict(sys.modules, {"opentelemetry": otel_mod}):
        resp = tt.TenantTelemetryMiddleware(inner)(request)

    assert resp.status_code == 200
    assert seen["schema"] == "test"
    span.set_attribute.assert_called_once_with("tenant.schema_name", "test")
    # Unbound after the request — threads are reused across tenants.
    assert tt._active_schema.get() is None


def test_telemetry_middleware_without_otel_is_noop():
    from django.http import HttpResponse
    from core_platform import tenant_telemetry as tt

    # OpenTelemetry not installed → tag_current_span must swallow ImportError
    # and the request must still succeed.
    def inner(request):
        return HttpResponse("ok")

    request = mock.MagicMock()
    request.tenant.schema_name = "test"
    resp = tt.TenantTelemetryMiddleware(inner)(request)
    assert resp.status_code == 200


def test_sql_query_log_filter_stamps_tenant_id():
    import logging as pylogging
    from core_platform.tenant_telemetry import TenantSchemaLogFilter, use_tenant_schema, reset_tenant_schema

    record = pylogging.LogRecord(
        name="django.db.backends", level=pylogging.DEBUG,
        pathname=__file__, lineno=1, msg="SELECT 1", args=(), exc_info=None,
    )
    token = use_tenant_schema("test")
    try:
        assert TenantSchemaLogFilter().filter(record) is True
        assert record.tenant_id == "test"
        assert record.tenant_schema == "test"
    finally:
        reset_tenant_schema(token)

    # Contextvar unbound → falls back to the connection's search path
    # (django-tenants keeps it accurate outside HTTP too).
    from django.db import connection
    record2 = pylogging.LogRecord(
        name="django.db.backends", level=pylogging.DEBUG,
        pathname=__file__, lineno=1, msg="SELECT 2", args=(), exc_info=None,
    )
    assert TenantSchemaLogFilter().filter(record2) is True
    assert record2.tenant_id == connection.schema_name
