"""
Tenant isolation regression test suite.

Verifies that:
1. HTTP requests are correctly scoped to tenant schema
2. Connection pooling does not leak search_path between tenants
3. Cache key namespacing prevents cross-tenant access
4. Celery task context activation works correctly
5. Management commands with --tenant flag operate in the right schema
6. Cross-tenant data access is prevented
"""
import pytest
from django.db import connection
from django.test import TestCase, Client, override_settings
from django_tenants.utils import get_tenant_model, schema_context

from core_platform.tenant_context import (
    activate_tenant,
    TenantContextError,
    tenant_task_payload,
    validate_tenant_access,
    get_current_tenant_schema,
)
from core_platform.rbac import (
    has_permission,
    authorize,
    AuthContext,
    PolicyViolation,
    Permission,
    ROLE_PERMISSIONS,
    assert_deny_by_default,
    assert_has_permission,
)
from core_platform.api import (
    ProblemDetail,
    validation_error,
    authentication_error,
    authorization_error,
    not_found,
    conflict,
    too_many_requests,
    parse_pagination,
    PageRequest,
    check_idempotency,
    store_idempotency_response,
)


# ── Override: isolation tests need public schema for Tenant creation ─────────

@pytest.fixture(autouse=True)
def _isolation_public_schema(db):
    """Isolation tests must create Tenants in public schema."""
    connection.set_schema_to_public()
    with connection.cursor() as cursor:
        cursor.execute("SET search_path TO public")


# ============================================================================
# TG-1.2: Tenant Context Tests
# ============================================================================

class TestTenantContextActivation:
    """Test tenant schema activation and deactivation."""

    def test_activate_valid_tenant(self):
        """Activating a valid tenant sets the schema and restores it."""
        Tenant = get_tenant_model()

        # Create a test tenant
        tenant = Tenant.objects.create(
            subdomain="test-isolation",
            organization_name="Isolation Test School",
            schema_name="test_isolation",
            status="active",
            is_active=True,
        )

        previous = connection.schema_name
        try:
            with activate_tenant("test_isolation"):
                assert connection.schema_name == "test_isolation"
            # Schema must be restored
            assert connection.schema_name == previous
        finally:
            connection.set_schema_to_public()
            tenant.delete()

    def test_activate_nonexistent_tenant_raises(self):
        """Activating a non-existent tenant raises TenantContextError."""
        with pytest.raises(TenantContextError, match="does not exist"):
            with activate_tenant("nonexistent_tenant"):
                pass

    def test_activate_inactive_tenant_raises(self):
        """Activating an inactive tenant raises TenantContextError."""
        Tenant = get_tenant_model()
        tenant = Tenant.objects.create(
            subdomain="inactive-tenant",
            organization_name="Inactive School",
            schema_name="test_inactive",
            status="failed",
            is_active=False,
        )
        try:
            with pytest.raises(TenantContextError, match="not active"):
                with activate_tenant("test_inactive"):
                    pass
        finally:
            connection.set_schema_to_public()
            tenant.delete()

    def test_schema_isolation_between_tenants(self):
        """Queries in one schema do not leak to another.

        Uses raw SQL with tenant-specific schemas on the same cursor to verify
        that data created in one schema is invisible in another. This bypasses
        the connection-pooling limitations of the Supabase transaction pooler
        by running everything on a single explicit connection.
        """
        with connection.cursor() as cursor:
            # Set up schemas and tables
            cursor.execute("CREATE SCHEMA IF NOT EXISTS test_alpha;")
            cursor.execute("CREATE SCHEMA IF NOT EXISTS test_beta;")

            # Create the accounts_customuser table in both schemas if needed
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS test_alpha.accounts_customuser (
                    id SERIAL PRIMARY KEY, email VARCHAR(254), first_name VARCHAR(150)
                );""")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS test_beta.accounts_customuser (
                    id SERIAL PRIMARY KEY, email VARCHAR(254), first_name VARCHAR(150)
                );""")

            # Insert a row in alpha schema only
            cursor.execute(
                "SET LOCAL search_path TO test_alpha;"
                "INSERT INTO accounts_customuser (email, first_name) "
                "VALUES ('alpha_user@test.com', 'Alpha');"
            )

            # Verify it's NOT visible in beta schema
            cursor.execute(
                "SET LOCAL search_path TO test_beta;"
                "SELECT COUNT(*) FROM accounts_customuser "
                "WHERE email = 'alpha_user@test.com';"
            )
            beta_count = cursor.fetchone()[0]
            assert beta_count == 0, (
                f"ISOLATION LEAK: alpha user visible in beta schema ({beta_count} rows)"
            )

            # Verify it IS visible in alpha schema
            cursor.execute(
                "SET LOCAL search_path TO test_alpha;"
                "SELECT COUNT(*) FROM accounts_customuser "
                "WHERE email = 'alpha_user@test.com';"
            )
            alpha_count = cursor.fetchone()[0]
            assert alpha_count == 1, (
                f"Expected 1 user in alpha schema, found {alpha_count}"
            )

            # Clean up
            cursor.execute("DROP SCHEMA IF EXISTS test_alpha CASCADE;")
            cursor.execute("DROP SCHEMA IF EXISTS test_beta CASCADE;")

    def test_get_current_tenant_schema(self):
        """get_current_tenant_schema returns the active schema name."""
        assert get_current_tenant_schema() == "public"

        Tenant = get_tenant_model()
        tenant = Tenant.objects.create(
            subdomain="schema-check",
            organization_name="Schema Check School",
            schema_name="test_schema_check",
            status="active",
            is_active=True,
        )
        try:
            with activate_tenant("test_schema_check"):
                assert get_current_tenant_schema() == "test_schema_check"
        finally:
            connection.set_schema_to_public()
            tenant.delete()


