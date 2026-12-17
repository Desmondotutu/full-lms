"""
DRF ViewSet for Calendar events (TG-2.5.3).

Supports list (filterable by date range, scope, role), CRUD for admins,
and iCal export for individual events and full calendar feeds.

It also hosts the *course's* calendar (``OfferingCalendarView``), which is a
narrower question asked of the same engine: one course's timetable, sessions,
live sessions, deadlines and authored events, rather than the caller's own
day across every course they belong to.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta

from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views import View
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import AttendanceMeeting, CalendarEvent
from academic.models.course import CourseOffering
from academic.services.course_access import (
    accessible_course_ids,
    course_access,
    course_id_for_offering,
)
from collaboration.calendar_aggregate import assemble_events
from collaboration.calendar_feed import ICS_CONTENT_TYPE, build_unified_ics, etag_for
from collaboration.calendar_sources import REGISTRY, UnifiedEvent, Window

# `_resolve_calendar_user` is imported rather than copied on purpose: the feed
# endpoints share one credential check (session → ?token= → Basic), and a
# second copy is how a token ends up unvalidated in one of them.
from collaboration.calendar_views import (
    BadWindow,
    _resolve_calendar_user,
    window_from_request,
)
from core_platform.rbac import Permission, has_permission, require_perm

# Rooms, instructor slots and the course calendar all mean the same thing by
# "10:00": the campus wall clock (`settings.TIME_ZONE`), reported to the client
# so it renders there rather than on the reader's laptop. One helper, so the
# three surfaces cannot drift apart by an offset.
from operations.services.classrooms import campus_timezone

from .calendar_serializers import CalendarEventListSerializer, CalendarEventSerializer

logger = logging.getLogger(__name__)


class CalendarEventViewSet(viewsets.ModelViewSet):
    """CRUD for calendar events, scoped to tenant."""

    queryset = CalendarEvent.objects.select_related(
        "course_offering__course",
        "created_by",
    ).all()
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["start_datetime", "title", "created_at"]
    ordering = ["start_datetime"]

    def get_serializer_class(self):
        if self.action == "list":
            return CalendarEventListSerializer
        return CalendarEventSerializer

    def get_queryset(self):
        qs = super().get_queryset()

        # Date-range filters
        start = self.request.query_params.get("start")
        end = self.request.query_params.get("end")
        if start:
            qs = qs.filter(start_datetime__gte=start)
        if end:
            qs = qs.filter(end_datetime__lte=end)

        # Scope filters — browsing applies to the list only. A detail route
        # addresses one event by id, and the list's default "tenant" scope
        # (tenant_wide only) made every course-scoped event a 404 on
        # PATCH/DELETE: a course calendar could author an event but never
        # correct its date. Visibility for a single event is "institution-
        # wide, or in a course the caller belongs to".
        if self.action == "list":
            offering_id = self.request.query_params.get("offering_id")
            if offering_id:
                qs = qs.filter(
                    Q(tenant_wide=True) | Q(course_offering_id=offering_id),
                )
            else:
                scope = self.request.query_params.get("scope", "tenant")
                if scope == "tenant":
                    qs = qs.filter(tenant_wide=True)
                elif scope == "all":
                    pass  # no filter — all events the user can see
        else:
            course_ids = accessible_course_ids(self.request.user)
            if course_ids is None:
                qs = qs.filter(Q(tenant_wide=True) | Q(course_offering__isnull=False))
            else:
                qs = qs.filter(Q(tenant_wide=True) | Q(course_offering__course_id__in=course_ids))

        # Role-targeted events
        if not self.request.query_params.get("all_roles"):
            user_role = self.request.user.role if hasattr(self.request.user, "role") else ""
            qs = qs.filter(
                Q(target_role="") | Q(target_role=user_role),
            )

        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    def _assert_may_change(self, event) -> None:
        """A section's event belongs to that section's staff.

        ``COURSE_EDIT`` is institution-wide, so on its own it lets any
        instructor in the tenant rewrite another course's exam date by id.
        Staff-ness is checked per *offering*, the same question the course
        calendar's ``editable`` flag answers: teaching section A does not make
        someone staff of section B, and the write side must agree with what
        the UI offers.
        """
        if event.course_offering_id is None:
            return
        if _may_edit_offering(self.request.user, event.course_offering):
            return
        raise PermissionDenied("Only this section's staff can change its calendar events.")

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        self._assert_may_change(self.get_object())
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        self._assert_may_change(self.get_object())
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        self._assert_may_change(self.get_object())
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=["get"])
    @require_perm(Permission.COURSE_VIEW)
    def ical_feed(self, request):
        """GET /calendar-events/ical_feed/ — export all visible events as iCal."""
        events = self.get_queryset()
        ical_data = _generate_ical(events)
        response = HttpResponse(ical_data, content_type="text/calendar")
        response["Content-Disposition"] = 'attachment; filename="calendar.ics"'
        return response

    @action(detail=True, methods=["get"])
    @require_perm(Permission.COURSE_VIEW)
    def ical(self, request, pk=None):
        """GET /calendar-events/{id}/ical/ — export a single event as iCal."""
        event = self.get_object()
        ical_data = _generate_ical([event])
        response = HttpResponse(ical_data, content_type="text/calendar")
        response["Content-Disposition"] = f'attachment; filename="event-{event.id}.ics"'
        return response


def _ics_utc(value: datetime) -> str:
    """An instant as RFC 5545 UTC (``20260115T100000Z``).

    The conversion is explicit rather than a ``strftime`` plus a literal ``Z``:
    that only reads as UTC while the value happens to be UTC already, and a
    manual event exported an hour off is the same defect as displaying it an
    hour off.
    """
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return timezone.localtime(value, UTC).strftime("%Y%m%dT%H%M%SZ")


def _generate_ical(events) -> str:
    """Generate an iCalendar (RFC 5545) string from a list of CalendarEvents."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AviatoLMS//Academic Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    for event in events:
        start_str = _ics_utc(event.start_datetime)
        end_str = _ics_utc(event.end_datetime)

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:event-{event.id}@aviatolms",
                f"DTSTART:{start_str}",
                f"DTEND:{end_str}",
                f"SUMMARY:{event.title}",
            ]
        )
        if event.description:
            # Fold long lines per RFC 5545
            desc = event.description.replace("\n", "\\n").replace(",", "\\,")
            lines.append(f"DESCRIPTION:{desc}")
        if event.recurrence_rule:
            lines.append(f"RRULE:{event.recurrence_rule}")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ── The course's own calendar ───────────────────────────────────────────────

