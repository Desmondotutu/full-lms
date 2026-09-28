"""
Prometheus metrics for AviatoLMS.

Exposes application-level counters, histograms, and gauges for
HTTP traffic, Celery tasks, database connections, audio/video
transcoding, and AI evaluations.

Usage:
    # In settings.py MIDDLEWARE, add:
    #   'core_platform.metrics.MetricsMiddleware',

    # In public_urls.py, add:
    #   path("metrics/", metrics_view),

    # Celery signals are wired in core_platform/apps.py via ready().
"""

from __future__ import annotations

import time
import logging

from django.http import HttpRequest, HttpResponse

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Prometheus client imports (lazy — avoid ImportError on startup)
# ---------------------------------------------------------------------------

try:
    from prometheus_client import (
        Counter,
        Histogram,
        Gauge,
        generate_latest,
        CONTENT_TYPE_LATEST,
    )
    PROMETHEUS_AVAILABLE = True
except ImportError:
    PROMETHEUS_AVAILABLE = False


# ---------------------------------------------------------------------------
# Metric definitions
# ---------------------------------------------------------------------------

# Lazy-init pattern: metrics are None until Registry.__init__ creates them.
# This lets us import metrics.py without prometheus-client being installed.

_metrics: dict = {}


def _get_or_create_metrics():
    """Create all Prometheus metric objects. Idempotent."""
    if _metrics or not PROMETHEUS_AVAILABLE:
        return _metrics

    _metrics["http_requests_total"] = Counter(
        "http_requests_total",
        "Total HTTP requests processed",
        ["method", "path", "status"],
    )
    _metrics["http_request_duration_seconds"] = Histogram(
        "http_request_duration_seconds",
        "HTTP request duration in seconds",
        ["method", "path"],
        buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
    )
    _metrics["tenant_active_total"] = Gauge(
        "tenant_active_total",
        "Number of active tenants",
    )
    _metrics["celery_tasks_total"] = Counter(
        "celery_tasks_total",
        "Total Celery tasks executed",
        ["task_name", "status"],
    )
    _metrics["celery_task_duration_seconds"] = Histogram(
        "celery_task_duration_seconds",
        "Celery task duration in seconds",
        ["task_name"],
        buckets=(0.1, 0.5, 1.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, 600.0),
    )
    _metrics["db_connections_active"] = Gauge(
        "db_connections_active",
        "Number of active database connections",
    )
    _metrics["audio_uploads_total"] = Counter(
        "audio_uploads_total",
        "Total audio file uploads",
        ["status"],
    )
    _metrics["audio_transcode_duration_seconds"] = Histogram(
        "audio_transcode_duration_seconds",
        "Audio transcode duration in seconds",
        buckets=(1.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, 600.0),
    )
    _metrics["ai_evaluations_total"] = Counter(
        "ai_evaluations_total",
        "Total AI evaluation requests",
        ["model", "status"],
    )
    _metrics["ai_evaluation_latency_seconds"] = Histogram(
        "ai_evaluation_latency_seconds",
        "AI evaluation latency in seconds",
        ["model"],
        buckets=(0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0),
    )
    return _metrics


# ---------------------------------------------------------------------------
# Metric access helpers — call these from anywhere
# ---------------------------------------------------------------------------

def _m(name):
    """Get a metric by name, creating if needed."""
    return _get_or_create_metrics().get(name)


def record_http_request(method: str, path: str, status: int, duration: float) -> None:
    """Record an HTTP request after the response is sent."""
    c = _m("http_requests_total")
    h = _m("http_request_duration_seconds")
    if c:
        c.labels(method=method, path=path, status=str(status)).inc()
    if h:
        h.labels(method=method, path=path).observe(duration)


def record_audio_upload(status: str) -> None:
    """Record an audio upload with its status (success/failure)."""
    c = _m("audio_uploads_total")
    if c:
        c.labels(status=status).inc()


def record_audio_transcode(duration: float) -> None:
    """Record audio transcode duration."""
    h = _m("audio_transcode_duration_seconds")
    if h:
        h.observe(duration)


def record_ai_evaluation(model: str, status: str, latency: float) -> None:
    """Record an AI evaluation request."""
    c = _m("ai_evaluations_total")
    h = _m("ai_evaluation_latency_seconds")
    if c:
        c.labels(model=model, status=status).inc()
    if h:
        h.labels(model=model).observe(latency)


def update_tenant_count(count: int) -> None:
    """Update the active tenant gauge."""
    g = _m("tenant_active_total")
    if g:
        g.set(count)