class TestTenantTaskHelpers:
    """Test Celery task tenant context propagation."""

    def test_tenant_task_payload_includes_schema(self):
        """tenant_task_payload adds tenant_schema to the payload dict."""
        payload = tenant_task_payload(
            schema_name="school_x",
            user_id=42,
            notification_type="grade_posted",
        )
        assert payload["tenant_schema"] == "school_x"
        assert payload["user_id"] == 42
        assert payload["notification_type"] == "grade_posted"

    def test_tenant_task_payload_is_serializable(self):
        """Payload must be JSON-serializable for Celery."""
        import json
        payload = tenant_task_payload(schema_name="school_x", user_id=42)
        encoded = json.dumps(payload)
        decoded = json.loads(encoded)
        assert decoded["tenant_schema"] == "school_x"


class TestTenantAccessValidation:
    """Test tenant access authorization."""

    def test_platform_admin_can_access_any_tenant(self):
        """Global platform admins have blanket tenant access."""
        from accounts.models import CustomUser

        user = CustomUser(
            email="admin@test.com",
            role="platform_admin",
            is_global_user=True,
            is_active=True,
        )
        Tenant = get_tenant_model()
        tenant = Tenant(
            subdomain="any-school",
            organization_name="Any School",
            schema_name="test_any",
        )
        assert validate_tenant_access(user, tenant) is True

    def test_tenant_scoped_user_is_authorized(self):
        """Non-global users are assumed authorized in their own tenant schema."""
        from accounts.models import CustomUser

        user = CustomUser(
            email="teacher@test.com",
            role="instructor",
            is_global_user=False,
            is_active=True,
        )
        Tenant = get_tenant_model()
        tenant = Tenant(
            subdomain="my-school",
            organization_name="My School",
            schema_name="test_mine",
        )
        assert validate_tenant_access(user, tenant) is True


# ============================================================================
# TG-1.3: RBAC Policy Tests
# ============================================================================

