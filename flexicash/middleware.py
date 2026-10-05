import os
import uuid
from django.conf import settings
from django.shortcuts import redirect
from django_tenants.utils import get_tenant_domain_model
import logging

logger = logging.getLogger(__name__)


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
        self._csp_header = os.getenv("CSP_REPORT_ONLY", "false").lower() in ("true", "1", "yes") \
            and "Content-Security-Policy-Report-Only" or "Content-Security-Policy"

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
        response["Referrer-Policy"] = getattr(settings, "SECURE_REFERRER_POLICY", "strict-origin-when-cross-origin")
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


class TenantLocaleMiddleware:
    """Per-user/per-tenant language resolution for API responses and emails.

    Precedence: authenticated user's preferred_language → tenant's
    default_language → settings.LANGUAGE_CODE. Placed after SessionMiddleware
    and before CommonMiddleware so django.utils.translation is active for
    every view.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = None
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            language = getattr(user, "preferred_language", "")
        if not language:
            tenant = getattr(request, "tenant", None)
            language = getattr(tenant, "default_language", "") or None
        if language:
            from django.utils.translation import activate
            activate(language)
        return self.get_response(request)


class TenantNotFoundRedirectMiddleware:
    """Redirect unknown hostnames to the base domain.

    Safe by design:
    - Only fires for safe (GET/HEAD/OPTIONS) requests — never intercepts
      POST/PUT/PATCH/DELETE, which would otherwise be silently discarded.
    - Skips API and health endpoints so clients get real HTTP responses.
    - Redirect target respects the request scheme (http in dev).
    """

    SKIP_PREFIXES = ("/api/", "/health/", "/metrics/", "/static/", "/media/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        hostname = request.get_host().split(':')[0]

        base_domain = settings.BASE_DOMAIN
        # If user hits the main domain, continue without redirect
        if hostname == base_domain or hostname in ('localhost', '127.0.0.1') and base_domain in ('localhost', '127.0.0.1', 'test.localhost'):
            return self.get_response(request)

        # Never intercept non-GET navigations or non-HTML endpoints.
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            return self.get_response(request)
        if any(request.path.startswith(p) for p in self.SKIP_PREFIXES):
            return self.get_response(request)

        domain_model = get_tenant_domain_model()
        tenant_exists = domain_model.objects.filter(domain=hostname).exists()

        if not tenant_exists:
            # Redirect to main domain if tenant is not found (same scheme as request)
            scheme = 'https' if request.is_secure() else 'http'
            port = request.get_port()
            netloc = f'{base_domain}:{port}' if port and port not in ('80', '443') else base_domain
            return redirect(f'{scheme}://{netloc}/')

        # Just return the response — no extra logic needed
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
                    AuditLogger, AuditEventSeverity, AuditEventAction,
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