#: Sources a *course* calendar reads, in display order.
#:
#: ``flight`` is deliberately absent: those are the caller's own bookings
#: (``ResourceBooking`` keyed to a student or an instructor), so a course
#: calendar that listed them would be showing one member's private schedule
#: to every other member, and a flight lesson is not a property of a course.
#: ``classroom`` and ``live`` are kept but narrowed to this offering below —
#: their adapters widen to the caller's own bookings because the *personal*
#: calendar wants them, and a room booked for this course is genuinely this
#: course's class.
COURSE_SOURCES = ("schedule", "classroom", "live", "deadline", "manual")

#: Attendance meetings are not a registry source: the registry is keyed by
#: subsystem and read by the personal calendar, which has no use for a
#: roster-shaped row. The course calendar does — these are the sessions the
#: course actually ran, as opposed to the timetable it published.
SESSION_SOURCE = "attendance"

SESSION_LABELS = dict(AttendanceMeeting.SESSION_TYPE_CHOICES)


def _sessions_for(offering, window: Window) -> list:
    """
    The offering's attendance meetings inside the window, as all-day rows.

    All-day because ``AttendanceMeeting`` records a *date*, not a start time
    — inventing 09:00 would put a session at a time the course never agreed
    to. Duration and lock state ride along in ``meta`` so the UI can say
    "2 h" and "locked" without a second request.
    """
    meetings = AttendanceMeeting.objects.filter(
        offering=offering,
        meeting_date__gte=window.start.date(),
        meeting_date__lt=(window.end + timedelta(days=1)).date(),
    ).select_related("aircraft_type", "instructor")

    events = []
    for meeting in meetings:
        start = datetime.combine(meeting.meeting_date, time(0, 0))
        start = timezone.make_aware(start)
        end = start + timedelta(days=1)
        if not window.overlaps(start, end):
            continue
        label = SESSION_LABELS.get(meeting.session_type, "Session")
        events.append(
            UnifiedEvent(
                uid=f"session:{meeting.pk}",
                source=SESSION_SOURCE,
                kind="class_session",
                title=meeting.topic or label,
                start=start,
                end=end,
                all_day=True,
                location=(meeting.aircraft_type.code if meeting.aircraft_type_id else ""),
                description=meeting.notes or "",
                status="locked" if meeting.records_locked else "confirmed",
                course_offering_id=offering.id,
                course_code=offering.course.code if offering.course_id else "",
                meta={
                    "meeting_id": meeting.pk,
                    "session_type": meeting.session_type,
                    "session_label": label,
                    "duration_minutes": meeting.duration_minutes,
                    "records_locked": meeting.records_locked,
                },
            )
        )
    return events


