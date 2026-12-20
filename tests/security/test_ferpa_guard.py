"""
ferpa_guard unit tests — FERPA breach prevention
(docs/lms-upgrade/INCIDENT-RESPONSE-RUNBOOK.md §3).

Covers the guard itself (core_platform.ferpa_guard):
fixed-window access/export counters, burst alert
severity (WARNING, escalating to CRITICAL at 3x the
threshold), once-per-window alert latching (reset on
window rollover), and fail-open behavior when the
cache is unavailable — for per-student reads, bulk
reads (guard_record_bulk_access) and bulk exports
(guard_record_bulk_export, the roster PDF/CSV path).

Endpoint wiring is covered in
tests/api/test_education_record.py and
tests/api/test_attendance_report.py.
"""
import uuid

from accounts.models.custom_user import CustomUser
from communications.models import AuditEvent
from core_platform import ferpa_guard

BURST_ACTION = "education_record.burst_alert"


def _user(prefix, role="instructor"):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="TestPass123!",
        first_name=prefix.title(), last_name="Guard",
        role=role, is_active=True,
    )


class _DeadCache:
    """Cache backend that is always down."""

    def add(self, *args, **kwargs):
        raise ConnectionError("redis down")

    def incr(self, *args, **kwargs):
        raise ConnectionError("redis down")


# ── Counters ───────────────────────────────────────────
class TestAccessCounters:
    def test_counters_increment_per_call(self, db):
        actor = _user("fpactor")
        student = _user("fpstudent", "student")

        first = ferpa_guard.guard_record_access(actor, student)
        second = ferpa_guard.guard_record_access(actor, student)

        assert first["actor_accesses"] == 1
        assert first["student_accesses"] == 1
        assert first["pair_accesses"] == 1
        assert second["actor_accesses"] == 2
        assert second["student_accesses"] == 2
        assert second["pair_accesses"] == 2
        assert first["window_seconds"] == ferpa_guard.ACCESS_WINDOW

    def test_counters_reset_on_window_rollover(self, db, monkeypatch):
        actor = _user("fpactor")
        student = _user("fpstudent", "student")

        # Freeze the clock on one fixed window, then roll
        # into the next — the counter starts from zero.
        base = ferpa_guard.ACCESS_WINDOW * 100_000
        monkeypatch.setattr(
            ferpa_guard.time, "time", lambda: float(base))
        assert ferpa_guard.guard_record_access(
            actor, student)["actor_accesses"] == 1
        assert ferpa_guard.guard_record_access(
            actor, student)["actor_accesses"] == 2

        monkeypatch.setattr(
            ferpa_guard.time, "time",
            lambda: float(base + ferpa_guard.ACCESS_WINDOW))
        assert ferpa_guard.guard_record_access(
            actor, student)["actor_accesses"] == 1

    def test_export_counter_increments(self, db):
        actor = _user("fpactor")
        student = _user("fpstudent", "student")

        first = ferpa_guard.guard_record_export(actor, student)
        second = ferpa_guard.guard_record_export(actor, student)

        assert first["actor_exports"] == 1
        assert second["actor_exports"] == 2


