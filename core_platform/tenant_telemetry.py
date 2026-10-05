"""
5.2 — Per-tenant query performance & telemetry tracking.

Tags OpenTelemetry spans and SQL query logs with the active
``tenant.schema_name`` so platform admins can attribute slow queries, rogue
tenant workloads and storage hotspots to the tenant that caused them.

OpenTelemetry is an *optional* dependency: every hook degrades to a no-op
when it is not importable, so this module never adds a hard requirement and
the request path never breaks because a tracer failed to load.

Usage (automatic — registered in settings.MIDDLEWARE after
``TenantMainMiddleware``):

    TenantTelemetryMiddleware   # resolves request.tenant → contextvar + span
    TenantSchemaLogFilter       # stamps records with tenant_id (LOGGING)

Outside HTTP (Celery, management commands) the contextvar is unset, so
``get_active_tenant_schema()`` falls back to the connection's search path —
which django-tenants keeps accurate per thread.
"""
from __future__ import annotations

import logging
from contextvars import ContextVar, Token
from typing import Optional

# Resolved tenant schema for the current request/task context.
_active_schema: ContextVar[Optional[str]] = ContextVar("tenant_schema", default=None)

logger = logging.getLogger(__name__)


def use_tenant_schema(schema_name: Optional[str]) -> Token:
    """Bind ``schema_name`` to this context; returns a reset token."""
    return _active_schema.set(schema_name)


def reset_tenant_schema(token: Token) -> None:
    """Restore the contextvar to its previous value."""
    _active_schema.reset(token)


def get_active_tenant_schema() -> Optional[str]:
    """Active tenant schema: contextvar first, connection search path second.

    The fallback matters for Celery tasks and management commands, which
    never pass through the HTTP middleware but do set the connection's
    search path via django-tenants.
    """
    schema = _active_schema.get()
    if schema:
        return schema
    try:
        from django.db import connection

        schema = connection.schema_name
    except Exception:  # pragma: no cover - connection unusable (pre-setup)
        return None
    return schema or None


def tag_current_span(schema_name: Optional[str]) -> None:
    """Set ``tenant.schema_name`` on the active OpenTelemetry span.

    No-op without OpenTelemetry installed (or when no span is active):
    telemetry must never be able to fail a request.
    """
    if not schema_name:
        return
    try:
        from opentelemetry import trace
    except ImportError:
        return
    try:
        span = trace.get_current_span()
        span.set_attribute("tenant.schema_name", schema_name)
    except Exception:  # pragma: no cover - defensive
        logger.debug("Failed to tag OTel span with tenant schema", exc_info=True)


class TenantTelemetryMiddleware:
    """5.2 — resolve the active tenant once per request and expose it to:

    1. OpenTelemetry spans (``tenant.schema_name`` attribute), and
    2. the logging filters that stamp SQL query records (via the contextvar).

    Must run AFTER ``django_tenants.middleware.TenantMainMiddleware`` so
    ``request.tenant`` is already resolved.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        tenant = getattr(request, "tenant", None)
        schema_name = getattr(tenant, "schema_name", None)
        token = use_tenant_schema(schema_name)
        try:
            tag_current_span(schema_name)
            return self.get_response(request)
        finally:
            # Every request path (including exceptions) must unbind the
            # contextvar — threads are reused across tenants.
            reset_tenant_schema(token)


class TenantSchemaLogFilter(logging.Filter):
    """Stamp log records with the active tenant schema.

    Attached to the ``django.db.backends`` logger in settings.LOGGING, so
    every SQL query line carries ``tenant_id`` (the schema name — the same
    field ``TenantLogger`` and ``JsonFormatter`` already use), making slow
    query logs attributable per tenant without changing any call site.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        schema = get_active_tenant_schema()
        if schema:
            record.tenant_schema = schema
            # JsonFormatter emits `tenant_id`; keep an explicit value if the
            # caller already set one (TenantLogger passes the schema too).
            if not getattr(record, "tenant_id", None):
                record.tenant_id = schema
        return True