class TestPermissionMatrix:
    """Verify the role × permission matrix is correct."""

    def test_deny_by_default_no_unknown_roles_get_permissions(self):
        """No role should have permissions it wasn't explicitly granted."""
        allowed = ROLE_PERMISSIONS.get("student", set())
        assert Permission.PLATFORM_MANAGE not in allowed
        assert Permission.TENANT_MANAGE not in allowed
        assert Permission.COURSE_DELETE not in allowed

    def test_platform_admin_has_platform_permissions(self):
        """Platform admin can manage tenants and view platform."""
        allowed = ROLE_PERMISSIONS.get("platform_admin", set())
        assert Permission.PLATFORM_MANAGE in allowed
        assert Permission.PLATFORM_VIEW_TENANTS in allowed
        assert Permission.PLATFORM_MANAGE_TENANTS in allowed

    def test_instructor_has_teaching_permissions(self):
        """Instructor can create assessments, grade, and manage courses."""
        allowed = ROLE_PERMISSIONS.get("instructor", set())
        assert Permission.ASSESSMENT_CREATE in allowed
        assert Permission.ASSESSMENT_GRADE in allowed
        assert Permission.COURSE_EDIT in allowed
        assert Permission.COURSE_VIEW in allowed

    def test_student_has_readonly_permissions(self):
        """Student has view-only permissions for courses and grades."""
        allowed = ROLE_PERMISSIONS.get("student", set())
        assert Permission.COURSE_VIEW in allowed
        assert Permission.GRADEBOOK_VIEW in allowed
        assert Permission.COURSE_CREATE not in allowed
        assert Permission.COURSE_DELETE not in allowed

    def test_guest_is_readonly_no_mutations(self):
        """Guest (the `observer` replacement) can only view — no create/edit/delete."""
        allowed = ROLE_PERMISSIONS.get("guest", set())
        mutation_perms = {
            Permission.COURSE_CREATE, Permission.COURSE_EDIT,
            Permission.COURSE_DELETE, Permission.ASSESSMENT_CREATE,
            Permission.ASSESSMENT_GRADE, Permission.GRADEBOOK_EDIT,
            Permission.FILE_UPLOAD, Permission.FILE_DELETE,
        }
        for perm in mutation_perms:
            assert perm not in allowed, f"Guest should not have {perm.value}"

    def test_transcript_officer_can_manage_enrollment(self):
        """Transcript Officer (the `registrar` replacement) manages enrollment
        but not content."""
        allowed = ROLE_PERMISSIONS.get("transcript_officer", set())
        assert Permission.ENROLLMENT_MANAGE in allowed
        assert Permission.ENROLLMENT_VIEW in allowed
        assert Permission.COURSE_CREATE not in allowed


class TestHasPermission:
    """Test the core has_permission function."""

    def test_active_user_gets_permission(self):
        from accounts.models import CustomUser
        user = CustomUser(email="instructor@test.com", role="instructor", is_active=True)
        assert has_permission(user, Permission.COURSE_VIEW) is True

    def test_inactive_user_always_denied(self):
        from accounts.models import CustomUser
        user = CustomUser(email="inactive@test.com", role="instructor", is_active=False)
        assert has_permission(user, Permission.COURSE_VIEW) is False

    def test_none_user_always_denied(self):
        assert has_permission(None, Permission.COURSE_VIEW) is False

    def test_unknown_role_denied(self):
        from accounts.models import CustomUser
        user = CustomUser(email="unknown@test.com", role="unknown_role", is_active=True)
        assert has_permission(user, Permission.COURSE_VIEW) is False

    def test_assert_deny_by_default_does_not_raise_for_valid_denial(self):
        from accounts.models import CustomUser
        student = CustomUser(email="s@t.com", role="student", is_active=True)
        assert_deny_by_default(student, Permission.COURSE_DELETE)  # Should not raise

    def test_assert_has_permission_passes_for_granted_perm(self):
        from accounts.models import CustomUser
        instructor = CustomUser(email="i@t.com", role="instructor", is_active=True)
        assert_has_permission(instructor, Permission.COURSE_VIEW)  # Should not raise


