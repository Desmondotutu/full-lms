"""
Unified calendar API, ICS feed and CalDAV endpoint (Phase 4 Sprint 19, task 1).

Three ways in, one engine:

``GET /api/collaboration/calendar/unified/``
    The JSON the SPA renders. Session-authenticated, scoped to the caller.
``GET /api/collaboration/calendar/unified.ics``
    iCalendar for subscription from an external client. Token- or
    Basic-authenticated, because no calendar client has a session cookie.
``/api/collaboration/caldav/``
    The CalDAV collection, for clients that sync rather than snapshot.

The last two are plain Django views rather than DRF: an ICS body is not JSON
and a CalDAV PROPFIND is a 207 multistatus, neither of which DRF's renderer
negotiates. They share :func:`_resolve_calendar_user`, which is the only
place feed authentication is decided — three copies of "who is this token"
is how a credential check ends up skipped in one of them.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.http import HttpResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from collaboration import caldav
from collaboration.calendar_aggregate import build_calendar, default_window
from collaboration.calendar_feed import (
    ICS_CONTENT_TYPE,
    build_single_event_ics,
    build_unified_ics,
    etag_for,
)
from collaboration.calendar_sources import REGISTRY, Window, source_keys
from collaboration.models import CalendarSubscription
from collaboration.permissions import FLAG_CALENDAR, FlagEnabled
from collaboration.serializers import CalendarSubscriptionSerializer
from core_platform.queryparams import parse_iso_instant

logger = logging.getLogger(__name__)

MAX_WINDOW_DAYS = 62
DEFAULT_WINDOW_DAYS = 7


# ── Shared helpers ──────────────────────────────────────────────────────────


def _params(request) -> dict:
    """
    A query mapping from either request flavour.

    ``request.query_params`` exists only on a DRF ``Request``; the ICS feed and
    the CalDAV endpoints are plain Django views and have ``request.GET``, so
    reading ``query_params`` there is a 500 on every subscription request.
    """
    return getattr(request, "query_params", None) or request.GET


def _window_from_request(params, *, now=None):
    """
    Build the window from ``?from=&to=``, or the default week.

    Both parse failures are 400s. The alternative — falling back to a default
    when a bound is unreadable — is the defect Sprint 18 found twice: the
    caller asked for a moment and silently received a different one
    (TEST_FINDINGS.md §6w).
    """
    now = now or timezone.now()
    raw_from = params.get("from") or params.get("start")
    raw_to = params.get("to") or params.get("end")

    start = parse_iso_instant(raw_from) if raw_from else now
    end = parse_iso_instant(raw_to) if raw_to else None

    if raw_from and start is None:
        raise _BadWindow("from", raw_from)
    if raw_to and end is None:
        raise _BadWindow("to", raw_to)
    if end is None:
        end = start + timedelta(days=DEFAULT_WINDOW_DAYS)
    if end <= start:
        raise _BadWindow("to", raw_to or "", detail="'to' must be after 'from'.")
    if end - start > timedelta(days=MAX_WINDOW_DAYS):
        raise _BadWindow(
            "to",
            raw_to or "",
            detail=f"Window may not exceed {MAX_WINDOW_DAYS} days.",
        )
    return Window(start=start, end=end)


class _BadWindow(Exception):
    def __init__(self, field, value, detail=None):
        self.field = field
        self.value = value
        self.detail = detail or f"Could not read {field}={value!r} as an ISO-8601 instant."
        super().__init__(self.detail)


# Public aliases. The course-scoped calendar
# (``academic.api.calendar_views.OfferingCalendarView``) reads the same
# ``?from=&to=`` pair, and both calendars must agree on what a bad bound is
# (a 400, never a silently different window) and on the default week.
BadWindow = _BadWindow
window_from_request = _window_from_request


def _requested_sources(params):
    raw = params.get("sources")
    if not raw:
        return None
    return [s.strip() for s in raw.split(",") if s.strip()]


def _resolve_calendar_user(request):
    """
    Identify the calendar owner for a token/Basic-authenticated request.

    Order: session, then ``?token=``, then HTTP Basic. Returns ``None`` when
    nothing identifies a user.
    """
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return user

    token = request.GET.get("token")
    if token:
        from academic.models.integrations import CalendarFeedToken

        row = CalendarFeedToken.objects.filter(token=token).select_related("user").first()
        if row is None:
            return None
        if not row.user.is_active:
            return None
        return row.user

    header = request.META.get("HTTP_AUTHORIZATION", "")
    if header.lower().startswith("basic "):
        import base64

        from django.contrib.auth import authenticate

        try:
            decoded = base64.b64decode(header.split(" ", 1)[1]).decode("utf-8")
            username, password = decoded.split(":", 1)
        except Exception:  # noqa: BLE001 - malformed header is just "no user"
            return None
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_active:
            return user
    return None


def _feed_calendar_name(user) -> str:
    name = (user.get_full_name() or "").strip()
    return f"AviatoLMS — {name}" if name else "AviatoLMS schedule"


# ── JSON API ────────────────────────────────────────────────────────────────


class UnifiedCalendarView(APIView):
    """
    ``GET /api/collaboration/calendar/unified/``

    Query: ``from``, ``to`` (ISO-8601, offset tolerated), ``sources``
    (comma-separated registry keys), ``include_cancelled`` (default true).
    """

    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_CALENDAR

    def get(self, request):
        try:
            window = _window_from_request(_params(request))
        except _BadWindow as exc:
            return Response(
                {"detail": exc.detail, "field": exc.field, "value": exc.value},
                status=status.HTTP_400_BAD_REQUEST,
            )

        sources = _requested_sources(request.query_params)
        include_cancelled = request.query_params.get("include_cancelled", "true").lower() not in (
            "0",
            "false",
            "no",
        )

        result = build_calendar(
            user=request.user,
            window=window,
            sources=sources,
            include_cancelled=include_cancelled,
        )
        payload = result.as_dict()
        # The zone every ``start``/``end`` is to be read in. A client that
        # formats these instants in its own zone shows a 10:00 class at 11:00
        # the moment the two disagree; the course calendar reports the same
        # answer, from the same helper.
        from operations.services.classrooms import campus_timezone

        payload["timezone"] = campus_timezone()
        payload["by_day"] = [
            {"date": day, "events": [e.as_dict() for e in events]}
            for day, events in result.by_day()
        ]
        return Response(payload)


class CalendarSourceListView(APIView):
    """``GET /api/collaboration/calendar/sources/`` — the registry, for UI."""

    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_CALENDAR

    def get(self, request):
        from collaboration.calendar_aggregate import active_sources

        enabled = active_sources(request.user)
        return Response(
            {
                "sources": [
                    {
                        "key": key,
                        "label": REGISTRY[key].label,
                        "default_color": REGISTRY[key].default_color,
                        "enabled": key in enabled,
                        "color": enabled.get(key, REGISTRY[key].default_color),
                    }
                    for key in source_keys()
                ],
            }
        )


class CalendarSubscriptionViewSet(viewsets.ModelViewSet):
    """
    ``/api/collaboration/calendar/subscriptions/`` — opt out of a source.

    A row is created only to change a default; deleting it restores the
    default, which is why ``DELETE`` is meaningful rather than a deletion.
    """

    serializer_class = CalendarSubscriptionSerializer
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_CALENDAR
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return CalendarSubscription.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


# ── iCalendar feed ──────────────────────────────────────────────────────────


class UnifiedICSFeedView(View):
    """
    ``GET /api/collaboration/calendar/unified.ics``

    Token-, Basic- or session-authenticated. ``If-None-Match`` is honoured so
    a polling client gets a 304 rather than a full calendar every hour.
    """

    def get(self, request):
        from collaboration.permissions import flag_enabled

        if not flag_enabled(FLAG_CALENDAR):
            return HttpResponse(
                "Feature not enabled.",
                status=403,
                content_type="text/plain",
            )

        user = _resolve_calendar_user(request)
        if user is None:
            return HttpResponse(
                "Provide ?token=… or HTTP Basic credentials.",
                status=401,
                content_type="text/plain",
                headers={"WWW-Authenticate": 'Basic realm="AviatoLMS calendar"'},
            )

        try:
            window = _window_from_request(_params(request))
        except _BadWindow:
            window = default_window(days_back=7, days_forward=45)

        result = build_calendar(user=user, window=window, max_events=1000)
        body = build_unified_ics(
            result.events,
            calendar_name=_feed_calendar_name(user),
        )
        etag = etag_for(body)
        if request.META.get("HTTP_IF_NONE_MATCH") == etag:
            return HttpResponse(status=304, headers={"ETag": etag})

        response = HttpResponse(body, content_type=ICS_CONTENT_TYPE)
        response["ETag"] = etag
        response["Content-Disposition"] = 'attachment; filename="aviatolms-schedule.ics"'
        return response


# ── CalDAV ──────────────────────────────────────────────────────────────────


@method_decorator(csrf_exempt, name="dispatch")
class CalDAVCollectionView(View):
    """
    ``/api/collaboration/caldav/`` — the collection.

    ``OPTIONS`` advertises ``calendar-access``; ``PROPFIND`` (Depth 0/1) and
    ``REPORT`` (calendar-query) return a 207 multistatus; ``GET`` returns the
    whole collection as one VCALENDAR.

    **CSRF-exempt, deliberately.** PROPFIND and REPORT are unsafe methods to
    Django, so ``CsrfViewMiddleware`` rejected them with a 403 and an HTML
    error page — which meant *every real CalDAV client failed*: Apple Calendar,
    Thunderbird and Outlook authenticate with HTTP Basic and have no concept of
    a CSRF cookie, so the collection answered ``GET`` and refused everything
    that actually synchronises. Exempting is safe here because the view is
    strictly read-only (``http_method_names`` below, and no scheduling verbs
    are implemented or advertised) and the callers present explicit credentials
    rather than ambient cookies — which is the situation CSRF exists to stop.

    ``http_method_names`` is spelled Django's way on purpose. It was first
    written ``http_methods_names``, and Django's ``dispatch`` reads
    ``http_method_names`` — so the typo was silently ignored, the view fell
    back to the default verb list, and PROPFIND/REPORT answered **405**. Only
    OPTIONS and GET ever worked; the CalDAV surface was dead to every real
    client and the unit tests could not see it because ``Client.generic()``
    does not reach these views at all.
    """

    http_method_names = ["options", "get", "propfind", "report", "head"]

    def dispatch(self, request, *args, **kwargs):
        from collaboration.permissions import flag_enabled

        if not flag_enabled(FLAG_CALENDAR):
            return HttpResponse(
                "Feature not enabled.",
                status=403,
                content_type="text/plain",
            )
        return super().dispatch(request, *args, **kwargs)

    def options(self, request):
        response = HttpResponse(status=200)
        response["DAV"] = caldav.DAV_COMPLIANCE
        response["Allow"] = "OPTIONS, GET, HEAD, PROPFIND, REPORT"
        return response

    def _authenticate(self, request):
        user = _resolve_calendar_user(request)
        if user is None:
            response = HttpResponse(
                "Authentication required.",
                status=401,
                content_type="text/plain",
            )
            response["WWW-Authenticate"] = 'Basic realm="AviatoLMS calendar"'
            return None, response
        return user, None

    def _members(self, request, user):
        window = default_window(days_back=30, days_forward=335)
        result = build_calendar(user=user, window=window, max_events=2000)
        return result.events

    def _collection_url(self, request):
        return request.build_absolute_uri(request.path)

    def get(self, request):
        user, failure = self._authenticate(request)
        if user is None:
            return failure
        events = self._members(request, user)
        body = build_unified_ics(events, calendar_name=_feed_calendar_name(user))
        etag = etag_for(body)
        # A CalDAV client re-fetches the collection on a timer; without the
        # conditional request every poll re-downloads the whole calendar.
        if request.META.get("HTTP_IF_NONE_MATCH") == etag:
            return HttpResponse(status=304, headers={"ETag": etag})
        response = HttpResponse(body, content_type=ICS_CONTENT_TYPE)
        response["ETag"] = etag
        return response

    def propfind(self, request):
        user, failure = self._authenticate(request)
        if user is None:
            return failure

        depth = (request.META.get("HTTP_DEPTH") or "0").strip()
        url = self._collection_url(request)
        events = self._members(request, user)

        if depth == "0":
            body = build_unified_ics(events, calendar_name=_feed_calendar_name(user))
            xml = caldav.collection_response(url, etag_for(body), _feed_calendar_name(user))
        else:
            xml = caldav.members_response(
                url,
                events,
                get_etag=lambda ev: etag_for(build_single_event_ics(ev)),
                get_body=lambda ev: build_single_event_ics(ev),
                depth=depth,
            )
        return HttpResponse(xml, status=207, content_type=caldav.MULTISTATUS_CONTENT_TYPE)

    def report(self, request):
        """
        ``REPORT`` with ``calendar-query``: the client's sync entry point.

        Filters are read but not enforced — the collection is already scoped to
        the authenticated user's own schedule, so a time-range filter can only
        ever narrow it, never widen it. Silently ignoring a filter is better
        than a client retrying a request that will never narrow.
        """
        user, failure = self._authenticate(request)
        if user is None:
            return failure
        url = self._collection_url(request)
        events = self._members(request, user)
        xml = caldav.members_response(
            url,
            events,
            get_etag=lambda ev: etag_for(build_single_event_ics(ev)),
            get_body=lambda ev: build_single_event_ics(ev),
            depth="1",
        )
        return HttpResponse(xml, status=207, content_type=caldav.MULTISTATUS_CONTENT_TYPE)


@method_decorator(csrf_exempt, name="dispatch")
class CalDAVObjectView(View):
    """
    ``/api/collaboration/caldav/<leaf>.ics`` — one event resource.

    The leaf is matched against the hrefs the collection generated rather than
    decoded back into a uid: recovering a uid from a href is lossy, and a
    wrong recovery is a 404 on a request the client got right.
    """

    http_method_names = ["get", "head", "propfind"]

    def dispatch(self, request, *args, **kwargs):
        from collaboration.permissions import flag_enabled

        if not flag_enabled(FLAG_CALENDAR):
            return HttpResponse("Feature not enabled.", status=403)
        return super().dispatch(request, *args, **kwargs)

    def _authenticate(self, request):
        user = _resolve_calendar_user(request)
        if user is None:
            response = HttpResponse("Authentication required.", status=401)
            response["WWW-Authenticate"] = 'Basic realm="AviatoLMS calendar"'
            return None, response
        return user, None

    def _find(self, request, user, leaf):
        window = default_window(days_back=30, days_forward=335)
        events = build_calendar(
            user=user,
            window=window,
            max_events=2000,
        ).events
        for ev in events:
            if caldav.href_for(ev.uid) == leaf:
                return ev
        return None

    def get(self, request, leaf):
        user, failure = self._authenticate(request)
        if user is None:
            return failure
        event = self._find(request, user, leaf)
        if event is None:
            return HttpResponse(
                caldav.not_found_multistatus(request.build_absolute_uri()),
                status=404,
                content_type=caldav.MULTISTATUS_CONTENT_TYPE,
            )
        body = build_single_event_ics(event)
        etag = etag_for(body)
        if request.META.get("HTTP_IF_NONE_MATCH") == etag:
            return HttpResponse(status=304, headers={"ETag": etag})
        response = HttpResponse(body, content_type=ICS_CONTENT_TYPE)
        response["ETag"] = etag
        return response

    def propfind(self, request, leaf):
        user, failure = self._authenticate(request)
        if user is None:
            return failure
        event = self._find(request, user, leaf)
        url = request.build_absolute_uri(request.path)
        if event is None:
            return HttpResponse(
                caldav.not_found_multistatus(url),
                status=404,
                content_type=caldav.MULTISTATUS_CONTENT_TYPE,
            )
        body = build_single_event_ics(event)
        xml = caldav.object_response(url, body, etag_for(body))
        return HttpResponse(xml, status=207, content_type=caldav.MULTISTATUS_CONTENT_TYPE)
