"""
Pytest fixtures for AviatoLMS test suite.

Supports two scenarios:
1. Pre-existing "test" schema with tables (Supabase cloud pre-seeded, or --reuse-db)
2. Fresh test database — creates the test tenant schema and runs migrations

Detection: queries pg_namespace to check if "test" schema exists AND has tables.
If yes, verifies the schema's applied migrations match the graph and syncs
any drift (suggested-feature 1.1); only a fully caught-up schema skips.
If no, creates the tenant and runs migrate_schemas --tenant.
"""
import logging

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection

logger = logging.getLogger(__name__)


def _reset_in_process_api_state():
    """Reset cross-test API state that used to live in Python memory.

    The login rate limiter and idempotency store are now cache-backed, so
    cache.clear() (above) resets them. The in-process dict stores were removed
    in the multi-worker fix (B3); this hook remains for any future module-level
    state and for LocMem-cache test runs.
    """
    from core_platform import api as core_api

    # Defensive: clear legacy dict stores if present (e.g. stale bytecode)
    for attr in ("_rate_limit_buckets", "_idempotency_store"):
        store = getattr(core_api, attr, None)
        if isinstance(store, dict):
            store.clear()


# ── Session-scoped DB setup ─────────────────────────────────────────────────

@pytest.fixture(scope="session")
def django_db_modify_db_settings():
    """Allow Django to create the test database."""
    pass


@pytest.fixture(scope="session")
def django_db_setup(django_db_modify_db_settings, django_db_blocker):
    """
    Set up test database for tenant-scoped tests.

    Detection logic:
    - Checks if "test" schema exists and has tables.
      If yes → schema is pre-seeded, skip all migrations.
    - Otherwise → create test tenant and migrate its schema.
    """
    with django_db_blocker.unblock():
        # Check if the test schema already has tables
        schema_ready = _schema_has_tables("test")

        # Suggested-feature 1.1: a schema with tables may still be MISSING
        # migrations added after it was last migrated (the original
        # "tables exist → skip everything" heuristic silently drifted).
        # Verify against the real migration graph and catch up if stale.
        if schema_ready:
            schema_ready = _schema_migrations_applied("test")
            if not schema_ready:
                _run_tenant_migrations()
        else:
            # Fresh DB — migrate shared apps, create test tenant + schema, migrate tenant
            call_command("migrate_schemas", "--shared", verbosity=0, interactive=False)

            from tenants.models import Tenant, Domain

            # Create the schema explicitly (Neon doesn't auto-create from Tenant.save())
            with connection.cursor() as cursor:
                cursor.execute("CREATE SCHEMA IF NOT EXISTS test")

            tenant = Tenant.objects.create(
                schema_name="test",
                subdomain="test",
                organization_name="Test Tenant",
                status="active",
                is_active=True,
            )
            Domain.objects.create(
                tenant=tenant,
                domain="test.localhost",
            )
            call_command("migrate_schemas", "--tenant", verbosity=0, interactive=False)


