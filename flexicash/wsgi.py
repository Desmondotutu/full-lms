"""
WSGI config for flexicash project.
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "flexicash.settings")
application = get_wsgi_application()

# Read every plugin manifest before serving. A broken manifest raises here,
# so the server does not start (ADR-004, gap-closure Phase 2.2).
from core_platform.plugins import preflight  # noqa: E402

preflight()
