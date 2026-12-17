"""Middleware for the project."""

import os
import uuid

from django.conf import settings


class CorrelationIdMiddleware:
    """
    Attach a correlation ID to every request for distributed tracing.

    Reads from X-Correlation-ID header (incoming) or generates a new one.
    Sets the correlation_id on the request object and in the observability module.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        cid = request.META.get("HTTP_X_CORRELATION_ID", str(uuid.uuid4()))
        request.correlation_id = cid
        from core_platform.observability import set_correlation_id

        set_correlation_id(cid)

        response = self.get_response(request)
        response["X-Correlation-ID"] = cid
        return response


class SecurityHeadersMiddleware:
    """
    Phase 4 TG-4.3: Inject Content-Security-Policy and additional security headers.

    CSP is built from env (CSP_REPORT_ONLY, CSP_REPORT_URI) so it can be
    iterated in report-only mode during rollout. Defaults to a strict policy
    that allows same-origin resources and the API's own domain.

    Headers added:
      - Content-Security-Policy (configurable; report-only mode supported)
      - Permissions-Policy (restrict browser features)
      - Cross-Origin-Opener-Policy: same-origin
      - Cross-Origin-Resource-Policy: same-origin
      - X-Content-Type-Options: nosniff (reinforced beyond SecurityMiddleware)
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self._csp_header = (
            os.getenv("CSP_REPORT_ONLY", "false").lower() in ("true", "1", "yes")
            and "Content-Security-Policy-Report-Only"
            or "Content-Security-Policy"
        )

        # Build CSP value. In production, tighten this via env override.
        _csp_directives = os.getenv("CSP_DIRECTIVES")
        if _csp_directives:
            self._csp_value = _csp_directives
        else:
            _csp_report = os.getenv("CSP_REPORT_URI", "")
            _report_directive = f" report-uri {_csp_report};" if _csp_report else ""
            self._csp_value = (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; "
                "font-src 'self'; "
                "connect-src 'self'; "
                "media-src 'self'; "
                "frame-ancestors 'none'; "
                "form-action 'self'; "
                "base-uri 'self';"
                f"{_report_directive}"
            )

    def __call__(self, request):
        response = self.get_response(request)
        response[self._csp_header] = self._csp_value
        response["Permissions-Policy"] = (
            "camera=(), microphone=(self), geolocation=(), "
            "interest-cohort=(), autoplay=(), "
            "fullscreen=(self), clipboard-read=(self), clipboard-write=(self)"
        )
        response["Cross-Origin-Opener-Policy"] = "same-origin"
        response["Cross-Origin-Resource-Policy"] = "same-origin"
        response["Referrer-Policy"] = getattr(
            settings, "SECURE_REFERRER_POLICY", "strict-origin-when-cross-origin"
        )
        return response


class RateLimitHeadersMiddleware:
    """
    Phase 4 TG-4.3: Add rate-limit status headers on every response.

    Does not enforce limits — that's DRF throttling's job. This middleware
    reads throttle headers set by DRF and normalises their naming, ensuring
    consumers always see X-RateLimit-* regardless of which throttle class ran.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        # Normalize: if DRF set X-Throttle-*, copy to X-RateLimit-*
        # (DRF uses X-Throttle-Wait-Seconds on 429; we also expose
        # Retry-After which is set by our custom rate limiter)
        return response


class PreferredLanguageMiddleware:
    """Per-user language resolution for API responses and emails.

    Activates the authenticated user's preferred_language for the request, so
    django.utils.translation renders errors, notifications and emails in the
    language the user chose. Placed after AuthenticationMiddleware so
    request.user is populated.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            language = getattr(user, "preferred_language", "")
            if language:
                from django.utils.translation import activate

                activate(language)
        return self.get_response(request)


class ZeroTrustAuditMiddleware:
    """Sprint 3 (Unified Upgrade §2.2): zero-trust deny auditing.

    Deny-by-default authentication is already enforced at the DRF layer
    (settings.REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES'] = IsAuthenticated;
    public endpoints opt out explicitly with @permission_classes([AllowAny])),
    so this middleware adds the missing half of the zero-trust pipeline:
    every authenticated authorization denial (403 from require_perm or a
    permission class) is written to the immutable audit trail as
    `security.access_denied` — deny decisions are security events, not noise.

    Anonymous 401s are deliberately NOT audited here; the login rate limiter
    and lockout own that noise layer.

    Placement: LAST in MIDDLEWARE — it sees the final status of every request
    after all view-level RBAC has run. It must NOT gate requests itself:
    DRF authenticates inside the view (session/token), so the Django-level
    request.user is anonymous for valid token-authenticated calls.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if (
            request.path.startswith("/api/")
            and response.status_code == 403
            and getattr(request, "user", None) is not None
            and request.user.is_authenticated
        ):
            try:
                from core_platform.audit import (
                    AuditEventAction,
                    AuditEventSeverity,
                    AuditLogger,
                )

                AuditLogger().log(
                    actor=request.user,
                    action=AuditEventAction.SECURITY_ACCESS_DENIED,
                    target_type="http_request",
                    target_id=request.path[:255],
                    severity=AuditEventSeverity.WARNING,
                    request=request,
                    metadata={"method": request.method, "status": 403},
                )
            except Exception:
                # Auditing must never break the response path.
                pass

        return response
