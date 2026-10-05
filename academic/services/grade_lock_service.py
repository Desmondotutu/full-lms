"""
Grade-entry soft-locking (suggested-feature 4.3).

When an instructor or TA is editing scores for an offering, a short-lived
Redis lock prevents accidental concurrent overwrites by another grader.
Locks are advisory and expire automatically (TTL), so a crashed browser tab
never wedges the gradebook.
"""
from __future__ import annotations

import logging

from django.core.cache import cache

logger = logging.getLogger(__name__)

LOCK_TTL_SECONDS = 120  # short-lived; renewed by activity
LOCK_KEY = "gradebook:lock:offering:{offering_id}"


class GradebookLocked(Exception):
    """Raised when another grader holds the offering lock."""

    def __init__(self, holder: str, expires_in: int):
        self.holder = holder
        self.expires_in = expires_in
        super().__init__(
            f"Gradebook for this offering is being edited by {holder}; "
            f"try again in ~{expires_in}s."
        )


def acquire_grade_lock(*, offering_id: int, holder: str, ttl: int = LOCK_TTL_SECONDS) -> bool:
    """Try to take the offering's grade-entry lock. True when acquired.

    Re-entrant: the same holder re-taking (or refreshing) their own lock
    succeeds and extends the TTL — a grader never blocks themselves, so an
    explicit "Lock" control in the UI cannot turn into self-lockout on the
    next save. A *different* holder still gets False → the caller's 409.
    """
    key = LOCK_KEY.format(offering_id=offering_id)
    # add() is atomic: only one client wins when the key is absent.
    acquired = cache.add(key, holder, timeout=ttl)
    if not acquired and cache.get(key) == holder:
        # Lost the race only to ourselves — extend and count as acquired.
        acquired = cache.touch(key, timeout=ttl)
    if acquired:
        logger.debug("Grade lock acquired offering=%s holder=%s", offering_id, holder)
    return acquired


def release_grade_lock(*, offering_id: int, holder: str) -> None:
    """Release the lock only if we still hold it (cache.delete_pattern-free)."""
    key = LOCK_KEY.format(offering_id=offering_id)
    if cache.get(key) == holder:
        cache.delete(key)


def refresh_grade_lock(*, offering_id: int, holder: str, ttl: int = LOCK_TTL_SECONDS) -> None:
    """Extend the TTL while a grader is still actively editing."""
    key = LOCK_KEY.format(offering_id=offering_id)
    if cache.get(key) == holder:
        cache.touch(key, timeout=ttl)


def current_lock_holder(*, offering_id: int) -> str | None:
    return cache.get(LOCK_KEY.format(offering_id=offering_id))