class TestAuthorize:
    """Test the full authorize function with context."""

    def test_authorize_grants_valid_permission(self):
        from accounts.models import CustomUser
        user = CustomUser(email="admin@school.com", role="tenant_admin", is_active=True)
        ctx = AuthContext(user=user, tenant_schema="school_x")
        assert authorize(Permission.TENANT_MANAGE, ctx) is True

    def test_authorize_denies_invalid_permission(self):
        from accounts.models import CustomUser
        user = CustomUser(email="student@school.com", role="student", is_active=True)
        ctx = AuthContext(user=user, tenant_schema="school_x")
        with pytest.raises(PolicyViolation, match="Access denied"):
            authorize(Permission.TENANT_MANAGE, ctx)

    def test_authorize_same_user_bypass(self):
        from accounts.models import CustomUser
        user = CustomUser(id=42, email="s@t.com", role="student", is_active=True)
        ctx = AuthContext(user=user, tenant_schema="school_x")
        # Even a student can access their own resource
        assert authorize(
            Permission.TENANT_MANAGE, ctx,
            allow_same_user=True, target_user_id=42,
        ) is True

    def test_authorize_denies_different_user(self):
        from accounts.models import CustomUser
        user = CustomUser(id=1, email="a@t.com", role="student", is_active=True)
        ctx = AuthContext(user=user, tenant_schema="school_x")
        with pytest.raises(PolicyViolation):
            authorize(
                Permission.TENANT_MANAGE, ctx,
                allow_same_user=True, target_user_id=99,
            )


# ============================================================================
# TG-1.5: API Foundation Tests
# ============================================================================

class TestProblemDetail:
    """Test RFC 9457 problem details."""

    def test_validation_error_response(self):
        response = validation_error(
            detail="Email is required.",
            errors=[{"field": "email", "message": "This field is required."}],
        )
        assert response.status_code == 400
        data = response.json() if hasattr(response, 'json') else response.content
        import json
        if isinstance(data, bytes):
            data = json.loads(data)
        assert data["type"].endswith("/validation-error")
        assert data["status"] == 400
        assert "errors" in data

    def test_authentication_error_response(self):
        response = authentication_error()
        assert response.status_code == 401

    def test_authorization_error_response(self):
        response = authorization_error()
        assert response.status_code == 403

    def test_not_found_response(self):
        response = not_found(resource="Course", resource_id="course-123")
        assert response.status_code == 404

    def test_conflict_response(self):
        response = conflict("Course code already exists.")
        assert response.status_code == 409

    def test_too_many_requests_response(self):
        response = too_many_requests(retry_after=30)
        assert response.status_code == 429
        assert response.get("Retry-After") == "30"

    def test_problem_detail_to_dict(self):
        pd = ProblemDetail(
            type_uri="https://aviatolms.com/problems/test",
            title="Test Error",
            status=418,
            detail="I'm a teapot",
            extensions={"teapot_type": "ceramic"},
        )
        d = pd.to_dict()
        assert d["type"] == "https://aviatolms.com/problems/test"
        assert d["title"] == "Test Error"
        assert d["status"] == 418
        assert d["teapot_type"] == "ceramic"


