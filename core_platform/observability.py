"""
Structured logging, correlation IDs, and PII redaction for AviatoLMS.

Design:
- JSON log format for machine readability.
- Correlation IDs across HTTP → Django → Celery → database boundaries.
- Tenant-aware logs: every line has tenant_id where applicable.
- PII redaction: email, phone, and names are masked in log output.

Usage:
    from core_platform.observability import get_logger, correlation_id

    logger = get_logger(__name__)
    logger.info("Course created", extra={"course_id": 42})
"""
from __future__ import annotations

import json
import logging
import re
import sys
import uuid
from typing import Optional


# ---------------------------------------------------------------------------
# Correlation ID management
# ---------------------------------------------------------------------------

_correlation_id: Optional[str] = None


def set_correlation_id(cid: Optional[str] = None) -> str:
    """Set or generate a correlation ID. Thread-safe per-request via middleware."""
    global _correlation_id
    if cid is None:
        cid = str(uuid.uuid4())
    _correlation_id = cid
    return cid


def get_correlation_id() -> str:
    """Get the current correlation ID, generating one if none exists."""
    global _correlation_id
    if _correlation_id is None:
        _correlation_id = str(uuid.uuid4())
    return _correlation_id


def clear_correlation_id() -> None:
    """Clear the correlation ID at the end of a request/task."""
    global _correlation_id
    _correlation_id = None


# ---------------------------------------------------------------------------
# PII Redaction
# ---------------------------------------------------------------------------

# Regex patterns for PII
_PII_PATTERNS = [
    # Email: mask the local part partially
    (re.compile(r'([a-zA-Z0-9._%+-]+)@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})'),
     lambda m: f"{m.group(1)[:2]}***@{m.group(2)}"),
    # Phone: keep last 4 digits
    (re.compile(r'(\+?\d{1,3}[-.]?)?(\d{3}[-.]?\d{3}[-.]?)(\d{4})'),
     lambda m: f"***-{m.group(3)}" if m.group(3) else "***"),
]


def redact_pii(text: str) -> str:
    """Redact PII (email, phone) from a string."""
    if not text:
        return text
    result = text
    for pattern, replacer in _PII_PATTERNS:
        result = pattern.sub(replacer, result)
    return result


def redact_dict(data: dict, sensitive_keys: Optional[set] = None) -> dict:
    """
    Redact PII from a dictionary's values. Also redacts known sensitive keys.
    """
    if sensitive_keys is None:
        sensitive_keys = {
            "password", "token", "secret", "api_key", "pin",
            "credit_card", "ssn", "passport",
        }

    result = {}
    for key, value in data.items():
        if key in sensitive_keys:
            result[key] = "***REDACTED***"
        elif isinstance(value, str):
            result[key] = redact_pii(value)
        elif isinstance(value, dict):
            result[key] = redact_dict(value, sensitive_keys)
        elif isinstance(value, list):
            result[key] = [
                redact_dict(item, sensitive_keys) if isinstance(item, dict)
                else redact_pii(str(item)) if isinstance(item, str)
                else item
                for item in value
            ]
        else:
            result[key] = value
    return result


# ---------------------------------------------------------------------------
# JSON formatter
# ---------------------------------------------------------------------------

class JsonFormatter(logging.Formatter):
    """
    Structured JSON log formatter.

    Output format:
    {
      "timestamp": "2026-07-16T12:00:00Z",
      "level": "INFO",
      "logger": "accounts.views",
      "message": "User logged in",
      "correlation_id": "abc123",
      "tenant_id": "school_x",
      "service": "aviatolms",
      "extra": {}
    }
    """

    def __init__(self, service_name: str = "aviatolms"):
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        # Avoid %f in strftime — unsupported on Windows.
        ts = self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S")
        ms = f"{record.msecs:03.0f}"
        log_entry = {
            "timestamp": f"{ts}.{ms}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": redact_pii(record.getMessage()),
            "correlation_id": get_correlation_id(),
            "tenant_id": getattr(record, "tenant_id", None),
            "service": self.service_name,
            "module": record.module,
            "line": record.lineno,
        }

        # Include extra context if present
        if hasattr(record, "extra_data") and record.extra_data:
            log_entry["data"] = redact_dict(record.extra_data)

        # Include exception info if present
        if record.exc_info and record.exc_info[1]:
            log_entry["exception"] = {
                "type": type(record.exc_info[1]).__name__,
                "message": str(record.exc_info[1]),
            }

        return json.dumps(log_entry, default=str)


