"""
DRF ViewSet for Calendar events (TG-2.5.3).

Supports list (filterable by date range, scope, role), CRUD for admins,
and iCal export for individual events and full calendar feeds.
"""
from rest_framework import viewsets, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework import status
from django.http import HttpResponse
from django.utils import timezone
from django.db.models import Q

from academic.models import CalendarEvent
from core_platform.rbac import require_perm, Permission
from .calendar_serializers import CalendarEventSerializer, CalendarEventListSerializer


class CalendarEventViewSet(viewsets.ModelViewSet):
    """CRUD for calendar events, scoped to tenant."""

    queryset = CalendarEvent.objects.select_related(
        "course_offering__course", "created_by",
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

        # Scope filters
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

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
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


def _generate_ical(events) -> str:
    """Generate an iCalendar (RFC 5545) string from a list of CalendarEvents."""
    from datetime import timezone as tz

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AviatoLMS//Academic Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    for event in events:
        dtformat = "%Y%m%dT%H%M%S"
        start_str = event.start_datetime.strftime(dtformat) + "Z"
        end_str = event.end_datetime.strftime(dtformat) + "Z"

        lines.extend([
            "BEGIN:VEVENT",
            f"UID:event-{event.id}@aviatolms",
            f"DTSTART:{start_str}",
            f"DTEND:{end_str}",
            f"SUMMARY:{event.title}",
        ])
        if event.description:
            # Fold long lines per RFC 5545
            desc = event.description.replace("\n", "\\n").replace(",", "\\,")
            lines.append(f"DESCRIPTION:{desc}")
        if event.recurrence_rule:
            lines.append(f"RRULE:{event.recurrence_rule}")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