# ── Burst alerts ───────────────────────────────────────
class TestBurstAlerts:
    def test_no_alert_below_threshold(self, db):
        actor = _user("fpactor")

        # Distinct students per read: only the actor's
        # own counter accumulates.
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD - 1):
            student = _user("fpstudent", "student")
            ferpa_guard.guard_record_access(actor, student)

        assert not AuditEvent.objects.filter(
            action=BURST_ACTION).exists()

    def test_actor_burst_alert_is_warning(self, db):
        actor = _user("fpactor")

        # Distinct students per read isolates the actor's
        # own burst budget (the student-burst budget is
        # covered by test_student_burst_alert).
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            student = _user("fpstudent", "student")
            ferpa_guard.guard_record_access(actor, student)

        alert = AuditEvent.objects.get(action=BURST_ACTION)
        assert alert.severity == "warning"
        assert alert.actor_id == actor.id
        assert alert.target_id == str(student.id)
        assert alert.metadata["kind"] == "read_actor"
        assert alert.metadata["count"] == ferpa_guard.ACCESS_BURST_THRESHOLD
        assert alert.metadata["threshold"] == ferpa_guard.ACCESS_BURST_THRESHOLD
        assert alert.metadata["window_seconds"] == ferpa_guard.ACCESS_WINDOW
        assert "runbook" in alert.metadata

    def test_alert_escalates_to_critical_at_triple_threshold(
            self, db, monkeypatch):
        actor = _user("fpactor")
        student = _user("fpstudent", "student")

        def fake_bucket(scope, *parts):
            if scope == "actor_read":
                return (ferpa_guard.ACCESS_BURST_THRESHOLD
                        * ferpa_guard.CRITICAL_MULTIPLE)
            return 1

        monkeypatch.setattr(ferpa_guard, "_bucket", fake_bucket)
        ferpa_guard.guard_record_access(actor, student)

        alert = AuditEvent.objects.get(action=BURST_ACTION)
        assert alert.severity == "critical"
        assert alert.metadata["count"] == (
            ferpa_guard.ACCESS_BURST_THRESHOLD
            * ferpa_guard.CRITICAL_MULTIPLE)

    def test_student_burst_alert(self, db):
        # Distinct actors, one student — the snooping
        # pattern. No single actor crosses their own
        # threshold; the student's does.
        student = _user("fpstudent", "student")
        actors = [
            _user(f"fpviewer{i}")
            for i in range(ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)
        ]
        for actor in actors:
            ferpa_guard.guard_record_access(actor, student)

        alert = AuditEvent.objects.get(action=BURST_ACTION)
        assert alert.metadata["kind"] == "read_student"
        assert alert.target_id == str(student.id)
        assert alert.metadata["count"] == (
            ferpa_guard.STUDENT_ACCESS_BURST_THRESHOLD)

    def test_export_burst_alert(self, db):
        actor = _user("fpactor")
        student = _user("fpstudent", "student")

        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            ferpa_guard.guard_record_export(actor, student)

        alert = AuditEvent.objects.get(action=BURST_ACTION)
        assert alert.metadata["kind"] == "export"
        assert alert.actor_id == actor.id
        assert alert.metadata["count"] == ferpa_guard.EXPORT_BURST_THRESHOLD

    def test_alert_latched_once_per_window(self, db):
        actor = _user("fpactor")

        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD + 10):
            student = _user("fpstudent", "student")
            ferpa_guard.guard_record_access(actor, student)

        # One burst — one alert, not one per request.
        assert AuditEvent.objects.filter(
            action=BURST_ACTION).count() == 1

    def test_latch_resets_on_window_rollover(self, db, monkeypatch):
        actor = _user("fpactor")
        base = ferpa_guard.ACCESS_WINDOW * 100_000

        monkeypatch.setattr(
            ferpa_guard.time, "time", lambda: float(base))
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            student = _user("fpstudent", "student")
            ferpa_guard.guard_record_access(actor, student)

        monkeypatch.setattr(
            ferpa_guard.time, "time",
            lambda: float(base + ferpa_guard.ACCESS_WINDOW))
        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            student = _user("fpstudent", "student")
            ferpa_guard.guard_record_access(actor, student)

        # A new window may alert again.
        assert AuditEvent.objects.filter(
            action=BURST_ACTION).count() == 2


# ── Fail-open ──────────────────────────────────────────
class TestFailOpen:
    def test_guard_fails_open_when_cache_down(self, db, monkeypatch):
        actor = _user("fpactor")
        student = _user("fpstudent", "student")
        monkeypatch.setattr(ferpa_guard, "cache", _DeadCache())

        # Never raises, never blocks — counts degrade to 1.
        counts = ferpa_guard.guard_record_access(actor, student)

        assert counts["actor_accesses"] == 1
        assert counts["student_accesses"] == 1
        assert counts["pair_accesses"] == 1
        # No alert storm while the cache is down.
        assert not AuditEvent.objects.filter(
            action=BURST_ACTION).exists()

    def test_export_guard_fails_open_when_cache_down(
            self, db, monkeypatch):
        actor = _user("fpactor")
        student = _user("fpstudent", "student")
        monkeypatch.setattr(ferpa_guard, "cache", _DeadCache())

        burst = ferpa_guard.guard_record_export(actor, student)

        assert burst["actor_exports"] == 1
        assert not AuditEvent.objects.filter(
            action=BURST_ACTION).exists()