def update_db_connections(count: int) -> None:
    """Update the active DB connections gauge."""
    g = _m("db_connections_active")
    if g:
        g.set(count)


# ---------------------------------------------------------------------------
# Django middleware for HTTP metrics
# ---------------------------------------------------------------------------

def _collapse_url_path(path: str) -> str:
    """Collapse numeric IDs in URL paths for metric cardinality control."""
    import re
    # Replace /api/courses/42/modules/7 → /api/courses/{id}/modules/{id}
    path = re.sub(r'/\d+(?=/|$)', '/{id}', path)
    # Also collapse UUIDs
    path = re.sub(
        r'/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',
        '/{uuid}',
        path,
        flags=re.IGNORECASE,
    )
    return path


class MetricsMiddleware:
    """
    Django middleware that records HTTP request count and duration.

    Place early in MIDDLEWARE (after security, before tenant routing)
    to capture timing as close to the edge as possible.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not PROMETHEUS_AVAILABLE:
            return self.get_response(request)

        start = time.monotonic()
        response = self.get_response(request)
        duration = time.monotonic() - start

        method = request.method
        path = _collapse_url_path(request.path)
        status = response.status_code

        record_http_request(method, path, status, duration)
        return response


# ---------------------------------------------------------------------------
# Metrics view
# ---------------------------------------------------------------------------

def metrics_view(request: HttpRequest) -> HttpResponse:
    """
    Expose Prometheus metrics at /metrics/.

    Protected: requires staff/superuser (tenant-admin).
    Returns text/plain Prometheus exposition format.
    """
    if not PROMETHEUS_AVAILABLE:
        return HttpResponse(
            "Prometheus client not installed",
            status=501,
            content_type="text/plain",
        )

    # Restrict to admin users
    if not request.user.is_authenticated or not request.user.is_staff:
        return HttpResponse("Unauthorized", status=401, content_type="text/plain")

    # Refresh gauges before serving
    _refresh_gauges()

    return HttpResponse(
        generate_latest(),
        content_type=CONTENT_TYPE_LATEST,
    )


# ---------------------------------------------------------------------------
# Gauge refresh — called periodically
# ---------------------------------------------------------------------------

def _refresh_gauges() -> None:
    """Update gauge values from live data sources."""
    _refresh_tenant_count()
    _refresh_db_connections()


def _refresh_tenant_count() -> None:
    """Query the number of active tenants."""
    try:
        from tenants.models import Tenant
        count = Tenant.objects.filter(is_active=True).count()
        update_tenant_count(count)
    except Exception:
        pass


def _refresh_db_connections() -> None:
    """Estimate active DB connections via Django's connection info."""
    try:
        from django.db import connection
        # Attempt a lightweight query — connection info is driver-dependent
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE state = 'active'")
            row = cursor.fetchone()
            if row:
                update_db_connections(row[0])
    except Exception:
        # Fallback: set to 0 if we can't query
        update_db_connections(0)


# ---------------------------------------------------------------------------
# Celery signal handlers
# ---------------------------------------------------------------------------

if PROMETHEUS_AVAILABLE:
    from celery import signals

    _task_start_times: dict = {}

    @signals.task_prerun.connect
    def _celery_task_prerun(sender=None, task_id=None, task=None, **kwargs):
        """Record task start time."""
        if task and task_id:
            _task_start_times[task_id] = time.monotonic()

    @signals.task_postrun.connect
    def _celery_task_postrun(sender=None, task_id=None, task=None, state=None, **kwargs):
        """Record task completion and duration."""
        task_name = task.name if task else (sender.name if sender else "unknown")
        c = _m("celery_tasks_total")
        h = _m("celery_task_duration_seconds")

        status = "success" if state == "SUCCESS" else state.lower() if state else "unknown"
        if c:
            c.labels(task_name=task_name, status=status).inc()

        start = _task_start_times.pop(task_id, None)
        if start and h:
            h.labels(task_name=task_name).observe(time.monotonic() - start)

    @signals.task_failure.connect
    def _celery_task_failure(sender=None, task_id=None, exception=None, task=None, **kwargs):
        """Record task failure."""
        task_name = task.name if task else (sender.name if sender else "unknown")
        c = _m("celery_tasks_total")
        h = _m("celery_task_duration_seconds")

        if c:
            c.labels(task_name=task_name, status="failure").inc()

        start = _task_start_times.pop(task_id, None)
        if start and h:
            h.labels(task_name=task_name).observe(time.monotonic() - start)
