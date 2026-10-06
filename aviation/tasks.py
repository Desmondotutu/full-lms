"""
Celery tasks for the aviation app (Sprint 27).

The expiry sweep is the platform's safety net: the in-app alert exists
as an API (``POST /api/aviation/currency/alerts/``) and a management
command (``alert_licence_expiry``), and this is the scheduled third
leg — a credential that quietly lapses because nobody pressed a button
is exactly the failure mode the sweep exists to prevent.

Tenancy follows the pattern academic.tasks established: the task runs in
the worker's schema context, and per-tenant sweeps use the management
command. Beat schedule: flexicash/settings.py CELERY_BEAT_SCHEDULE.
"""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)

#: Days before expiry the sweep starts warning (the API default too).
DEFAULT_HORIZON_DAYS = 30


def sweep_licence_expiry(horizon_days: int = DEFAULT_HORIZON_DAYS) -> dict:
    """Fan out expiry alerts for every credential lapsing in the horizon.

    Delegates to the same ``send_expiry_alerts`` the API and command use,
    so there is one scan to reason about rather than three that drift.
    """
    from .services.licensing import send_expiry_alerts

    result = send_expiry_alerts(horizon_days=horizon_days)
    logger.info(
        "licence expiry sweep: %(pilots)s pilots, %(alerts)s alerts",
        result)
    return result


@shared_task
def alert_licence_expiry_nightly() -> dict:
    """Beat entry: nightly currency/medical/licence expiry alerts."""
    return sweep_licence_expiry()