# ── Bulk-read guard ───────────────────────────────
class TestBulkAccessCounters:
    """guard_record_bulk_access — list/matrix reads that
    span many students (no single student to attribute
    the read to, so only the actor's frequency counts).
    """

    def test_bulk_counters_increment_per_call(self, db):
        actor = _user("fpactor")

        first = ferpa_guard.guard_record_bulk_access(actor)
        second = ferpa_guard.guard_record_bulk_access(actor)

        assert first["actor_accesses"] == 1
        assert second["actor_accesses"] == 2
        assert first["window_seconds"] == ferpa_guard.ACCESS_WINDOW

    def test_bulk_counters_reset_on_window_rollover(
            self, db, monkeypatch):
        actor = _user("fpactor")

        base = ferpa_guard.ACCESS_WINDOW * 100_000
        monkeypatch.setattr(
            ferpa_guard.time, "time", lambda: float(base))
        assert ferpa_guard.guard_record_bulk_access(
            actor)["actor_accesses"] == 1

        monkeypatch.setattr(
            ferpa_guard.time, "time",
            lambda: float(base + ferpa_guard.ACCESS_WINDOW))
        assert ferpa_guard.guard_record_bulk_access(
            actor)["actor_accesses"] == 1


class TestBulkBurstAlerts:
    def test_bulk_read_burst_raises_actor_alert(self, db):
        actor = _user("fpactor")

        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD):
            ferpa_guard.guard_record_bulk_access(actor)

        alert = AuditEvent.objects.get(action=BURST_ACTION)
        assert alert.severity == "warning"
        assert alert.actor_id == actor.id
        # No single student owns a bulk read — the alert
        # targets the actor themselves.
        assert alert.target_id == str(actor.id)
        assert alert.metadata["kind"] == "read_actor"
        assert alert.metadata["count"] == ferpa_guard.ACCESS_BURST_THRESHOLD
        assert alert.metadata["threshold"] == ferpa_guard.ACCESS_BURST_THRESHOLD
        assert alert.metadata["window_seconds"] == ferpa_guard.ACCESS_WINDOW
        assert "runbook" in alert.metadata

    def test_bulk_budget_is_shared_with_per_student_reads(
            self, db):
        # Rotating endpoints cannot dilute a burst: the
        # bulk counter bucket is the same actor_read
        # bucket the per-student guard draws on. Half
        # the budget spent on single-record reads plus
        # half on bulk reads still crosses the line.
        actor = _user("fpactor")
        half = ferpa_guard.ACCESS_BURST_THRESHOLD // 2

        for _ in range(half):
            student = _user("fpstudent", "student")
            ferpa_guard.guard_record_access(actor, student)
        for _ in range(half):
            ferpa_guard.guard_record_bulk_access(actor)

        assert AuditEvent.objects.filter(
            action=BURST_ACTION).exists()

    def test_bulk_burst_latched_once_per_window(self, db):
        actor = _user("fpactor")

        for _ in range(ferpa_guard.ACCESS_BURST_THRESHOLD + 10):
            ferpa_guard.guard_record_bulk_access(actor)

        # One burst — one alert, not one per request.
        assert AuditEvent.objects.filter(
            action=BURST_ACTION).count() == 1


class TestBulkFailOpen:
    def test_bulk_guard_fails_open_when_cache_down(
            self, db, monkeypatch):
        actor = _user("fpactor")
        monkeypatch.setattr(ferpa_guard, "cache", _DeadCache())

        # Never raises, never blocks — counts degrade to 1.
        counts = ferpa_guard.guard_record_bulk_access(actor)

        assert counts["actor_accesses"] == 1
        assert counts["window_seconds"] == ferpa_guard.ACCESS_WINDOW
        # No alert storm while the cache is down.
        assert not AuditEvent.objects.filter(
            action=BURST_ACTION).exists()


