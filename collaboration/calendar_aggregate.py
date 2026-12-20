"""
Unified calendar — the aggregate (Phase 4 Sprint 19, task 1).

:mod:`collaboration.calendar_sources` knows how to read each table;
this module decides which of them to read, what to do when one of them
fails, and how the rows relate to each other.

Three decisions live here:

**A failing source degrades, it does not fail the request.** Six adapters
over five subsystems means one broken query would otherwise 500 a student's
whole day. Each adapter runs isolated; its failure is reported in
``sources_degraded`` and the rest of the calendar still renders. The API
surfaces that map so a client can say "sessions unavailable" rather than
implying the day is empty.

**Bookings beat the published timetable.** A course publishes
``schedule_days`` + times, and separately books rooms. When both describe the
same meeting, the booking is what happened — room change, time change,
cancellation — so the synthetic timetable entry yields. Without this rule a
student sees the same class twice.

**Cancellation is shown, not hidden.** A cancelled session still belongs in
a calendar (with ``status='cancelled'``) because the whole failure mode of
aggregation is a person finding out at the gate that it was cancelled. It is
*omitted* only if the caller asks for scheduled-only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Optional

from collaboration.calendar_sources import (
    REGISTRY,
    UnifiedEvent,
    Window,
    offering_course_map,
    offering_ids_for,
    source_keys,
)

logger = logging.getLogger(__name__)


@dataclass
class CalendarResult:
    window: Window
    events: list = field(default_factory=list)
    sources_queried: list = field(default_factory=list)
    sources_degraded: dict = field(default_factory=dict)
    subscriptions_applied: dict = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return not self.sources_degraded

    def by_day(self) -> list:
        """
        Events grouped into ``(date, [events])`` in calendar order.

        This is the shape the day/week view wants, and it is computed from the
        *tenant's* day boundary (UTC here) rather than the browser's — a
        student in Auckland and a controller in Frankfurt must agree on which
        day a 23:30Z flight belongs to.
        """
        buckets: dict = {}
        for ev in sorted(self.events, key=lambda e: (e.start, e.uid)):
            key = ev.start.date()
            buckets.setdefault(key, []).append(ev)
        return [(day, buckets[day]) for day in sorted(buckets)]

    def as_dict(self) -> dict:
        return {
            "events": [e.as_dict() for e in self.events],
            "window": {"start": self.window.start, "end": self.window.end},
            "sources_queried": self.sources_queried,
            "sources_degraded": self.sources_degraded,
            "subscriptions": self.subscriptions_applied,
            "complete": self.complete,
        }


def active_sources(user) -> dict:
    """
    ``{source_key: color}`` for the sources this user has switched on.

    Default-on: a source is included unless a ``CalendarSubscription`` row
    says otherwise, and a colour override replaces the registry default.
    """
    from collaboration.models import CalendarSubscription

    overrides = {
        row.source: row
        for row in CalendarSubscription.objects.filter(user=user)
    }
    out = {}
    for key in source_keys():
        row = overrides.get(key)
        if row is not None and not row.is_enabled:
            continue
        spec = REGISTRY[key]
        color = (row.color_override if row and row.color_override else spec.default_color)
        out[key] = color
    return out


def build_calendar(
    *,
    user,
    window: Window,
    sources: Optional[list] = None,
    include_cancelled: bool = True,
    max_events: int = 500,
) -> CalendarResult:
    """
    Assemble one user's unified calendar for ``window``.

    ``sources`` narrows to a subset (the API's ``?sources=flight,live``); it
    is still intersected with the user's subscriptions, so a client cannot
    re-enable something the user switched off.
    """
    enabled = active_sources(user)
    requested = [s for s in (sources or source_keys()) if s in enabled]
    unknown = [s for s in (sources or []) if s not in REGISTRY]

    offering_ids = offering_ids_for(user)
    course_codes = offering_course_map(offering_ids)

    result = CalendarResult(window=window, subscriptions_applied=enabled)
    events: list = []
    for key in requested:
        spec = REGISTRY[key]
        try:
            collected = spec.collect(
                user=user,
                window=window,
                offering_ids=offering_ids,
                course_codes=course_codes,
            )
        except Exception as exc:  # noqa: BLE001 - one bad adapter must not 500
            logger.exception("Calendar source %r failed", key)
            result.sources_degraded[key] = f"{type(exc).__name__}: {exc}"
            continue
        result.sources_queried.append(key)
        color = enabled.get(key) or spec.default_color
        events.extend(_with_color(collected, color))

    if unknown:
        result.sources_degraded["requested"] = f"unknown source(s): {', '.join(unknown)}"

    if not include_cancelled:
        events = [e for e in events if e.status != "cancelled"]

    events = assemble_events(events)
    events.sort(key=lambda e: (e.start, e.source, e.uid))

    if len(events) > max_events:
        logger.warning(
            "Unified calendar truncated: %d events requested, %d returned",
            len(events), max_events,
        )
        events = events[:max_events]

    result.events = events
    return result


def assemble_events(events: list) -> list:
    """
    The two relational rules, applied to any collection of events.

    Public because the course-scoped calendar
    (``academic.api.calendar_views.OfferingCalendarView``) assembles its own
    subset from the same adapters and must resolve duplicates the same way:
    a student seeing the same class twice because the two calendars disagree
    is the failure this pair of rules exists to prevent, and a second copy
    of them would drift.
    """
    return _bookings_win_over_timetable(_dedupe(events))


def _with_color(events: list, color: str) -> list:
    """
    Apply the resolved source colour to events that have none.

    An adapter that set a colour (deadline red, an author's chosen calendar
    colour) keeps it — that is author intent, and a source-level subscription
    override should not flatten it for every event in the source.
    """
    return [ev if ev.color else replace(ev, color=color) for ev in events]


def _dedupe(events: list) -> list:
    """
    Collapse repeated ``uid``s, keeping the first.

    Two adapters can legitimately return the same uid — a live session that
    also has a mirrored ``CalendarEvent`` produces ``live:12`` and
    ``manual:88``, not the same uid, so this is a safety net for retried
    expansions rather than a merge policy. Keeping the first (in registry
    order, which is the deliberate-order source list) means a real booking is
    never overwritten by a synthetic one.
    """
    seen = set()
    out = []
    for ev in events:
        if ev.uid in seen:
            logger.debug("Duplicate calendar uid %s dropped", ev.uid)
            continue
        seen.add(ev.uid)
        out.append(ev)
    return out


def _bookings_win_over_timetable(events: list) -> list:
    """
    Drop timetable entries a real booking already covers.

    Only for the same offering *and* the same day *and* an overlapping time
    range: an offering can legitimately have two meetings on one day, and
    suppressing the whole day because one was booked would hide the other.
    """
    booked: dict = {}
    for ev in events:
        if ev.source != "classroom" or not ev.course_offering_id:
            continue
        booked.setdefault((ev.course_offering_id, ev.start.date()), []).append(ev)

    out = []
    for ev in events:
        if ev.source == "schedule" and ev.course_offering_id:
            same_day = booked.get((ev.course_offering_id, ev.start.date()), [])
            if any(b.start < ev.end and b.end > ev.start for b in same_day):
                logger.debug(
                    "Timetable entry %s superseded by a booking", ev.uid,
                )
                continue
        out.append(ev)
    return out


def default_window(days_back: int = 0, days_forward: int = 7) -> Window:
    """
    The window the UI asks for by default: now to a week out.

    ``days_back`` exists because a deadline this morning that closes at
    17:00 belongs on today's page even when the page is opened at 18:00 —
    a default that starts at ``now`` would hide it.
    """
    from django.utils import timezone

    start = timezone.now() - timedelta(days=days_back)
    return Window(start=start, end=start + timedelta(days=days_back + days_forward))