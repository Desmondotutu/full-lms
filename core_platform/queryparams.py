"""
Query-parameter parsing that is honest about what it received (Sprint 19).

A query string decodes ``+`` as a space. So ``?at=2026-10-05T09:00:00+00:00``
arrives as ``2026-10-05T09:00:00 00:00``, ``datetime.fromisoformat`` rejects
it, and the two endpoints that hit this silently substituted ``now`` — an
operator asking for a moment got a different one with nothing in the
response to say so (TEST_FINDINGS.md §6w).

:func:`parse_iso_instant` therefore restores the offset before giving up. It
exists as one function so the next endpoint does not write a fourth variant
of the same tolerant-but-silent parser.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from typing import Optional

from django.utils import timezone

#: ``YYYY-MM-DDTHH:MM[:SS][.ffffff] <±HH:MM>`` — the shape a decoded
#: ``+00:00`` leaves behind. Anchored on the space so a date-only value
#: (``2026-10-05``) is not mistaken for one.
_DECODED_OFFSET = re.compile(
    r"^(?P<head>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?) (?P<sign>[+-])(?P<off>\d{2}):?(\d{2})$"
)


def parse_iso_instant(
    raw: str,
    *,
    default_tz=None,
) -> Optional[datetime]:
    """
    Parse an ISO-8601 instant from a query parameter.

    Returns an aware ``datetime``, or ``None`` when the value cannot be read
    at all. Returning ``None`` is the whole point: callers decide whether
    that is a 400 (loud) or a documented default, and neither silently
    pretends the value parsed.

    Accepts date-only (``2026-10-05``) and bare times (``09:00``), which are
    interpreted in ``default_tz`` (the project default, UTC) — those have no
    offset for a client to have mangled.
    """
    if raw is None:
        return None
    value = str(raw).strip()
    if not value:
        return None

    candidate = value
    match = _DECODED_OFFSET.match(value)
    if match:
        # Rebuild what the client actually sent: ``+00:00`` -> ``+00:00``.
        candidate = f"{match.group('head')}{match.group('sign')}{match.group('off')}:00"

    try:
        parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
    except ValueError:
        parsed = None

    if parsed is None and " " in candidate:
        # Tolerate a space separator that is not a mangled offset.
        try:
            parsed = datetime.fromisoformat(candidate.replace(" ", "T", 1))
        except ValueError:
            parsed = None

    if parsed is None:
        return None

    if len(value) == 10:  # date only
        parsed = datetime.combine(parsed.date(), time(0, 0))
    elif "T" not in value and "t" not in value:
        return None

    if timezone.is_naive(parsed):
        # ``django.utils.timezone.utc`` is deprecated and removed in Django 6.
        parsed = timezone.make_aware(parsed, default_tz or dt_timezone.utc)
    return parsed


def parse_iso_date(raw: str) -> Optional[date]:
    """Parse a calendar date (``YYYY-MM-DD``), or ``None``."""
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def day_window(day: date, tz=None) -> tuple:
    """``(start, end)`` covering one whole local calendar day."""
    tz = tz or dt_timezone.utc
    start = timezone.make_aware(datetime.combine(day, time(0, 0)), tz)
    return start, start + timedelta(days=1)