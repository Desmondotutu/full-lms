from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie

#: PWA files that must answer at the site root with their real content
#: type (P3 item 11). The SPA fallback would otherwise serve index HTML
#: for /manifest.webmanifest and the icons, which silently breaks
#: installability in production (the Vite build emits them under
#: staticfiles/react/, like sw.js — see flexicash.urls.service_worker_view
#: for the same pattern). Whitelist only: this is not a static file server.
_PWA_FILES = {
    "manifest.webmanifest": "application/manifest+json",
    "favicon.svg": "image/svg+xml",
    "icons/icon-192.png": "image/png",
    "icons/icon-512.png": "image/png",
    "icons/icon-maskable-512.png": "image/png",
    "icons/apple-touch-icon.png": "image/png",
}


def _pwa_file_response(path):
    content_type = _PWA_FILES.get(path)
    if content_type is None:
        return None
    for root in (
        Path(settings.BASE_DIR) / "staticfiles" / "react",
        Path(settings.BASE_DIR) / "frontend" / "public",
    ):
        candidate = root / path
        if candidate.is_file():
            response = HttpResponse(
                candidate.read_bytes(), content_type=content_type,
            )
            response["Cache-Control"] = "public, max-age=86400"
            return response
    return None


@ensure_csrf_cookie
def spa(request, path=""):
    """Serve the React SPA for all frontend routes.

    No @login_required — the React app handles auth state client-side.
    API endpoints enforce their own auth.

    @ensure_csrf_cookie forces Django to set the CSRF cookie so that
    the React SPA can include it in POST/PUT/DELETE requests.
    """
    # The SPA catch-all regex captures no group, so fall back to the
    # request path itself for the PWA whitelist check.
    pwa = _pwa_file_response(path or request.path.lstrip("/"))
    if pwa is not None:
        return pwa
    return render(request, "academic/spa.html")