# ── Bulk-export guard ───────────────────────────
class TestBulkExportCounters:
    """guard_record_bulk_export — downloadable documents that
    span many students (a roster PDF/CSV), so only the actor's
    export frequency is attributable.
    """

    def test_bulk_export_counters_increment_per_call(self, db):
        actor = _user("fpactor")

        first = ferpa_guard.guard_record_bulk_export(actor, 30)
        second = ferpa_guard.guard_record_bulk_export(actor, 30)

        assert first["actor_exports"] == 1
        assert second["actor_exports"] == 2
        # The blast radius is recorded, not used to gate.
        assert first["students_in_document"] == 30
        assert first["window_seconds"] == ferpa_guard.ACCESS_WINDOW

    def test_bulk_export_counters_reset_on_window_rollover(
            self, db, monkeypatch):
        actor = _user("fpactor")
        base = ferpa_guard.ACCESS_WINDOW * 100_000

        monkeypatch.setattr(
            ferpa_guard.time, "time", lambda: float(base))
        assert ferpa_guard.guard_record_bulk_export(
            actor)["actor_exports"] == 1

        monkeypatch.setattr(
            ferpa_guard.time, "time",
            lambda: float(base + ferpa_guard.ACCESS_WINDOW))
        assert ferpa_guard.guard_record_bulk_export(
            actor)["actor_exports"] == 1

    def test_no_alert_below_threshold(self, db):
        actor = _user("fpactor")

        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD - 1):
            ferpa_guard.guard_record_bulk_export(actor, 5)

        assert not AuditEvent.objects.filter(
            action=BURST_ACTION).exists()


class TestBulkExportAlerts:
    def test_bulk_export_burst_raises_export_alert(self, db):
        actor = _user("fpactor")

        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD):
            ferpa_guard.guard_record_bulk_export(actor, 12)

        alert = AuditEvent.objects.get(action=BURST_ACTION)
        assert alert.severity == "warning"
        assert alert.actor_id == actor.id
        # No single student owns a roster — the alert targets
        # the actor themselves.
        assert alert.target_id == str(actor.id)
        assert alert.metadata["kind"] == "export"
        assert alert.metadata["count"] == (
            ferpa_guard.EXPORT_BURST_THRESHOLD)
        assert alert.metadata["threshold"] == (
            ferpa_guard.EXPORT_BURST_THRESHOLD)
        # Blast radius on the alert: how many records one run took.
        assert alert.metadata["students_in_document"] == 12
        assert "runbook" in alert.metadata

    def test_bulk_export_budget_is_shared_with_single_exports(
            self, db):
        # The same dilution guard as bulk reads, on the export
        # side: roster exports and single-record exports draw one
        # actor budget, so alternating cannot dodge the burst.
        actor = _user("fpactor")
        student = _user("fpstudent", "student")
        half = ferpa_guard.EXPORT_BURST_THRESHOLD // 2

        for _ in range(half):
            ferpa_guard.guard_record_export(actor, student)
        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD - half):
            ferpa_guard.guard_record_bulk_export(actor, 1)

        alerts = AuditEvent.objects.filter(action=BURST_ACTION)
        assert alerts.count() == 1
        assert alerts.first().metadata["kind"] == "export"
        assert alerts.first().metadata["count"] == (
            ferpa_guard.EXPORT_BURST_THRESHOLD)

    def test_bulk_export_alert_escalates_to_critical(
            self, db, monkeypatch):
        actor = _user("fpactor")
        monkeypatch.setattr(
            ferpa_guard, "_bucket",
            lambda scope, *parts: (
                ferpa_guard.EXPORT_BURST_THRESHOLD
                * ferpa_guard.CRITICAL_MULTIPLE
                if scope == "actor_export" else 1))

        ferpa_guard.guard_record_bulk_export(actor, 40)

        alert = AuditEvent.objects.get(action=BURST_ACTION)
        assert alert.severity == "critical"

    def test_bulk_export_latched_once_per_window(self, db):
        actor = _user("fpactor")

        for _ in range(ferpa_guard.EXPORT_BURST_THRESHOLD + 10):
            ferpa_guard.guard_record_bulk_export(actor, 1)

        assert AuditEvent.objects.filter(
            action=BURST_ACTION).count() == 1


class TestBulkExportFailOpen:
    def test_bulk_export_guard_fails_open_when_cache_down(
            self, db, monkeypatch):
        actor = _user("fpactor")
        monkeypatch.setattr(ferpa_guard, "cache", _DeadCache())

        counts = ferpa_guard.guard_record_bulk_export(actor, 25)

        assert counts["actor_exports"] == 1
        assert counts["students_in_document"] == 25
        assert not AuditEvent.objects.filter(
            action=BURST_ACTION).exists()
