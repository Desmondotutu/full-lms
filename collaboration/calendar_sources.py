"""
Unified calendar — the source registry (Phase 4 Sprint 19, task 1).

The acceptance criterion is a student's *day*: flight, class, live session
and deadline in one list. That data already exists, spread over five tables
written by four different sprints. This module is the seam that reads all of
them, so the unified calendar is never a second copy of a timetable that can
drift from the real one.

Every source is an adapter registered under a stable key. Adding a source
(one more booking system, one more calendar) is a class plus a
:func:`register` call — never a change to the aggregate, the API or the feed
(master plan standard 3). The key is also the wire format: it appears in the
API, in the ICS ``CATEGORIES``, and in ``CalendarSubscription.source``, so a
client can filter on it without a lookup table.

Scoping: each adapter is handed the caller's course-offering ids and must
respect them. ``None`` means *unrestricted* (a course-wide role) and ``[]``
means *belongs to nothing* — for a calendar the second is an empty day, not
every course. Conflating those two is the leak this module is written to
avoid, so the distinction is made once in :func:`offering_ids_for` and every
adapter branches on it.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from django.db.models import Q

logger = logging.getLogger(__name__)


# ── The event shape every adapter returns ────────────────────────────────────


@dataclass(frozen=True)
class UnifiedEvent:
    """
    One row in the unified calendar.

    ``uid`` must be stable across requests *and* survive the underlying row
    changing: it is what an external calendar client uses to decide an event
    was updated rather than deleted and re-added. So it is
    ``source:primary-key``, never generated, and never embeds the title or
    the start time.
    """

    uid: str
    source: str
    kind: str
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    location: str = ""
    description: str = ""
    url: str = ""
    status: str = "scheduled"
    color: str = ""
    """Empty means "use the source colour". An adapter sets it only when the
    row itself carries an author-chosen colour (a calendar event's, say), so
    that a per-source subscription override can still win where the source
    has no opinion of its own."""
    course_offering_id: int | None = None
    course_code: str = ""
    editable: bool = False
    meta: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "uid": self.uid,
            "source": self.source,
            "kind": self.kind,
            "title": self.title,
            "start": self.start,
            "end": self.end,
            "all_day": self.all_day,
            "location": self.location,
            "description": self.description,
            "url": self.url,
            "status": self.status,
            "color": self.color,
            "course_offering_id": self.course_offering_id,
            "course_code": self.course_code,
            "editable": self.editable,
            "meta": self.meta,
        }


@dataclass(frozen=True)
class Window:
    """Half-open time window: ``start <= t < end``."""

    start: datetime
    end: datetime

    def contains(self, value: datetime) -> bool:
        return self.start <= value < self.end

    def overlaps(self, start: datetime, end: datetime) -> bool:
        return start < self.end and end > self.start


@dataclass(frozen=True)
class SourceSpec:
    key: str
    label: str
    collect: Callable
    default_color: str


REGISTRY: dict = {}


def register(key: str, label: str, default_color: str):
    """Decorator putting an adapter in the registry under ``key``."""

    def wrap(fn):
        REGISTRY[key] = SourceSpec(
            key=key,
            label=label,
            collect=fn,
            default_color=default_color,
        )
        return fn

    return wrap


#: Display order. Anything registered later appends alphabetically.
SOURCE_ORDER = ["flight", "classroom", "live", "schedule", "deadline", "manual"]


def source_keys() -> list:
    known = [k for k in SOURCE_ORDER if k in REGISTRY]
    return known + sorted(k for k in REGISTRY if k not in SOURCE_ORDER)


# ── Helpers ─────────────────────────────────────────────────────────────────


def _utc(d: date) -> datetime:
    """Midnight UTC for an all-day event's DTSTART.

    ``django.utils.timezone.utc`` is deprecated and removed in Django 6, so
    the stdlib timezone is used directly.
    """

    return datetime.combine(d, time(0, 0)).replace(tzinfo=UTC)


def _day_end(d: date) -> datetime:
    """All-day VEVENTs must end on the *following* midnight, not the same one."""
    return _utc(d + timedelta(days=1))


#: Enrolment statuses that count as being *in* the course.
#:
#: "active" is the obvious one; "completed" is here because a student who has
#: finished the course is still in it — they read its discussions, still fly
#: its schedule, and the AI tutor has always accepted them. Filtering on
#: "active" alone gave every graduated user an empty calendar, which is how
#: the demo cohort (all ``completed``) rendered as "no courses at all".
#: This is the same vocabulary ``ai.tutor._may_ask`` uses.
MEMBERSHIP_STATUSES = ("active", "completed")


def offering_ids_for(user) -> list | None:
    """
    Course-offering ids the caller may see; ``None`` for *unrestricted*.

    Three membership paths count, because all three can be the only one a
    user has: a ``TeachingAssignment`` (TA or instructor), the offering's
    legacy ``instructor`` field, and an ``Enrollment`` in
    :data:`MEMBERSHIP_STATUSES`.
    """
    from academic.models.course import CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.teaching import TeachingAssignment

    ids = set(TeachingAssignment.objects.filter(user=user).values_list("offering_id", flat=True))
    ids.update(CourseOffering.objects.filter(instructor=user).values_list("id", flat=True))
    ids.update(
        Enrollment.objects.filter(
            student=user,
            status__in=MEMBERSHIP_STATUSES,
        ).values_list("course_offering_id", flat=True)
    )
    return sorted(i for i in ids if i is not None)


def offering_course_map(offering_ids: list | None) -> dict:
    """``{offering_id: course_code}`` for label decoration, one query."""
    if not offering_ids:
        return {}
    from academic.models.course import CourseOffering

    return dict(
        CourseOffering.objects.filter(id__in=offering_ids).values_list("id", "course__code")
    )


# ── Source: flights, simulator sessions, ground lessons ─────────────────────


@register("flight", "Flights, simulators & ground lessons", "#2563eb")
def collect_flights(*, user, window: Window, offering_ids, **_):
    from aviation.models import ResourceBooking

    qs = (
        ResourceBooking.objects.filter(Q(student=user) | Q(instructor=user))
        .filter(start_at__lt=window.end, end_at__gt=window.start)
        .select_related("aircraft_type")
    )

    labels = {
        "flight": ("flight", "Flight"),
        "simulator": ("simulator", "Simulator session"),
        "ground": ("ground", "Ground lesson"),
    }
    events = []
    for b in qs:
        kind, label = labels.get(b.booking_type, ("flight", "Flight"))
        what = b.aircraft_type.code if b.aircraft_type_id else "session"
        title = b.purpose or f"{label}: {what}"
        if b.tail_number:
            title = f"{title} ({b.tail_number})"
        events.append(
            UnifiedEvent(
                uid=f"flight:{b.pk}",
                source="flight",
                kind=kind,
                title=title,
                start=b.start_at,
                end=b.end_at,
                location=b.tail_number or what,
                description=b.notes or "",
                status=b.status,
                editable=True,
                meta={"booking_id": b.pk, "stage_id": b.stage_id},
            )
        )
    return events


# ── Source: classroom bookings ──────────────────────────────────────────────


@register("classroom", "Classroom sessions", "#0ea5e9")
def collect_classrooms(*, user, window: Window, offering_ids, course_codes=None, **_):
    from operations.models import ClassroomBooking

    if offering_ids is None:
        # Course-wide role: every booking, plus the caller's own ad-hoc room
        # bookings (a club, a tour) which have no course to be visible through.
        visible = Q(instructor=user) | Q(created_by=user)
    else:
        visible = Q(instructor=user) | Q(created_by=user)
        if offering_ids:
            visible |= Q(course_offering_id__in=offering_ids)

    qs = (
        ClassroomBooking.objects.filter(visible)
        .filter(start_at__lt=window.end, end_at__gt=window.start)
        .select_related("classroom", "course_offering__course")
    )

    codes = course_codes or {}
    events = []
    for b in qs:
        code = ""
        if b.course_offering_id:
            offering = b.course_offering
            code = offering.course.code if offering else codes.get(b.course_offering_id, "")
        events.append(
            UnifiedEvent(
                uid=f"classroom:{b.pk}",
                source="classroom",
                kind="class",
                title=b.title,
                start=b.start_at,
                end=b.end_at,
                location=b.classroom.name if b.classroom_id else "",
                description=b.notes or "",
                url=b.meeting_url or "",
                status=b.status,
                course_offering_id=b.course_offering_id,
                course_code=code,
                editable=True,
                meta={"booking_id": b.pk, "classroom_id": b.classroom_id},
            )
        )
    return events


# ── Source: live sessions ───────────────────────────────────────────────────


@register("live", "Live sessions", "#7c3aed")
def collect_live(*, user, window: Window, offering_ids, course_codes=None, **_):
    from lti.models_live import LiveSession

    if offering_ids is None:
        visible = Q()
    elif offering_ids:
        visible = Q(course_offering_id__in=offering_ids) | Q(created_by=user)
    else:
        visible = Q(created_by=user)

    qs = (
        LiveSession.objects.filter(visible)
        .filter(starts_at__lt=window.end)
        .filter(ends_at__gt=window.start)
        .select_related("course_offering__course", "provider")
    )

    codes = course_codes or {}
    events = []
    for s in qs:
        offering = s.course_offering
        code = offering.course.code if offering else codes.get(s.course_offering_id, "")
        events.append(
            UnifiedEvent(
                uid=f"live:{s.pk}",
                source="live",
                kind="live_session",
                title=s.title,
                start=s.starts_at,
                end=s.ends_at,
                location=s.provider.name if s.provider_id else "",
                description=s.agenda or "",
                url=s.join_url or "",
                status=s.status,
                course_offering_id=s.course_offering_id,
                course_code=code,
                meta={"session_id": s.pk, "provider": s.provider.key if s.provider_id else ""},
            )
        )
    return events


# ── Source: the published timetable ─────────────────────────────────────────

_WEEKDAY_TOKENS = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "wed": 2,
    "weds": 2,
    "wednesday": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}


#: Single-letter forms used by compact timetable codes (``"MWF"``, ``"TR"``).
#: ``t`` is Tuesday by convention: it only appears as "T" in a run where the
#: Thursday is written out (``"TTh"``), because a bare "T" cannot say which.
#: ``s`` and ``u`` are absent — Saturday and Sunday both start with S.
_COMPACT_CODES = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
    "mo": 0,
    "tu": 1,
    "we": 2,
    "th": 3,
    "fr": 4,
    "sa": 5,
    "su": 6,
    "m": 0,
    "t": 1,
    "w": 2,
    "r": 3,
    "f": 4,
}


def _parse_compact_days(token: str):
    """``"MWF"`` / ``"TTh"`` / ``"TR"`` → day numbers, or ``None``.

    Timetables are typed as codes as often as names — the seed data alone says
    ``"MWF"`` — and one unreadable token silently emptied a course's whole
    timetable. Greedy longest-match keeps ``"Th"`` from being read as Tuesday
    plus a stray letter, while still letting ``"TTh"`` be Tuesday and Thursday.
    """
    text = (token or "").strip().lower()
    if not text:
        return None
    days = set()
    index = 0
    while index < len(text):
        for size in (3, 2, 1):
            code = text[index : index + size]
            if len(code) == size and code in _COMPACT_CODES:
                days.add(_COMPACT_CODES[code])
                index += size
                break
        else:
            return None  # a character no day code covers
    return days


def parse_schedule_days(raw: str) -> set:
    """
    ``"Mon, Wed, Fri"`` / ``"MWF"`` / ``"TTh"`` → ``{0, 2, 4}``.

    Separators are commas, semicolons, slashes, ampersands and whitespace, so
    a list of names, a compact code and the same code split across words all
    read the same. Unparseable tokens are dropped rather than raising:
    ``schedule_days`` is free text an instructor typed, and one typo must not
    take the whole calendar down. The dropped tokens are logged.
    """
    days = set()
    for token in re.split(r"[,;/&|\s]+", raw or ""):
        key = token.strip().lower()
        if not key:
            continue
        value = _WEEKDAY_TOKENS.get(key)
        if value is None:
            # e.g. "Wednesday", or a truncated "Thurs".
            value = _WEEKDAY_TOKENS.get(key[:5])
        if value is not None:
            days.add(value)
            continue
        compact = _parse_compact_days(key)
        if compact is None:
            logger.warning("Unrecognised schedule day %r — ignored", token.strip())
        else:
            days |= compact
    return days


@register("schedule", "Published timetable", "#6366f1")
def collect_schedule(*, user, window: Window, offering_ids, course_codes=None, **_):
    """
    Weekly class meetings expanded from ``CourseOffering.schedule_days``.

    This is the *published* timetable — what the course catalogue promises —
    as opposed to :mod:`the classroom source <collaboration.calendar_sources>`,
    which is what actually got booked. The aggregate prefers bookings (see
    ``collaboration.calendar_aggregate``) so a room change shows up without
    the timetable and the booking fighting each other.
    """
    from academic.models.course import CourseOffering

    if offering_ids is None:
        qs = CourseOffering.objects.exclude(schedule_days="")
    elif offering_ids:
        qs = CourseOffering.objects.filter(id__in=offering_ids).exclude(schedule_days="")
    else:
        return []

    codes = course_codes or {}
    events = []
    for offering in qs.select_related("course", "term"):
        days = parse_schedule_days(offering.schedule_days)
        if not days or not offering.schedule_start_time or not offering.schedule_end_time:
            continue
        term = offering.term
        # The term bounds the expansion: a timetable has no meaning outside
        # the term it was published for.
        first = max(term.start_date, window.start.date())
        last = min(term.end_date, (window.end - timedelta(seconds=1)).date())
        if first > last:
            continue
        for day in _daterange(first, last):
            if day.weekday() not in days:
                continue
            start = datetime.combine(day, offering.schedule_start_time)
            end = datetime.combine(day, offering.schedule_end_time)
            if end <= start:
                end = datetime.combine(day, time(23, 59))
            from django.utils import timezone as dj_tz

            # Timetable times are wall clock *on the campus*: ``make_aware``
            # reads them in ``settings.TIME_ZONE`` — the zone the course
            # calendar reports as ``timezone`` and every surface renders in.
            # Resolving them against any other zone is what showed a 10:00
            # class at 11:00 in a browser that sat somewhere else.
            start = dj_tz.make_aware(start)
            end = dj_tz.make_aware(end)
            if not window.overlaps(start, end):
                continue
            code = offering.course.code if offering.course_id else codes.get(offering.id, "")
            events.append(
                UnifiedEvent(
                    uid=f"schedule:{offering.id}:{day.isoformat()}",
                    source="schedule",
                    kind="class",
                    title=f"{offering.course.title} ({offering.section})"
                    if offering.course_id
                    else f"Section {offering.section}",
                    start=start,
                    end=end,
                    location=offering.location or "",
                    status=offering.status,
                    course_offering_id=offering.id,
                    course_code=code,
                    meta={"offering_id": offering.id, "synthetic": True},
                )
            )
    return events


def _daterange(first: date, last: date):
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


# ── Source: deadlines ───────────────────────────────────────────────────────


@register("deadline", "Deadlines", "#dc2626")
def collect_deadlines(*, user, window: Window, offering_ids, **_):
    """
    Term add/drop/grade-submission deadlines for the caller's terms.

    All-day events, one per deadline. A deadline *inside* the window is
    included even when the window opens later in the day, so "today" still
    shows the add deadline that closes tonight.
    """
    from academic.models.course import CourseOffering
    from academic.models.institution import Term

    if offering_ids is None:
        term_ids = set(Term.objects.values_list("id", flat=True))
    elif offering_ids:
        term_ids = set(
            CourseOffering.objects.filter(id__in=offering_ids).values_list("term_id", flat=True)
        )
    else:
        term_ids = set()

    window_first = window.start.date()
    window_last = (window.end - timedelta(seconds=1)).date()

    spec = [
        ("add_deadline", "Add deadline"),
        ("drop_deadline", "Drop deadline"),
        ("grade_submission_deadline", "Grade submission deadline"),
        ("registration_close", "Registration closes"),
    ]
    events = []
    for term in Term.objects.filter(id__in=term_ids):
        for field_name, label in spec:
            day = getattr(term, field_name, None)
            if not day or day < window_first or day > window_last:
                continue
            events.append(
                _all_day(
                    day,
                    f"{label} — {term.name}",
                    f"deadline:{term.pk}:{field_name}",
                    "deadline",
                    field_name,
                    description=f"{term.name} ({term.code})",
                    meta={"term_id": term.pk, "field": field_name},
                )
            )
    return events


def _all_day(day: date, title: str, uid: str, source: str, kind: str, **kw) -> UnifiedEvent:
    return UnifiedEvent(
        uid=uid,
        source=source,
        kind=kind,
        title=title,
        start=_utc(day),
        end=_day_end(day),
        all_day=True,
        status="confirmed",
        color="#dc2626",
        **kw,
    )


# ── Source: manually authored calendar events ───────────────────────────────


@register("manual", "Calendar events", "#0d9488")
def collect_manual(*, user, window: Window, offering_ids, **_):
    """
    ``academic.CalendarEvent`` rows — holidays, exam weeks, registration
    windows, ad-hoc events — including recurrence expansion.
    """
    from academic.models.calendar import CalendarEvent

    qs = CalendarEvent.objects.filter(
        start_datetime__lt=window.end,
        end_datetime__gt=window.start,
    )
    events = []
    for ev in qs:
        if not _manual_visible(ev, user, offering_ids):
            continue
        for occ in expand_recurrence(ev, window):
            events.append(
                UnifiedEvent(
                    uid=occ.uid,
                    source="manual",
                    kind=ev.event_type,
                    title=ev.title,
                    start=occ.start,
                    end=occ.end,
                    all_day=ev.all_day,
                    location=ev.description if ev.event_type == "class_session" else "",
                    description=ev.description,
                    color=ev.color,
                    status="confirmed",
                    course_offering_id=ev.course_offering_id,
                    meta={"calendar_event_id": ev.pk, "recurring": bool(ev.is_recurring)},
                    editable=True,
                )
            )
    return events


def _manual_visible(ev, user, offering_ids) -> bool:
    """
    Tenant-wide, course-scoped, or role-targeted — the three scopes
    ``CalendarEvent`` documents. A role-targeted event for a role the caller
    does not hold is invisible; so is a course event for a course they are
    not in.
    """
    if ev.target_role and ev.target_role != getattr(user, "role", ""):
        return False
    if ev.course_offering_id:
        return offering_ids is None or ev.course_offering_id in offering_ids
    return True


@dataclass(frozen=True)
class Occurrence:
    uid: str
    start: datetime
    end: datetime


def expand_recurrence(ev, window: Window, max_occurrences: int = 200) -> list:
    """
    Expand a ``CalendarEvent``'s ``recurrence_rule`` into occurrences in the
    window.

    Uses ``dateutil.rrule`` (a Django dependency) so the RRULE grammar is not
    reimplemented here — a hand-rolled weekly expander is how UNTIL and BYDAY
    silently disagree with the client's calendar. Occurrences are capped
    because an open-ended daily rule over a wide window is a request, not a
    bug, and returning ten thousand rows would be the worse answer.
    """
    if not ev.is_recurring or not ev.recurrence_rule:
        return [Occurrence(f"manual:{ev.pk}", ev.start_datetime, ev.end_datetime)]

    try:
        from dateutil.rrule import rrulestr
    except ImportError:  # pragma: no cover - dateutil ships with Django
        logger.warning("dateutil unavailable — recurring event %s shown once", ev.pk)
        return [Occurrence(f"manual:{ev.pk}", ev.start_datetime, ev.end_datetime)]

    duration = ev.end_datetime - ev.start_datetime
    try:
        rule = rrulestr(ev.recurrence_rule, dtstart=ev.start_datetime)
    except (ValueError, TypeError) as exc:
        logger.warning("Unparseable RRULE %r on event %s: %s", ev.recurrence_rule, ev.pk, exc)
        return [Occurrence(f"manual:{ev.pk}", ev.start_datetime, ev.end_datetime)]

    out = []
    # Widen the query by one duration so an occurrence starting before the
    # window but running into it is not dropped.
    for start in rule.between(window.start - duration, window.end, inc=True):
        if len(out) >= max_occurrences:
            logger.warning(
                "Recurring event %s hit the %d-occurrence cap",
                ev.pk,
                max_occurrences,
            )
            break
        out.append(
            Occurrence(
                f"manual:{ev.pk}:{start.isoformat()}",
                start,
                start + duration,
            )
        )
    return out