def _collect_course_source(key, *, user, window: Window, offering) -> list:
    """One source's rows for one offering — the adapter's own scope, narrowed."""
    if key == SESSION_SOURCE:
        return _sessions_for(offering, window)
    spec = REGISTRY.get(key)
    if spec is None:  # pragma: no cover - supported keys are fixed
        return []
    collected = spec.collect(
        user=user,
        window=window,
        offering_ids=[offering.id],
        course_codes={offering.id: offering.course.code} if offering.course_id else {},
    )
    if key in ("classroom", "live"):
        collected = [e for e in collected if e.course_offering_id == offering.id]
    return collected


def collect_offering_events(user, offering, window: Window, requested: list):
    """The offering's calendar rows, one source at a time.

    Returns ``(events, degraded, queried)`` and is shared by the JSON view and
    the ICS feed, so a subscriber and the screen cannot disagree about what a
    course has scheduled — the two used to be two copies of the same loop, and
    a fix to one (the ``sources`` filter, say) could silently miss the other.

    A failing adapter degrades that source instead of the request: a broken
    deadline query must not leave a student with no timetable at all.
    """
    events, degraded, queried = [], {}, []
    for key in requested:
        try:
            collected = _collect_course_source(
                key,
                user=user,
                window=window,
                offering=offering,
            )
        except Exception as exc:  # noqa: BLE001 - one adapter must not 500
            logger.exception("Course calendar source %r failed", key)
            degraded[key] = f"{type(exc).__name__}: {exc}"
            continue
        queried.append(key)
        events.extend(_with_course_colour(collected, key))

    events = assemble_events(events)
    events.sort(key=lambda e: (e.start, e.source, e.uid))
    return events, degraded, queried


def _requested_sources(request, supported) -> list:
    """
    ``?sources=a,b`` intersected with what a course calendar supports.

    An unknown key is ignored rather than rejected: the same parameter drives
    the personal calendar, whose source set is larger, and a client asking for
    ``flight`` here is asking for something this view deliberately does not
    show.

    Reads ``request.GET`` too, because the ICS feed is a plain Django view
    with no ``query_params`` — exactly the split that made the personal feed
    500 on every subscription request once.
    """
    params = getattr(request, "query_params", None) or request.GET
    raw = params.get("sources")
    if not raw:
        return list(supported)
    wanted = [s.strip() for s in raw.split(",") if s.strip()]
    return [s for s in supported if s in wanted]


def _feed_window(offering) -> Window:
    """
    The window a subscriber gets when it passes no ``?from=&to=``.

    A calendar client polls on its own schedule and has no notion of the range
    the tab happens to be showing, so the default is the *term*: that is the
    span over which a published timetable has meaning. Without a term it
    falls back to the wide month-back/year-forward window the CalDAV
    collection uses.
    """
    now = timezone.now()
    term = offering.term
    if term is not None and term.start_date and term.end_date:
        start = timezone.make_aware(datetime.combine(term.start_date, time(0, 0)))
        end = timezone.make_aware(datetime.combine(term.end_date + timedelta(days=1), time(0, 0)))
        if end > start:
            return Window(start=start, end=end)
    return Window(start=now - timedelta(days=30), end=now + timedelta(days=335))


def _feed_calendar_name(offering) -> str:
    """What a subscribed calendar shows as its own title."""
    code = offering.course.code if offering.course_id else "Course"
    section = f" {offering.section}" if offering.section else ""
    return f"AviatoLMS — {code}{section}"