def _schema_has_tables(schema_name: str) -> bool:
    """Return True if the given schema exists and has at least one table."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS("
            "  SELECT 1 FROM pg_namespace n "
            "  JOIN pg_class c ON c.relnamespace = n.oid "
            "  WHERE n.nspname = %s AND c.relkind = 'r'"
            ")",
            [schema_name],
        )
        return cursor.fetchone()[0]


def _run_tenant_migrations() -> None:
    """Bring the test schema up to the full migration graph.

    Called when tables exist but applied migrations are behind the graph —
    replaces the old silent-drift behavior with an automatic catch-up.
    """
    call_command("migrate_schemas", "--tenant", verbosity=0, interactive=False)


def _schema_migrations_applied(schema_name: str) -> bool:
    """True when every migration node in the graph is recorded as applied.

    Reads django_migrations from the schema (search_path via django-tenants),
    then diffs the full migration graph against the applied set — the
    authoritative check suggested-feature 1.1 asks for instead of the old
    "tables exist" heuristic.
    """
    from django.db.migrations.loader import MigrationLoader

    try:
        connection.set_schema(schema_name)
        loader = MigrationLoader(connection)
        missing = set(loader.graph.nodes) - set(loader.applied_migrations)
        if missing:
            logger.info(
                "Test schema '%s' missing %d migration(s) (e.g. %s) — syncing.",
                schema_name, len(missing), sorted(missing)[:3],
            )
            return False
        return True
    except Exception:
        logger.exception(
            "Could not verify migration state for schema '%s'; "
            "falling back to sync.", schema_name,
        )
        return False
    finally:
        # Restore the search_path the rest of the session expects.
        connection.set_schema("test")


# ── Per-test fixtures ───────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def enable_db_access_for_all_tests(db):
    """Every test gets database access + sets search_path to test schema.

    Django-tenants tenant-scoped models (Institution, Course, Enrollment, etc.)
    have their tables in tenant schemas. We set search_path to 'test, public'
    so both tenant and shared tables are accessible. The TenantSyncRouter
    handles model routing transparently.
    """
    # Set the connection to include the test tenant schema in search_path.
    # This is idempotent and safe to call repeatedly.
    connection.set_schema("test")
    # Also ensure we always have public in the path for User, Tenant, Domain, etc.
    with connection.cursor() as cursor:
        cursor.execute("SET search_path TO test, public")


@pytest.fixture(autouse=True)
def clear_rate_limit_cache():
    """Clear DRF throttle counters between tests.

    The anon throttle ('60/hour') shares state across the whole test run via
    the configured cache backend, so tests that make many anonymous requests
    (login attempts, CSRF fetches) otherwise exhaust the budget and cause
    spurious 429s in later tests. Clearing the cache per test keeps each test
    independent regardless of execution order.
    """
    cache.clear()
    _reset_in_process_api_state()
    yield


# A fixed instant, deliberately not on a 60-second boundary, so the frozen
# window exercises the same `now % window` arithmetic a real clock would.
_FROZEN_RATE_LIMIT_NOW = 1_700_000_017


@pytest.fixture
def frozen_rate_limit_clock(monkeypatch):
    """
    Pin the clock the fixed-window rate limiters read.

    Both ``core_platform.api.check_rate_limit`` and
    ``core_platform.ferpa_guard._window_start`` derive their window from
    ``time.time()`` with a fixed alignment (``now - now % 60``). A test that
    fires more than sixty sequential requests can therefore *straddle a
    window boundary*: the counter key changes mid-run, the budget resets, and
    the request that was supposed to be refused is allowed. That makes the
    test pass or fail depending on what second of the minute it starts in —
    invisible on a fast run, flaky in a full suite.

    Freezing the clock keeps the real counter and the real arithmetic, and
    removes only the wall clock. The frozen module is injected into the two
    modules that read it rather than into :mod:`time` itself, so unrelated
    code keeps a ticking clock; monkeypatch restores it afterwards.
    """
    import types

    from core_platform import api as core_api
    from core_platform import ferpa_guard

    frozen = types.SimpleNamespace(
        time=lambda: _FROZEN_RATE_LIMIT_NOW,
        monotonic=lambda: _FROZEN_RATE_LIMIT_NOW,
    )
    monkeypatch.setattr(core_api, "time", frozen)
    monkeypatch.setattr(ferpa_guard, "time", frozen)
    return _FROZEN_RATE_LIMIT_NOW


@pytest.fixture
def request_factory():
    """Standard Django RequestFactory for view-level tests."""
    from django.test import RequestFactory
    return RequestFactory()


@pytest.fixture
def public_schema():
    """Ensure we're operating in the public schema."""
    connection.set_schema_to_public()
    return connection.schema_name