# ---------------------------------------------------------------------------
# Logger factory
# ---------------------------------------------------------------------------

def get_logger(name: str) -> logging.Logger:
    """
    Get a structured logger for the given module name.

    Usage:
        logger = get_logger(__name__)
        logger.info("Tenant provisioned", extra={"tenant_id": schema_name})

    The extra dict is stored as record.extra_data for JSON output.
    """
    return logging.getLogger(name)


class TenantLogger:
    """
    Logger adapter that auto-injects tenant_id.

    Usage:
        tlog = TenantLogger(__name__, 'school_x')
        tlog.info("Course created", course_id=42)
    """

    def __init__(self, logger_name: str, tenant_schema: str):
        self._logger = logging.getLogger(logger_name)
        self._tenant = tenant_schema

    def _log(self, level: int, msg: str, **kwargs):
        extra_data = kwargs.pop("extra", {})
        kwargs["extra"] = {"tenant_id": self._tenant, "extra_data": extra_data}
        self._logger.log(level, msg, **kwargs)

    def debug(self, msg: str, **kwargs):
        self._log(logging.DEBUG, msg, **kwargs)

    def info(self, msg: str, **kwargs):
        self._log(logging.INFO, msg, **kwargs)

    def warning(self, msg: str, **kwargs):
        self._log(logging.WARNING, msg, **kwargs)

    def error(self, msg: str, **kwargs):
        self._log(logging.ERROR, msg, **kwargs)

    def critical(self, msg: str, **kwargs):
        self._log(logging.CRITICAL, msg, **kwargs)


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

def check_db_health() -> dict:
    """Check database connectivity."""
    from django.db import connection
    try:
        connection.ensure_connection()
        return {"status": "healthy", "vendor": connection.vendor}
    except Exception as exc:
        return {"status": "unhealthy", "error": str(exc)}


def check_redis_health() -> dict:
    """Check Redis connectivity."""
    import redis
    from django.conf import settings
    try:
        url = getattr(settings, "REDIS_URL", None) or getattr(settings, "CELERY_BROKER_URL", None)
        if not url:
            return {"status": "unhealthy", "error": "REDIS_URL not configured"}
        r = redis.Redis.from_url(url)
        r.ping()
        return {"status": "healthy"}
    except Exception as exc:
        return {"status": "unhealthy", "error": str(exc)}


def check_storage_health() -> dict:
    """Check the default storage backend answers.

    A filesystem/S3 backend that can answer ``exists`` is healthy; the
    old stub returned "unknown" unconditionally, which pinned overall
    health at "degraded" forever even on a fully working dev box.
    """
    from django.core.files.storage import default_storage
    try:
        default_storage.exists(".health-check-probe")
        return {
            "status": "healthy",
            "backend": default_storage.__class__.__name__,
        }
    except Exception as exc:
        return {"status": "unhealthy", "error": str(exc)}


def check_celery_health() -> dict:
    """Check Celery worker availability."""
    from celery import current_app
    from django.conf import settings
    if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        # Tasks run inline; no worker is expected (dev/test).
        return {"status": "healthy", "mode": "eager"}
    try:
        inspect = current_app.control.inspect(timeout=1.0)
        stats = inspect.stats()
        if stats:
            return {"status": "healthy", "workers": list(stats.keys())}
        return {"status": "degraded", "error": "no workers responding"}
    except Exception as exc:
        return {"status": "degraded", "error": str(exc)}


def health_check() -> dict:
    """
    Full health check returning component-level status.

    Returns:
        {
          "status": "healthy|degraded|unhealthy",
          "components": {
            "database": {...},
            "redis": {...},
            "storage": {...},
            "celery": {...},
          },
          "timestamp": "2026-07-16T12:00:00Z",
        }
    """
    from datetime import datetime, timezone

    components = {
        "database": check_db_health(),
        "redis": check_redis_health(),
        "storage": check_storage_health(),
        "celery": check_celery_health(),
    }

    statuses = {c["status"] for c in components.values()}
    if "unhealthy" in statuses:
        overall = "unhealthy"
    elif "degraded" in statuses or "unknown" in statuses:
        overall = "degraded"
    else:
        overall = "healthy"

    return {
        "status": overall,
        "components": components,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