def _feed_url(request, offering) -> str:
    """
    Absolute, token-carrying subscription URL for this section.

    The token is the caller's existing calendar feed token, which buys three
    things at once: no session is needed by an external client, rotating it
    from the profile page revokes this URL along with the personal one, and
    the feed re-checks membership on every fetch — so leaving the course stops
    the feed without anyone having to remember the URL.
    """
    from academic.models.integrations import CalendarFeedToken

    token_obj, _ = CalendarFeedToken.objects.get_or_create(user=request.user)
    path = reverse("offering-calendar-feed", kwargs={"offering_id": offering.id})
    # `generate_token` is `token_urlsafe`, so the token needs no escaping.
    return request.build_absolute_uri(f"{path}?token={token_obj.token}")


def _may_view_offering(user, offering) -> bool:
    """Is this user a member of the course *this* section belongs to?

    The tab and the feed ask exactly this. It is a helper rather than two
    copies because a membership check duplicated is how one surface ends up
    answering "yes" after the other is fixed.
    """
    course_id = course_id_for_offering(offering.id)
    access = course_access(user, course_id) if course_id else None
    return bool(access and access.is_member)


def _may_edit_offering(user, offering) -> bool:
    """Is this user staff of *this section*, not merely of its course?

    A course's sections can have different teaching staff, and the calendar is
    per section: an instructor who teaches section A must not be offered an
    "Add event" button on section B's timetable, and the write guard has to
    answer the same way. Institution admins keep the tenant-wide override
    every other offering-staff helper in the platform applies.
    """
    from academic.services.chat_service import is_offering_staff

    return bool(
        getattr(user, "role", "") == "institution_admin" or is_offering_staff(user, offering)
    )


class OfferingCalendarView(APIView):
    """
    ``GET /api/offerings/<offering_id>/calendar/?from=&to=&sources=``

    The Calendar tab (INSTRUCTOR-COURSE-VIEW-SPEC §1.3) — one course's
    calendar, the same one for every member of it.

    Distinct from ``/api/collaboration/calendar/unified/``, which answers
    "what is on *my* day" by merging five subsystems across every course the
    caller belongs to. This answers "what is on *this course's* calendar":
    its published timetable, the sessions it actually ran, its live sessions
    and room bookings, its term deadlines, and the events authored against
    it — plus the tenant-wide events (holidays, exam weeks) that apply to
    every course. Open to any member; the ``can_edit`` flag tells staff
    whether to offer the authoring controls.

    A source that fails degrades the response (``sources_degraded``) rather
    than failing the request, exactly as the unified calendar does: one
    broken adapter must not leave a course with no calendar at all.
    """

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, offering_id, *args, **kwargs):
        offering = get_object_or_404(
            CourseOffering.objects.select_related("course", "term"),
            pk=offering_id,
        )

        if not _may_view_offering(request.user, offering):
            # Deny, not "empty": an empty calendar would tell the caller the
            # course has nothing scheduled, which is a different answer.
            return Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            window = window_from_request(request.query_params)
        except BadWindow as exc:
            return Response(
                {"detail": exc.detail, "field": exc.field, "value": exc.value},
                status=status.HTTP_400_BAD_REQUEST,
            )

        requested = _requested_sources(request, [SESSION_SOURCE, *COURSE_SOURCES])
        events, degraded, queried = collect_offering_events(
            request.user,
            offering,
            window,
            requested,
        )

        staff = _may_edit_offering(request.user, offering)

        def payload(event) -> dict:
            """One event, plus what the tab needs to offer authoring.

            ``id`` is the ``CalendarEvent`` row behind an authored event and
            ``None`` for every derived source (a deadline has no calendar row
            to edit), and ``editable`` is narrowed here rather than taken from
            the adapter: the ``manual`` adapter sets it for every row it
            collects, including institution-wide ones and courses the caller
            is only a member of, while this grid may only offer an edit on an
            event belonging to *this* section, to staff.
            """
            row = event.as_dict()
            event_id = event.meta.get("calendar_event_id")
            row["id"] = event_id
            row["editable"] = bool(staff and event_id and event.course_offering_id == offering.id)
            return row

        by_day = {}
        for event in events:
            by_day.setdefault(event.start.date().isoformat(), []).append(event)

        return Response(
            {
                "offering": {
                    "id": offering.id,
                    "course_id": offering.course_id,
                    "code": offering.course.code if offering.course_id else "",
                    "title": offering.course.title if offering.course_id else "",
                    "section": offering.section,
                    "term_name": offering.term.name if offering.term_id else "",
                },
                "window": {"start": window.start, "end": window.end},
                # The zone every ``start``/``end`` is read in: the timetable's wall
                # clock. A client that formats instants in *its own* zone shows a
                # 10:00 class at 11:00 the moment the two disagree.
                "timezone": campus_timezone(),
                "events": [payload(e) for e in events],
                "by_day": [
                    {"date": day, "events": [payload(e) for e in by_day[day]]}
                    for day in sorted(by_day)
                ],
                "sources_queried": queried,
                "sources_degraded": degraded,
                "complete": not degraded,
                "can_edit": staff,
                # The same rows as ``events``, as a feed an external calendar can
                # subscribe to. A calendar app has no session cookie, so the URL
                # carries the caller's existing feed token.
                "feed_url": _feed_url(request, offering),
            }
        )


