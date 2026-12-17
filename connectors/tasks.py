"""
Celery tasks for outbound webhook delivery (Phase 5 §5.3.2).

The retry task drives the dispatch engine's dead-letter discipline:
every failed delivery whose backoff window has elapsed is re-attempted
by ``dispatch.retry_due_deliveries`` until it either lands (delivered)
or exhausts ``max_attempts`` and is parked in the DLQ for a human's
manual replay. Beat schedule: flexicash/settings.py CELERY_BEAT_SCHEDULE.
"""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task
def retry_webhook_deliveries() -> dict:
    """Beat entry: re-attempt due failed outbound webhook deliveries."""
    from .dispatch import retry_due_deliveries

    result = retry_due_deliveries()
    logger.info("outbound webhook retry sweep: %s", result)
    return result
