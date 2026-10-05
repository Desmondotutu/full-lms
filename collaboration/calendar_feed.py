"""
Unified calendar — ICS and CalDAV output (Phase 4 Sprint 19, task 1).

The existing ``academic.services.ics_service`` renders ``CalendarEvent`` rows
— the *hand-authored* calendar. That is a different calendar from the unified
one: a student's flight booking and their booked classroom are not
``CalendarEvent`` rows and would never appear in the old feed. This module
renders :class:`~collaboration.calendar_sources.UnifiedEvent`, so subscribing
from Apple/Outlook/Google gives the same day the platform shows.

Two things this file is careful about, both learned the hard way elsewhere in
the codebase:

**Line folding.** RFC 5545 requires content lines longer than 75 octets to be
folded, and a DESCRIPTION longer than that is not rare. An unfolded line is
rejected by some clients and silently truncated by others.

**Stable UIDs.** ``UID`` decides whether an external client treats a changed
event as *updated* or as *deleted and re-added*. The uid is
``source:pk`` from the aggregate, so a rescheduled flight updates in place in
every subscribed calendar instead of appearing twice.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone as dt_timezone
from typing import Iterable

from django.utils import timezone

ICS_CONTENT_TYPE = "text/calendar; charset=utf-8"
PRODUCT_ID = "-//AviatoLMS//Unified Schedule//EN"


# ── RFC 5545 primitives ─────────────────────────────────────────────────────

def ics_escape(text: str) -> str:
    """
    Escape a TEXT value per RFC 5545 §3.3.11.

    Order matters: backslashes first, or the backslashes introduced by the
    later replacements get escaped again and the client shows literal ``\\n``.
    """
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def fold(line: str) -> list:
    """
    Fold one content line to 75-octet chunks (RFC 5545 §3.1).

    Folding counts *octets*, not characters, and a multi-byte character must
    not be split across the fold — a client decoding a broken sequence either
    drops the event or shows replacement glyphs.
    """
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return [line]

    chunks = []
    current = b""
    limit = 75
    for ch in line:
        encoded = ch.encode("utf-8")
        if len(current) + len(encoded) > limit:
            chunks.append(current.decode("utf-8"))
            current = b""
            limit = 74  # continuation lines carry a leading space
        current += encoded
    if current:
        chunks.append(current.decode("utf-8"))
    return [chunks[0]] + [" " + c for c in chunks[1:]]


def _dt_utc(value: datetime) -> str:
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return timezone.localtime(value, dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _date_utc(value: datetime) -> str:
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return timezone.localtime(value, dt_timezone.utc).strftime("%Y%m%d")


def ics_uid(raw_uid: str) -> str:
    """
    Qualify an aggregate uid into a globally unique one.

    The aggregate's uid is tenant-local (``flight:12``), so a user who ever
    subscribes two tenants into one calendar client would get colliding
    events and one tenant's flights would overwrite the other's.
    """
    return f"{raw_uid}@aviatolms"


# ── Event rendering ─────────────────────────────────────────────────────────

def event_to_vevent(ev, stamp: datetime, uid_domain: str = "aviatolms") -> list:
    """Render one :class:`UnifiedEvent` as VCALENDAR content lines."""
    lines = [
        "BEGIN:VEVENT",
        f"UID:{ics_uid(ev.uid)}@{uid_domain}",
        f"DTSTAMP:{_dt_utc(stamp)}",
    ]

    if ev.all_day:
        lines.append(f"DTSTART;VALUE=DATE:{_date_utc(ev.start)}")
        lines.append(f"DTEND;VALUE=DATE:{_date_utc(ev.end)}")
    else:
        lines.append(f"DTSTART:{_dt_utc(ev.start)}")
        lines.append(f"DTEND:{_dt_utc(ev.end)}")

    lines.append(f"SUMMARY:{ics_escape(ev.title)}")

    if ev.location:
        lines.append(f"LOCATION:{ics_escape(ev.location)}")
    if ev.description:
        lines.append(f"DESCRIPTION:{ics_escape(ev.description)}")
    if ev.url:
        lines.append(f"URL:{ics_escape(ev.url)}")
    if ev.course_code:
        lines.append(f"CATEGORIES:{ics_escape(ev.course_code)}")

    # A cancelled event is emitted, not dropped: the aggregate's whole failure
    # mode is someone finding out at the gate that it was cancelled.
    if ev.status == "cancelled":
        lines.append("STATUS:CANCELLED")
    else:
        lines.append("STATUS:CONFIRMED")

    # Traceability: a support question about a phantom calendar entry is
    # answerable from the feed alone if the feed says which table it came from.
    lines.append(f"X-AVIATO-SOURCE:{ics_escape(ev.source)}")
    lines.append(f"X-AVIATO-KIND:{ics_escape(ev.kind)}")
    if ev.course_offering_id:
        lines.append(f"X-AVIATO-OFFERING:{ev.course_offering_id}")

    lines.append("TRANSP:OPAQUE")
    lines.append("END:VEVENT")
    return lines


def build_unified_ics(
    events: Iterable,
    calendar_name: str = "AviatoLMS",
    *,
    stamp: datetime = None,
    uid_domain: str = "aviatolms",
) -> str:
    """
    Render a whole VCALENDAR document from unified events.

    ``REFRESH-INTERVAL`` and ``X-PUBLISHED-TTL`` tell clients how often to
    re-poll. One hour matches how quickly this project's schedule changes
    (room swaps, live-session cancellations) without hammering the API.

    ``DTSTAMP`` defaults to the **latest event**, not to now. A stamp that
    changes on every render makes every response byte-different, so the ETag
    never matches and ``If-None-Match`` can never earn its 304 — the client
    re-downloads the whole calendar on every poll, which is the opposite of
    what subscribing by CalDAV is for.
    """
    events = list(events)
    stamp = stamp or _data_stamp(events)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODUCT_ID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{ics_escape(calendar_name)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]
    for ev in events:
        lines.extend(event_to_vevent(ev, stamp, uid_domain=uid_domain))
    lines.append("END:VCALENDAR")

    folded = []
    for line in lines:
        folded.extend(fold(line))
    return "\r\n".join(folded) + "\r\n"


def _data_stamp(events: list) -> datetime:
    """
    A deterministic DTSTAMP derived from the events themselves.

    The latest start is a reasonable "when this schedule was last changed"
    proxy, and an empty calendar gets the Unix epoch rather than now() — the
    point is that identical data produces identical bytes.
    """
    if not events:
        return datetime(1970, 1, 1, tzinfo=dt_timezone.utc)
    starts = []
    for ev in events:
        value = ev.start
        if timezone.is_naive(value):
            value = timezone.make_aware(value)
        starts.append(value)
    return max(starts)


def build_single_event_ics(ev, *, stamp: datetime = None) -> str:
    """A one-VEVENT VCALENDAR — the CalDAV object resource."""
    stamp = stamp or _data_stamp([ev])
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODUCT_ID}",
        "CALSCALE:GREGORIAN",
    ]
    lines.extend(event_to_vevent(ev, stamp))
    lines.append("END:VCALENDAR")

    folded: list = []
    for line in lines:
        # ``fold`` returns the pieces of one line; they have to be spliced
        # into the document, not joined as a nested sequence.
        folded.extend(fold(line))
    return "\r\n".join(folded) + "\r\n"


def etag_for(body: str) -> str:
    """
    Weak-content ETag for conditional requests.

    CalDAV clients poll on a timer and re-fetch everything when they do;
    a correct ETag turns that into a 304 with no body, which is the whole
    reason CalDAV is pleasant to host.
    """
    return '"' + hashlib.md5(body.encode("utf-8")).hexdigest() + '"'