class OfferingCalendarFeedView(View):
    """
    ``GET /api/offerings/<offering_id>/calendar.ics``

    The Course Calendar tab's rows as iCalendar, for Apple/Outlook/Google.
    Token-, Basic- or session-authenticated because no calendar client has a
    session cookie, and membership is re-checked on every fetch: a URL that
    keeps working after someone leaves the course would be a feed of a course
    they no longer belong to.

    The window defaults to the *term* rather than the tab's six weeks — a
    subscriber polls on its own schedule and has no notion of the month the
    tab happens to be showing. An explicit ``?from=&to=`` still narrows it,
    with the same bounds and the same 400 the JSON endpoint answers.
    """

    def get(self, request, offering_id):
        user = _resolve_calendar_user(request)
        if user is None:
            return HttpResponse(
                "Provide ?token=… or HTTP Basic credentials.",
                status=401,
                content_type="text/plain",
                headers={"WWW-Authenticate": 'Basic realm="AviatoLMS calendar"'},
            )

        offering = get_object_or_404(
            CourseOffering.objects.select_related("course", "term"),
            pk=offering_id,
        )

        # The same two gates the JSON view applies, in the same order: the
        # role permission (which a token does not renew) and then membership.
        # A token outlives a change of role, so the feed must not be the one
        # surface that keeps answering after the app has stopped.
        if not has_permission(user, Permission.COURSE_VIEW):
            return HttpResponse(
                "You do not have permission to view courses.",
                status=403,
                content_type="text/plain",
            )
        if not _may_view_offering(user, offering):
            return HttpResponse(
                "You do not have access to this course.",
                status=403,
                content_type="text/plain",
            )

        params = request.GET
        if any(params.get(key) for key in ("from", "start", "to", "end")):
            try:
                window = window_from_request(params)
            except BadWindow as exc:
                return HttpResponse(exc.detail, status=400, content_type="text/plain")
        else:
            window = _feed_window(offering)

        events, degraded, _queried = collect_offering_events(
            user,
            offering,
            window,
            _requested_sources(request, [SESSION_SOURCE, *COURSE_SOURCES]),
        )
        body = build_unified_ics(events, calendar_name=_feed_calendar_name(offering))
        etag = etag_for(body)
        # A subscriber re-fetches on a timer; an unchanged calendar must cost a
        # 304, not the whole document.
        if request.META.get("HTTP_IF_NONE_MATCH") == etag:
            return HttpResponse(status=304, headers={"ETag": etag})

        response = HttpResponse(body, content_type=ICS_CONTENT_TYPE)
        response["ETag"] = etag
        # An iCalendar body has nowhere to say "this source is missing", and a
        # silent gap reads as "nothing scheduled" — the one thing the JSON
        # view's `sources_degraded` exists to prevent. The header is the only
        # channel a feed has for it.
        if degraded:
            response["X-AVIATO-DEGRADED"] = ", ".join(sorted(degraded))
        response["Content-Disposition"] = f'attachment; filename="course-{offering.id}.ics"'
        return response


def _with_course_colour(events: list, key: str) -> list:
    """Registry colour, so the course calendar and the day view agree."""
    color = "#0d9488"
    if key == SESSION_SOURCE:
        color = "#f59e0b"
    else:
        spec = REGISTRY.get(key)
        if spec is not None:
            color = spec.default_color
    return [e if e.color else replace(e, color=color) for e in events]
