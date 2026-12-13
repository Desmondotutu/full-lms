"""
Django app configuration for core_platform.

Wires up signal handlers and startup tasks including:
  - Celery task metrics (via core_platform.metrics)
  - Sentry initialization (deferred to settings.py for env-var ordering)

Signals are connected at import time in core_platform.metrics, so we
just ensure the module is loaded when Django starts.
"""

from django.apps import AppConfig


class CorePlatformConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core_platform"
    verbose_name = "AviatoLMS Core Platform"

    def ready(self):
        """Wire up metrics signal handlers when Django is ready."""
        # Import metrics module to connect Celery signals
        try:
            import core_platform.metrics  # noqa: F401 — side-effect import
        except ImportError:
            pass

        # Import the plugin registry so its system checks run under
        # ``manage.py check`` (ADR-004, gap-closure Phase 2.1/2.2).
        import core_platform.plugins  # noqa: F401 — side-effect import
