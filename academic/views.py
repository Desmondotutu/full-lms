from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie


@ensure_csrf_cookie
def spa(request, path=""):
    """Serve the React SPA for all frontend routes.

    No @login_required — the React app handles auth state client-side.
    API endpoints enforce their own auth.

    @ensure_csrf_cookie forces Django to set the CSRF cookie so that
    the React SPA can include it in POST/PUT/DELETE requests.
    """
    return render(request, "academic/spa.html")