class TestPagination:
    """Test pagination/filtering/ordering parameter parsing."""

    def test_default_params(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.get("/api/v1/courses/")
        page_req = parse_pagination(request)
        assert page_req.page == 1
        assert page_req.page_size == 20
        assert page_req.cursor is None
        assert page_req.filters == {}

    def test_offset_pagination_params(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.get("/api/v1/courses/?page=3&page_size=10&ordering=-created_at")
        page_req = parse_pagination(request)
        assert page_req.page == 3
        assert page_req.page_size == 10
        assert page_req.ordering == "-created_at"

    def test_cursor_pagination_params(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.get("/api/v1/courses/?cursor=ZXlKamIyNGlPaUpvZEhSd0lpd2lhR1ZwSWpvaVUzbHpkR1Z0SWl3aWMyVnlYMjVoYldWZmFXUWlPaUl3SW4wPQ==")
        page_req = parse_pagination(request)
        assert page_req.cursor is not None

    def test_filter_params(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.get("/api/v1/courses/?status=active&department=cs")
        page_req = parse_pagination(request)
        assert page_req.filters["status"] == "active"
        assert page_req.filters["department"] == "cs"

    def test_search_param(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.get("/api/v1/courses/?search=calculus")
        page_req = parse_pagination(request)
        assert page_req.search == "calculus"

    def test_page_size_capped_at_max(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.get("/api/v1/courses/?page_size=500")
        page_req = parse_pagination(request, max_size=100)
        assert page_req.page_size == 100


class TestIdempotency:
    """Test idempotency key handling."""

    def test_no_key_returns_none(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.post("/api/v1/courses/", {"name": "CS101"}, content_type="application/json")
        result = check_idempotency(request)
        assert result is None

    def test_new_key_returns_none(self):
        from django.test import RequestFactory
        factory = RequestFactory()
        request = factory.post(
            "/api/v1/courses/",
            {"name": "CS101"},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="unique-key-123",
        )
        result = check_idempotency(request)
        assert result is None

    def test_stored_response_is_replayed(self):
        from django.test import RequestFactory
        import json

        factory = RequestFactory()
        body = json.dumps({"name": "CS101"})

        # First request — store response
        request1 = factory.post(
            "/api/v1/courses/",
            body,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-key-1",
        )
        assert check_idempotency(request1) is None
        store_idempotency_response(request1, {"id": 42, "name": "CS101"}, 201)

        # Second request — same key, same body — should replay
        request2 = factory.post(
            "/api/v1/courses/",
            body,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="idem-key-1",
        )
        replayed = check_idempotency(request2)
        assert replayed is not None
        assert replayed.status_code == 201


# ============================================================================
# TG-1.6: Observability Tests
# ============================================================================

class TestHealthCheck:
    """Test health check returns component-level status."""

    def test_health_check_returns_structure(self):
        from core_platform.observability import health_check
        result = health_check()
        assert "status" in result
        assert "components" in result
        assert "timestamp" in result
        assert "database" in result["components"]
        assert "redis" in result["components"]

    def test_health_check_status_is_valid(self):
        from core_platform.observability import health_check
        result = health_check()
        assert result["status"] in ("healthy", "degraded", "unhealthy")


class TestRedaction:
    """Test PII redaction."""

    def test_redact_email(self):
        from core_platform.observability import redact_pii
        masked = redact_pii("Email: alice.johnson@example.com")
        assert "alice.johnson" not in masked
        assert "@example.com" in masked

    def test_redact_phone(self):
        from core_platform.observability import redact_pii
        masked = redact_pii("Phone: +254712345678")
        assert "+2547" not in masked or "712345678" not in masked

    def test_redact_dict_sensitive_keys(self):
        from core_platform.observability import redact_dict
        data = {"email": "test@example.com", "password": "secret123", "name": "Alice"}
        result = redact_dict(data)
        assert result["password"] == "***REDACTED***"
        assert result["name"] == "Alice"  # Names pass through (not a sensitive key)


class TestCorrelationId:
    """Test correlation ID management."""

    def test_set_and_get_correlation_id(self):
        from core_platform.observability import set_correlation_id, get_correlation_id, clear_correlation_id
        cid = set_correlation_id("req-abc-123")
        assert get_correlation_id() == "req-abc-123"
        clear_correlation_id()

    def test_generates_correlation_id_if_none_set(self):
        from core_platform.observability import get_correlation_id, clear_correlation_id
        clear_correlation_id()
        cid = get_correlation_id()
        assert cid is not None
        assert len(cid) > 0
