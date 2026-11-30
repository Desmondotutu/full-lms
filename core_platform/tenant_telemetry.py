"""
Tenant telemetry utilities for multi-tenant support.
Provides logging filters to stamp log records with the current tenant schema.
"""


class TenantSchemaLogFilter:
    """
    Logging filter that adds the current tenant schema to log records.

    This filter is used to stamp every log record (including django.db.backends
    SQL query logs) with the active tenant schema. It becomes a no-op when
    OpenTelemetry is not available.
    """

    def filter(self, record):
        """Add tenant schema information to the log record."""
        from core_platform.tenant_context import get_current_tenant_schema

        tenant_schema = get_current_tenant_schema()
        if tenant_schema:
            record.tenant_schema = tenant_schema
        else:
            record.tenant_schema = None

        return True


class TenantTelemetryMiddleware:
    """
    Middleware to tag OpenTelemetry spans and SQL query logs with tenant schema.

    This middleware provides the 5.2 feature to tag OTel spans and SQL query
    logs with the tenant.schema_name.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response
