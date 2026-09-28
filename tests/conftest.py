"""
Pytest fixtures for AviatoLMS test suite.

Supports two scenarios:
1. Pre-existing "test" schema with tables (Supabase cloud pre-seeded, or --reuse-db)
2. Fresh test database — creates the test tenant schema and runs migrations

Detection: queries pg_namespace to check if "test" schema exists AND has tables.
If yes, skips migrations entirely (avoids duplicate permission/contenttype errors).
If no, creates the tenant and runs migrate_schemas --tenant.
"""
import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection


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

        if not schema_ready:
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