@pytest.fixture
def tenant_schema():
    """
    Activate the test tenant schema.

    Use this fixture in any test that interacts with tenant-scoped models
    (Institution, Course, Gradebook, etc.).
    """
    previous = connection.schema_name
    connection.set_schema("test")
    yield "test"
    connection.set_schema(previous)


@pytest.fixture
def tenant_test_schema():
    """Provide a test tenant schema name (used by isolation tests)."""
    return "test_tenant_isolation"


# ── Nightly pinned-clock mode ───────────────────────────────────────────────

# DRF's throttles capture `timer = time.time` as a class attribute. A builtin
# stored on a class does not bind when called (`self.timer()` -> `time.time()`),
# but a Python function does — and freezegun replaces that attribute with a
# Python function, so every throttled request dies with "fake_time() takes 0
# positional arguments but 1 was given". Wrapping the builtin in `staticmethod`
# keeps the call shape identical while making the attribute unrecognisable to
# the patch: throttling keeps using the real clock (infrastructure, not product
# time logic) and the rest of the app uses the pinned one.
def _defuse_throttle_clock_binding():
    import time

    try:
        from rest_framework.throttling import SimpleRateThrottle
    except Exception:  # pragma: no cover - DRF always present here
        return
    SimpleRateThrottle.timer = staticmethod(time.time)


_defuse_throttle_clock_binding()


def _nightly_clock_target():
    """Parse ``NIGHTLY_CLOCK=HH:MM`` into today's date at that local time."""
    import datetime as dt
    import os

    from django.utils import timezone

    raw = (os.environ.get("NIGHTLY_CLOCK") or "").strip()
    if not raw:
        return None
    try:
        hour, minute = (int(part) for part in raw.split(":", 1))
        if not (0 <= hour < 24 and 0 <= minute < 60):
            raise ValueError
    except Exception:
        raise RuntimeError(
            f"NIGHTLY_CLOCK must be HH:MM with 00-23:00-59, got {raw!r}"
        )
    return timezone.make_aware(
        dt.datetime.combine(timezone.localdate(), dt.time(hour, minute))
    )


@pytest.fixture(autouse=True)
def pinned_clock():
    """
    Opt-in clock pinning for the nightly off-hours run (``NIGHTLY_CLOCK=HH:MM``).

    The suite's wall-clock-dependent failures only surface at particular
    hours: the simulator board's teaching-day rollover at 20:00, the
    instructor declarations' 23:00 boundary, `now + N hours` straddling
    midnight, the maintenance records that only start at 06:00. A nightly
    run that merely happens late catches whichever of those its real hour
    trips; this pins the clock to the worst hour every night, so the whole
    class is exercised deterministically instead of by luck.

    ``tick=True`` starts every test at the pinned instant and lets the clock
    advance at real speed from there — intra-test monotonicity is preserved
    (`auto_now_add` ordering, throttle windows and cache timestamps all
    behave), while the *starting* wall clock is identical night after night.
    Regular runs and CI never set the variable and get the real clock; the
    runner is `nightly-tests.sh`.
    """
    target = _nightly_clock_target()
    if target is None:
        yield
        return

    from freezegun import freeze_time

    # pyotp's `now()` reads naive `datetime.now()` and converts with
    # `time.mktime` — the *machine's* local timezone (UTC+1 here), which
    # disagrees with Django's TIME_ZONE (UTC) the moment the clock is frozen:
    # the code is computed for an hour before the instant django_otp verifies
    # against, so every MFA test fails with "Invalid code". On a real clock
    # the naive-local round trip is self-consistent, which is why this only
    # shows up pinned. Reading aware UTC is what a real authenticator does.
    import datetime as dt

    import pyotp.totp as pyotp_totp

    _original_now = pyotp_totp.TOTP.now

    def _utc_now(self):
        return self.generate_otp(self.timecode(dt.datetime.now(dt.timezone.utc)))

    pyotp_totp.TOTP.now = _utc_now
    try:
        with freeze_time(target, tick=True):
            yield
    finally:
        pyotp_totp.TOTP.now = _original_now
