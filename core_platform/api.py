"""
Standard API error format (RFC 9457 / Problem Details), idempotency, pagination,
filtering, ordering, and rate limiting utilities.

Design:
- All error responses follow RFC 9457 (Problem Details for HTTP APIs).
- Idempotency keys prevent duplicate processing of mutation operations.
- Cursor-based pagination as default, offset pagination as fallback.
- Consistent query parameter conventions across all list endpoints.
- Rate limiting is configurable per-endpoint, per-user, and per-IP.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from functools import wraps
from typing import Any, Callable, Optional

from django.http import HttpRequest, JsonResponse
from django.conf import settings
from django.core.cache import cache
from rest_framework.negotiation import (
    DefaultContentNegotiation,
)


# ---------------------------------------------------------------------------
# RFC 9457 Problem Details
# ---------------------------------------------------------------------------

@dataclass
class ProblemDetail:
    """
    RFC 9457 Problem Detail for HTTP API error responses.

    https://datatracker.ietf.org/doc/html/rfc9457
    """

    type_uri: str          # URI identifying the problem type
    title: str             # Short human-readable summary
    status: int            # HTTP status code
    detail: str = ""       # Human-readable explanation
    instance: str = ""     # URI identifying the specific occurrence
    errors: list[dict] = field(default_factory=list)  # Field-level validation errors
    extensions: dict = field(default_factory=dict)     # Problem-type-specific extensions

    def to_dict(self) -> dict:
        result = {
            "type": self.type_uri,
            "title": self.title,
            "status": self.status,
        }
        if self.detail:
            result["detail"] = self.detail
        if self.instance:
            result["instance"] = self.instance
        if self.errors:
            result["errors"] = self.errors
        result.update(self.extensions)
        return result

    def to_response(self) -> JsonResponse:
        return JsonResponse(self.to_dict(), status=self.status)


# Common problem types
class ProblemTypes:
    """Canonical problem type URIs for AviatoLMS."""

    BASE = "https://aviatolms.com/problems"

    VALIDATION_ERROR = f"{BASE}/validation-error"
    AUTHENTICATION_ERROR = f"{BASE}/authentication-error"
    AUTHORIZATION_ERROR = f"{BASE}/authorization-error"
    RESOURCE_NOT_FOUND = f"{BASE}/resource-not-found"
    RESOURCE_CONFLICT = f"{BASE}/resource-conflict"
    IDEMPOTENCY_CONFLICT = f"{BASE}/idempotency-conflict"
    RATE_LIMIT_EXCEEDED = f"{BASE}/rate-limit-exceeded"
    TENANT_NOT_FOUND = f"{BASE}/tenant-not-found"
    TENANT_INACTIVE = f"{BASE}/tenant-inactive"
    INTERNAL_ERROR = f"{BASE}/internal-error"
    SERVICE_UNAVAILABLE = f"{BASE}/service-unavailable"


def validation_error(detail: str = "", errors: list = None, instance: str = "") -> JsonResponse:
    """400 Bad Request — validation failure."""
    return ProblemDetail(
        type_uri=ProblemTypes.VALIDATION_ERROR,
        title="Validation Error",
        status=400,
        detail=detail,
        instance=instance,
        errors=errors or [],
    ).to_response()


def authentication_error(detail: str = "Authentication required.") -> JsonResponse:
    """401 Unauthorized."""
    return ProblemDetail(
        type_uri=ProblemTypes.AUTHENTICATION_ERROR,
        title="Authentication Error",
        status=401,
        detail=detail,
    ).to_response()


def authorization_error(detail: str = "Insufficient permissions.") -> JsonResponse:
    """403 Forbidden."""
    return ProblemDetail(
        type_uri=ProblemTypes.AUTHORIZATION_ERROR,
        title="Authorization Error",
        status=403,
        detail=detail,
    ).to_response()


def not_found(resource: str = "Resource", resource_id: str = "") -> JsonResponse:
    """404 Not Found."""
    return ProblemDetail(
        type_uri=ProblemTypes.RESOURCE_NOT_FOUND,
        title="Not Found",
        status=404,
        detail=f"{resource} not found.",
        instance=resource_id,
    ).to_response()


def conflict(detail: str = "Resource conflict.") -> JsonResponse:
    """409 Conflict."""
    return ProblemDetail(
        type_uri=ProblemTypes.RESOURCE_CONFLICT,
        title="Conflict",
        status=409,
        detail=detail,
    ).to_response()


def too_many_requests(retry_after: int = 60, detail: str = "") -> JsonResponse:
    """429 Too Many Requests."""
    response = ProblemDetail(
        type_uri=ProblemTypes.RATE_LIMIT_EXCEEDED,
        title="Rate Limit Exceeded",
        status=429,
        detail=detail or f"Too many requests. Retry after {retry_after} seconds.",
    ).to_response()
    response["Retry-After"] = str(retry_after)
    return response


def internal_error(detail: str = "An unexpected error occurred.") -> JsonResponse:
    """500 Internal Server Error."""
    return ProblemDetail(
        type_uri=ProblemTypes.INTERNAL_ERROR,
        title="Internal Server Error",
        status=500,
        detail=detail,
    ).to_response()


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------

# Cache-backed idempotency store — shared across all workers when the cache
# backend is Redis. Entries expire via the cache TTL (no manual cleanup).
IDEMPOTENCY_TTL_SECONDS = 86400  # 24 hours
_IDEMPOTENCY_KEY_PREFIX = "idem:"


def check_idempotency(request: HttpRequest) -> Optional[JsonResponse]:
    """
    Check if a request is an idempotent replay.

    If the idempotency key has been seen before with the same body hash,
    return the stored response. If the key exists but body differs, return 422.

    Returns None if this is a new request that should proceed.

    Usage (in a DRF view):
        replayed = check_idempotency(request)
        if replayed:
            return replayed
    """
    key = request.headers.get("Idempotency-Key")
    if not key:
        return None  # Not an idempotent request

    body_hash = hashlib.sha256(request.body).hexdigest() if request.body else "empty"
    cache_key = _IDEMPOTENCY_KEY_PREFIX + key

    try:
        stored = cache.get(cache_key)
    except Exception:
        return None  # Cache unavailable — do not block the request

    if stored is not None:
        if stored.get("body_hash") != body_hash:
            # Same key, different body
            return ProblemDetail(
                type_uri=ProblemTypes.IDEMPOTENCY_CONFLICT,
                title="Idempotency Conflict",
                status=422,
                detail="Idempotency key reused with different request body.",
                extensions={"existing_key": key},
            ).to_response()
        # Replay: return stored response
        return JsonResponse(stored["response_data"], status=stored["status"])

    return None  # New request


def store_idempotency_response(request: HttpRequest, response_data: dict, status: int) -> None:
    """Store an idempotent response for future replay."""
    key = request.headers.get("Idempotency-Key")
    if not key:
        return

    body_hash = hashlib.sha256(request.body).hexdigest() if request.body else "empty"
    cache_key = _IDEMPOTENCY_KEY_PREFIX + key
    try:
        cache.set(
            cache_key,
            {
                "body_hash": body_hash,
                "response_data": response_data,
                "status": status,
            },
            timeout=IDEMPOTENCY_TTL_SECONDS,
        )
    except Exception:
        pass  # Cache unavailable — proceed without idempotency guarantees


def idempotent(view_func: Callable) -> Callable:
    """
    Decorator to make a DRF view idempotent for POST/PATCH/PUT.

    Usage:
        @idempotent
        @api_view(["POST"])
        def create_course(request):
            ...
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if request.method in ("POST", "PATCH", "PUT"):
            replayed = check_idempotency(request)
            if replayed:
                return replayed
            response = view_func(request, *args, **kwargs)
            # Store for replay if success
            if 200 <= response.status_code < 500:
                try:
                    import json as _json
                    store_idempotency_response(
                        request,
                        _json.loads(response.content) if hasattr(response, 'content') else {},
                        response.status_code,
                    )
                except Exception:
                    pass
            return response
        return view_func(request, *args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# Pagination, filtering, ordering
# ---------------------------------------------------------------------------

@dataclass
class PageRequest:
    """Parsed pagination + filtering parameters from a request."""

    cursor: Optional[str] = None       # Cursor for cursor-based pagination
    page: int = 1                      # Page number for offset pagination
    page_size: int = 20
    max_page_size: int = 100
    ordering: str = ""                 # e.g., "-created_at" or "last_name,first_name"
    filters: dict = field(default_factory=dict)  # key → value pairs
    search: str = ""                   # Free-text search query


def parse_pagination(request: HttpRequest, default_size: int = 20, max_size: int = 100) -> PageRequest:
    """
    Parse standard pagination/filtering/ordering params from a request.

    Supports:
      ?cursor=xxx            → cursor-based pagination
      ?page=2&page_size=20   → offset pagination
      ?ordering=-created_at  → ordering
      ?search=term           → free-text search
      ?status=active         → filter by field (any query param not in reserved set)
    """
    params = request.GET

    page_req = PageRequest(
        cursor=params.get("cursor"),
        page=int(params.get("page", 1)),
        page_size=min(int(params.get("page_size", default_size)), max_size),
        max_page_size=max_size,
        ordering=params.get("ordering", ""),
        search=params.get("search", ""),
    )

    # All other query params are treated as filters
    reserved = {"cursor", "page", "page_size", "ordering", "search", "format"}
    for key, value in params.items():
        if key not in reserved:
            page_req.filters[key] = value

    return page_req


def paginate_queryset(queryset, page_req: PageRequest) -> dict:
    """
    Apply pagination and ordering to a Django queryset.

    Returns:
        {
            "results": [...],
            "pagination": {
                "page": N,
                "page_size": N,
                "total_count": N,
                "total_pages": N,
                "has_next": bool,
                "has_previous": bool,
                "next_cursor": str | null,  # for cursor-based
            }
        }
    """
    total_count = queryset.count()

    # Apply ordering
    if page_req.ordering:
        queryset = queryset.order_by(*page_req.ordering.split(","))

    # Cursor-based pagination (preferred)
    if page_req.cursor:
        # Cursor = base64-encoded "pk|value"
        # Simple implementation: decode cursor, filter by pk > cursor_pk
        try:
            import base64
            decoded = base64.urlsafe_b64decode(page_req.cursor.encode()).decode()
            cursor_pk = int(decoded.split("|")[0])
            queryset = queryset.filter(pk__gt=cursor_pk)
        except Exception:
            pass

        results = list(queryset[:page_req.page_size])
        next_cursor = None
        if len(results) == page_req.page_size:
            last_pk = results[-1].pk if hasattr(results[-1], 'pk') else None
            if last_pk:
                import base64
                next_cursor = base64.urlsafe_b64encode(f"{last_pk}|".encode()).decode()

        return {
            "results": results,
            "pagination": {
                "page_size": page_req.page_size,
                "total_count": total_count,
                "has_next": next_cursor is not None,
                "next_cursor": next_cursor,
            },
        }

    # Offset pagination (fallback)
    offset = (page_req.page - 1) * page_req.page_size
    total_pages = max(1, (total_count + page_req.page_size - 1) // page_req.page_size)
    results = list(queryset[offset:offset + page_req.page_size])

    return {
        "results": results,
        "pagination": {
            "page": page_req.page,
            "page_size": page_req.page_size,
            "total_count": total_count,
            "total_pages": total_pages,
            "has_next": page_req.page < total_pages,
            "has_previous": page_req.page > 1,
        },
    }


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

@dataclass
class RateLimitConfig:
    """Configuration for a rate limit rule."""

    max_requests: int
    window_seconds: int        # Sliding window size
    per_endpoint: bool = True
    per_user: bool = True
    per_ip: bool = False


# Default rate limits
DEFAULT_RATE_LIMITS = {
    "default": RateLimitConfig(max_requests=100, window_seconds=60),
    "login": RateLimitConfig(max_requests=20, window_seconds=300, per_ip=True),
    "password_reset": RateLimitConfig(max_requests=3, window_seconds=300, per_ip=True),
    "file_upload": RateLimitConfig(max_requests=20, window_seconds=60, per_user=True),
    # FERPA breach prevention (ferpa_guard): reads are bounded
    # per user; the staff endpoint shares one bucket across all
    # students so an instructor cannot bypass the limit by
    # rotating students (per_endpoint=False).
    "education_record_read": RateLimitConfig(max_requests=30, window_seconds=60),
    "education_record_staff_read": RateLimitConfig(
        max_requests=60, window_seconds=60, per_endpoint=False),
    "education_record_export": RateLimitConfig(
        max_requests=5, window_seconds=3600),
    # Per-course attendance print/export (§5.1). One bucket per
    # user across every offering and student (per_endpoint=False),
    # so rotating courses cannot buy more PDF renders — rendering
    # is the expensive part of a roster export. Reads and downloads
    # share it: both cost the same work.
    "attendance_report": RateLimitConfig(
        max_requests=30, window_seconds=60, per_endpoint=False),
    # Per-assessment result print/export (§5.1). One bucket per
    # user across assessments and students (per_endpoint=False):
    # the same result can be pulled for many students, and the
    # document render is the expensive part.
    "assessment_result": RateLimitConfig(
        max_requests=30, window_seconds=60, per_endpoint=False),
}


# Simple in-memory rate limiter (production: Redis-based sliding window)
# Fixed-window rate limiter backed by the shared cache (Redis in production).
# Atomic add/incr per (rule, window) key → correct across all workers/processes.
_RATE_LIMIT_KEY_PREFIX = "rl:"


def _rate_limit_cache_key(bucket_key: str, window_start: int) -> str:
    return f"{_RATE_LIMIT_KEY_PREFIX}{bucket_key}:{window_start}"


def check_rate_limit(
    request: HttpRequest,
    limit_key: str = "default",
) -> tuple[bool, int]:
    """
    Check if the request exceeds the configured rate limit.

    Args:
        request: The Django request.
        limit_key: Key into DEFAULT_RATE_LIMITS ("default", "login", etc.).

    Returns:
        (is_allowed, retry_after_seconds)
    """
    # Dev/test affordance: when DEBUG is on (local dev server), rate limiting
    # is effectively disabled so interactive testing is never throttled.
    # Production (DEBUG=False) is unaffected.
    from django.conf import settings as dj_settings
    if getattr(dj_settings, "DEBUG", False) and getattr(
        dj_settings, "DISABLE_RATE_LIMIT_IN_DEBUG", True
    ):
        return True, 0

    config = DEFAULT_RATE_LIMITS.get(limit_key, DEFAULT_RATE_LIMITS["default"])

    # Build bucket key
    parts = [limit_key]
    if config.per_endpoint:
        parts.append(request.path)
    if config.per_user:
        parts.append(str(getattr(request.user, 'id', 'anonymous')))
    if config.per_ip:
        ip = request.META.get("REMOTE_ADDR", "unknown")
        parts.append(ip)

    bucket_key = ":".join(parts)
    now = int(time.time())
    window_start = now - (now % config.window_seconds)  # fixed window boundary
    window_end = window_start + config.window_seconds

    cache_key = _rate_limit_cache_key(bucket_key, window_start)
    retry_after = max(1, window_end - now)

    try:
        # Atomic create-if-absent: first request in the window initializes the
        # counter; everyone else increments. Redis LOCHEXPIRE sets the TTL only
        # on creation, so the window never outlives its slot.
        if not cache.add(cache_key, 1, timeout=config.window_seconds + 1):
            try:
                count = cache.incr(cache_key)
            except ValueError:
                count = 1  # expired between add and incr — treat as first hit
        else:
            count = 1
    except Exception:
        # Cache unavailable — fail open rather than taking the API down
        return True, 0

    if count > config.max_requests:
        return False, retry_after
    return True, 0


def rate_limit(limit_key: str = "default"):
    """
    Decorator to apply rate limiting to a DRF view.

    Usage:
        @rate_limit("login")
        @api_view(["POST"])
        def login_view(request):
            ...
    """
    def decorator(view_func: Callable) -> Callable:
        @wraps(view_func)
        def wrapper(*args, **kwargs):
            # Works on function views (request, ...) and DRF viewset
            # actions (viewset, request, ...): the request is whichever
            # leading argument looks like one. (BulkImportViewSet actions
            # previously crashed here outside DEBUG.)
            request = next(
                (a for a in args[:2]
                 if hasattr(a, "path") and hasattr(a, "user")),
                args[0],
            )
            allowed, retry_after = check_rate_limit(request, limit_key)
            if not allowed:
                return too_many_requests(
                    retry_after=retry_after,
                    detail=f"Rate limit exceeded for '{limit_key}'. Retry after {retry_after}s.",
                )
            return view_func(*args, **kwargs)
        return wrapper
    return decorator


class LenientFormatContentNegotiation(DefaultContentNegotiation):
    """Content negotiation that tolerates unknown ``?format=`` values.

    DRF's default negotiation raises Http404 from ``filter_renderers``
    when the format query parameter matches no registered renderer —
    so a request for ``?format=pdf`` would 404 before a view that
    serves the PDF itself (as a plain ``HttpResponse``, not through
    a DRF renderer) ever runs. With this class, an unmatched format
    falls back to the default renderer set and the view decides how
    to answer (e.g. render the document, or reject with a proper
    400 naming the supported formats).
    """

    def filter_renderers(self, renderers, format):
        filtered = [
            renderer for renderer in renderers
            if renderer.format == format
        ]
        return filtered or renderers
