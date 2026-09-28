"""
Sentry SDK integration for AviatoLMS.

Initializes Sentry with Django + Celery integrations, PII sanitization,
tenant tagging, and performance tracing.

If SENTRY_DSN is not set, operates in logging-only mode (no crash).

Usage — called once from settings.py after SENTRY_DSN is configured:
    from core_platform.sentry_setup import init_sentry
    init_sentry()
"""

from __future__ import annotations

import os
import re
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# PII sanitation helpers
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r'([a-zA-Z0-9_.+-]+)@([a-zA-Z0-9-]+\.[a-zA-Z]{2,})')
_PASSWORD_FIELDS = {
    "password", "token", "secret", "api_key", "pin",
    "credit_card", "ssn", "passport", "access_token",
    "refresh_token", "authorization",
}


def _sanitize_event(event: dict, hint: dict) -> Optional[dict]:
    """
    Sentry `before_send` hook.

    Responsibilities:
      - Strip PII (emails, passwords) from request bodies and breadcrumbs.
      - Add tenant schema name as a tag.
      - Drop health-check events (noisy).
    """
    if event is None:
        return None

    request_data = event.get("request", {})
    url = request_data.get("url", "")

    # Drop health-check noise
    if "/health" in url and method_of(event).upper() in ("GET", "HEAD"):
        return None

    # Sanitize request body (POST data, JSON payloads)
    _sanitize_request_body(event)

    # Sanitize breadcrumbs
    _sanitize_breadcrumbs(event)

    # Attach tenant tag
    _attach_tenant_tag(event)

    return event


def _sanitize_request_body(event: dict) -> None:
    """Mask passwords and email addresses in the request body."""
    request_data = event.setdefault("request", {})
    data = request_data.get("data")
    if isinstance(data, dict):
        sanitized = _redact_dict(data)
        request_data["data"] = sanitized
    elif isinstance(data, str):
        request_data["data"] = _redact_str(data)

    headers = request_data.get("headers", {})
    if isinstance(headers, dict):
        clean = {}
        for k, v in headers.items():
            if isinstance(k, str) and any(
                pw in k.lower() for pw in ("authorization", "cookie", "x-api-key")
            ):
                clean[k] = "***REDACTED***"
            else:
                clean[k] = v
        request_data["headers"] = clean


def _sanitize_breadcrumbs(event: dict) -> None:
    """Redact PII from breadcrumb data and messages."""
    breadcrumbs = event.get("breadcrumbs")
    if not isinstance(breadcrumbs, list):
        return
    for crumb in breadcrumbs:
        if not isinstance(crumb, dict):
            continue
        msg = crumb.get("message")
        if isinstance(msg, str):
            crumb["message"] = _redact_str(msg)
        data = crumb.get("data")
        if isinstance(data, dict):
            crumb["data"] = _redact_dict(data)


def _attach_tenant_tag(event: dict) -> None:
    """Pull the Django tenant schema name and set it as a Sentry tag."""
    try:
        from django.db import connection
        schema = connection.schema_name
        if schema and schema != "public":
            event.setdefault("tags", {})["tenant_schema"] = schema
    except Exception:
        pass


def _redact_str(text: str) -> str:
    """Mask email addresses in a string."""
    if not text:
        return text
    return _EMAIL_RE.sub(lambda m: f"{m.group(1)[:2]}***@{m.group(2)}", text)


def _redact_dict(data: dict) -> dict:
    """Deep-redact sensitive keys and email patterns in a dict."""
    result = {}
    for key, value in data.items():
        if not isinstance(key, str):
            result[key] = value
            continue
        if key.lower() in _PASSWORD_FIELDS:
            result[key] = "***REDACTED***"
        elif isinstance(value, str):
            result[key] = _redact_str(value)
        elif isinstance(value, dict):
            result[key] = _redact_dict(value)
        elif isinstance(value, list):
            result[key] = [
                _redact_dict(v) if isinstance(v, dict) else v for v in value
            ]
        else:
            result[key] = value
    return result


# ---------------------------------------------------------------------------
# Transaction naming for DRF views
# ---------------------------------------------------------------------------

def _before_send_transaction(event: dict, hint: dict) -> Optional[dict]:
    """
    Override transaction name to `{method} {route_pattern}` for DRF views.

    Sentry's DjangoIntegration often reports the function-based view name
    (e.g., `academic.views.MyViewSet.list`) which is noisy. This transforms it
    into `GET /api/academic/courses` for readability.
    """
    request_data = event.get("request") or {}
    url = request_data.get("url") or ""
    method = (request_data.get("method") or "GET").upper()

    # Extract the path component (strip scheme, host, query string)
    path = url
    if "?" in path:
        path = path.split("?", 1)[0]
    if "://" in path:
        path = "/" + path.split("/", 3)[-1] if path.count("/") >= 3 else path

    # Collapse numeric path segments to {id} for grouping
    collapsed = _collapse_path(path)

    event["transaction"] = f"{method} {collapsed}"
    return event


_PATH_ID_RE = re.compile(r'/\d+(?=/|$)')


def _collapse_path(path: str) -> str:
    """Replace numeric path segments with {id}."""
    return _PATH_ID_RE.sub("/{id}", path)


def method_of(event: dict) -> str:
    """Safely extract the HTTP method from a Sentry event."""
    return (event.get("request") or {}).get("method", "GET")


# ---------------------------------------------------------------------------
# Main init
# ---------------------------------------------------------------------------

_initialized = False


def init_sentry() -> None:
    """
    Initialize the Sentry SDK with Django integration, PII sanitation,
    tenant tags, and performance tracing.

    Safe to call multiple times — only initializes once.
    Reads SENTRY_DSN from env/settings. If absent, logs and returns.
    """
    global _initialized
    if _initialized:
        return

    from django.conf import settings

    dsn = getattr(settings, "SENTRY_DSN", "")
    if not dsn:
        logger.info("SENTRY_DSN not configured — Sentry disabled (logging-only mode)")
        return

    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration
        from sentry_sdk.integrations.celery import CeleryIntegration
        from sentry_sdk.integrations.redis import RedisIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration

        environment = getattr(settings, "SENTRY_ENVIRONMENT", "production")
        traces_sample_rate = getattr(settings, "SENTRY_TRACES_SAMPLE_RATE", 0.1)
        profiles_sample_rate = getattr(settings, "SENTRY_PROFILES_SAMPLE_RATE", 0.1)
        release = os.getenv("GIT_SHA", os.getenv("HEROKU_SLUG_COMMIT", "unknown"))

        sentry_sdk.init(
            dsn=dsn,
            integrations=[
                DjangoIntegration(
                    transaction_style="function_name",
                ),
                CeleryIntegration(),
                RedisIntegration(),
                LoggingIntegration(
                    level=logging.INFO,
                    event_level=logging.WARNING,
                ),
            ],
            environment=environment,
            release=release,
            send_default_pii=False,
            traces_sample_rate=traces_sample_rate,
            profiles_sample_rate=profiles_sample_rate,
            max_breadcrumbs=100,
            before_send=_sanitize_event,
            before_send_transaction=_before_send_transaction,
        )

        _initialized = True
        logger.info(
            "Sentry initialized env=%s traces_rate=%s release=%s",
            environment,
            traces_sample_rate,
            release,
        )

    except ImportError:
        logger.warning("sentry-sdk not installed — Sentry disabled")
    except Exception as exc:
        logger.error("Failed to initialize Sentry: %s", exc, exc_info=True)
