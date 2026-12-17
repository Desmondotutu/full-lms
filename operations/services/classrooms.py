"""
Classroom booking engine (Phase 3, Sprint 13 — §3.5).

One conflict-checked window per room, the availability grid a coordinator
reads, and the refusal that matters: a room clash answers **409** with the
overlapping session *and* with rooms and slots that are actually free — the
same contract the aviation scheduling engine set in Sprint 10, so the UI can
never show a refusal without a way forward.
"""

from __future__ import annotations

import datetime
import logging

from django.conf import settings
from django.utils import timezone

from operations.classroom_models import Classroom, ClassroomBooking

logger = logging.getLogger(__name__)

#: Bookable hours, local. A campus that runs evening classes widens these.
DAY_START_HOUR = 7
DAY_END_HOUR = 21
SLOT_MINUTES = 60
ALTERNATIVE_LOOKAHEAD_DAYS = 3


class BookingConflict(Exception):
    """A room is already held. Carries the way out, not just the 'no'."""

    code = "conflict"

    def __init__(self, detail: str, alternatives: list[dict], overlapping: dict):
        self.detail = detail
        self.alternatives = alternatives
        self.overlapping = overlapping
        super().__init__(detail)

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "detail": self.detail,
            # A room is booked in campus time, so the client must render in
            # campus time too — otherwise a 09:00 class shows as 10:00 to a
            # coordinator whose laptop sits in another timezone.
            "timezone": settings.TIME_ZONE,
            "overlapping": self.overlapping,
            "alternatives": self.alternatives,
        }


def scheduled_bookings(
    *, classroom: Classroom | None = None, day: datetime.date | None = None
) -> list[ClassroomBooking]:
    qs = ClassroomBooking.objects.filter(status="scheduled").select_related(
        "classroom",
        "instructor",
    )
    if classroom is not None:
        qs = qs.filter(classroom=classroom)
    if day is not None:
        start = timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))
        qs = qs.filter(start_at__lt=start + datetime.timedelta(days=1), end_at__gt=start)
    return list(qs.order_by("start_at"))


def find_conflict(
    classroom: Classroom,
    start_at: datetime.datetime,
    end_at: datetime.datetime,
    *,
    exclude_booking: ClassroomBooking | None = None,
) -> ClassroomBooking | None:
    """The booking that would clash, or None. Half-open intervals."""
    qs = ClassroomBooking.objects.filter(
        classroom=classroom,
        status="scheduled",
        start_at__lt=end_at,
        end_at__gt=start_at,
    )
    if exclude_booking is not None and exclude_booking.pk:
        qs = qs.exclude(pk=exclude_booking.pk)
    return qs.select_related("classroom", "instructor").order_by("start_at").first()


def _room_fits(classroom: Classroom, headcount: int) -> bool:
    return classroom.is_active and classroom.fits(headcount)


def suggest_alternatives(
    *,
    start_at: datetime.datetime,
    end_at: datetime.datetime,
    headcount: int = 0,
    exclude_classroom: Classroom | None = None,
    limit: int = 5,
) -> list[dict]:
    """
    Rooms free for the same window, then free slots in the same room.

    Rooms come first: a coordinator usually cares more about *where* than
    *when*. Only rooms that actually fit the headcount are offered — a
    12-seat room for a 30-person lecture is not an alternative.
    """
    candidates = [
        room
        for room in Classroom.objects.filter(is_active=True)
        if _room_fits(room, headcount)
        and not (exclude_classroom and room.pk == exclude_classroom.pk)
    ]
    alternatives: list[dict] = []
    for room in candidates:
        if find_conflict(room, start_at, end_at) is None:
            alternatives.append(
                {
                    "kind": "room",
                    "classroom_id": room.pk,
                    "code": room.code,
                    "name": room.name,
                    "capacity": room.capacity,
                    "location": room.location,
                    "start_at": start_at.isoformat(),
                    "end_at": end_at.isoformat(),
                }
            )
        if len(alternatives) >= limit:
            return alternatives

    # No free room in this window — offer the soonest free slots in the room
    # the coordinator asked for, so the fix is one click away either way.
    if exclude_classroom is not None:
        for day_offset in range(ALTERNATIVE_LOOKAHEAD_DAYS):
            day = (start_at + datetime.timedelta(days=day_offset)).date()
            for slot in _day_slots(day, start_at.strftime("%H:%M")):
                slot_start, slot_end = slot
                if find_conflict(exclude_classroom, slot_start, slot_end) is None:
                    alternatives.append(
                        {
                            "kind": "slot",
                            "classroom_id": exclude_classroom.pk,
                            "code": exclude_classroom.code,
                            "name": exclude_classroom.name,
                            "capacity": exclude_classroom.capacity,
                            "location": exclude_classroom.location,
                            "start_at": slot_start.isoformat(),
                            "end_at": slot_end.isoformat(),
                        }
                    )
                    if len(alternatives) >= limit:
                        return alternatives
    return alternatives


def _day_slots(day: datetime.date, reference: str = "") -> list[tuple]:
    """Hourly slots for ``day``, starting at the reference time first."""
    slots = []
    reference_hour = int(reference[:2]) if reference else DAY_START_HOUR
    hours = list(range(DAY_START_HOUR, DAY_END_HOUR))
    hours.sort(key=lambda h: abs(h - reference_hour))
    for hour in hours:
        start = timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour)))
        slots.append((start, start + datetime.timedelta(minutes=SLOT_MINUTES)))
    return slots


def create_booking(
    *,
    classroom: Classroom,
    title: str,
    start_at: datetime.datetime,
    end_at: datetime.datetime,
    session_type: str = "lecture",
    actor=None,
    expected_attendance: int = 0,
    course_offering=None,
    instructor=None,
    meeting_url: str = "",
    notes: str = "",
) -> ClassroomBooking:
    """Book a room, or refuse with the way out attached."""
    if start_at < timezone.now() - datetime.timedelta(minutes=1):
        raise ValueError("A room cannot be booked in the past.")
    if not classroom.fits(expected_attendance):
        raise ValueError(
            f"{classroom.code} seats {classroom.capacity}; {expected_attendance} expected."
        )
    clash = find_conflict(classroom, start_at, end_at)
    if clash is not None:
        raise BookingConflict(
            detail=(
                f"{classroom.code} is already booked {clash.start_at:%Y-%m-%d %H:%M}–"
                f"{clash.end_at:%H:%M} for “{clash.title}”"
                + (f" ({clash.get_session_type_display()})" if clash.session_type else "")
                + "."
            ),
            overlapping={
                "id": clash.pk,
                "title": clash.title,
                "session_type": clash.session_type,
                "start_at": clash.start_at.isoformat(),
                "end_at": clash.end_at.isoformat(),
                "instructor": (clash.instructor.get_full_name() if clash.instructor_id else ""),
            },
            alternatives=suggest_alternatives(
                start_at=start_at,
                end_at=end_at,
                headcount=expected_attendance,
                exclude_classroom=classroom,
            ),
        )
    booking = ClassroomBooking.objects.create(
        classroom=classroom,
        title=title,
        session_type=session_type,
        start_at=start_at,
        end_at=end_at,
        course_offering=course_offering,
        instructor=instructor,
        expected_attendance=expected_attendance,
        meeting_url=meeting_url,
        notes=notes,
        created_by=actor,
    )
    _emit_booking_event(booking)
    return booking


def _emit_booking_event(booking) -> None:
    """Fire the §4.7 outbound event for a new booking (best-effort: a
    webhook fault must never roll back a room that was successfully
    booked)."""
    try:
        from connectors.dispatch import emit

        emit(
            "booking.created",
            {
                "booking_id": booking.pk,
                "resource": booking.classroom.code,
                "title": booking.title,
                "start_at": booking.start_at.isoformat(),
                "end_at": booking.end_at.isoformat(),
                "instructor": (booking.instructor.get_full_name() if booking.instructor_id else ""),
                "expected_attendance": booking.expected_attendance,
            },
            event_id=f"booking-{booking.pk}",
        )
    except Exception:  # noqa: BLE001 — outbound side effects never crash the write
        logger.exception("booking webhook emit failed")


def availability(classroom: Classroom, day: datetime.date) -> dict:
    """The coordinator's day view for one room: every hour free or taken."""
    bookings = scheduled_bookings(classroom=classroom, day=day)
    slots = []
    for hour in range(DAY_START_HOUR, DAY_END_HOUR):
        start = timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour)))
        end = start + datetime.timedelta(hours=1)
        clash = next((b for b in bookings if b.start_at < end and start < b.end_at), None)
        slots.append(
            {
                "hour": hour,
                "start_at": start.isoformat(),
                "end_at": end.isoformat(),
                "state": "in_use" if clash else "free",
                "booking": None
                if not clash
                else {
                    "id": clash.pk,
                    "title": clash.title,
                    "session_type": clash.session_type,
                    "start_at": clash.start_at.isoformat(),
                    "end_at": clash.end_at.isoformat(),
                },
            }
        )
    return {
        "classroom": {"id": classroom.pk, "code": classroom.code, "name": classroom.name},
        "date": day.isoformat(),
        "timezone": settings.TIME_ZONE,
        "bookings": [
            {
                "id": b.pk,
                "title": b.title,
                "session_type": b.session_type,
                "start_at": b.start_at.isoformat(),
                "end_at": b.end_at.isoformat(),
                "instructor": b.instructor.get_full_name() if b.instructor_id else "",
                "expected_attendance": b.expected_attendance,
            }
            for b in bookings
        ],
        "slots": slots,
        "booked_hours": round(sum(b.duration_minutes for b in bookings) / 60, 2),
        "utilisation_percent": int(
            100
            * sum(b.duration_minutes for b in bookings)
            / max(1, (DAY_END_HOUR - DAY_START_HOUR) * 60)
        ),
    }


def day_conflicts(day: datetime.date) -> list[dict]:
    """
    Overlaps *within* one room on a day.

    A double-booked room is a data-entry mistake the coordinator should see
    rather than discover on the day; ``ClassroomBooking.clean`` prevents it on
    the write path, so this reports anything that slipped through (imports,
    direct SQL) and is a genuine audit aid.
    """
    by_room: dict[int, list[ClassroomBooking]] = {}
    for booking in scheduled_bookings(day=day):
        by_room.setdefault(booking.classroom_id, []).append(booking)

    overlaps = []
    for room_id, bookings in by_room.items():
        ordered = sorted(bookings, key=lambda b: b.start_at)
        for earlier, later in zip(ordered, ordered[1:], strict=False):
            if earlier.end_at > later.start_at:
                overlaps.append(
                    {
                        "classroom_id": room_id,
                        "code": ordered[0].classroom.code,
                        "earlier": {
                            "id": earlier.pk,
                            "title": earlier.title,
                            "end_at": earlier.end_at.isoformat(),
                        },
                        "later": {
                            "id": later.pk,
                            "title": later.title,
                            "start_at": later.start_at.isoformat(),
                        },
                    }
                )
    return overlaps


def notify_booking_change(booking: ClassroomBooking, actor, *, cancelled: bool = False) -> None:
    """Tell the people who care when a room changes hands."""
    from core_platform.notifications import (
        NotificationChannel,
        NotificationService,
    )

    recipients = []
    if booking.instructor_id:
        recipients.append(booking.instructor)
    if booking.created_by_id and booking.created_by_id != getattr(actor, "pk", None):
        recipients.append(booking.created_by)
    if not recipients:
        return

    service = NotificationService()
    template = "classroom_booking_cancelled" if cancelled else "classroom_booking_changed"
    for recipient in recipients:
        service.send(
            template_key=template,
            recipient=recipient,
            channels=[NotificationChannel.IN_APP],
            variables={
                "title": booking.title,
                "classroom": f"{booking.classroom.code} · {booking.classroom.name}",
                "when": booking.start_at.strftime("%Y-%m-%d %H:%M"),
                "reason": booking.cancellation_reason if cancelled else "",
                "actor": getattr(actor, "get_full_name", lambda: "")() or "Someone",
            },
        )


def calendar_feed(days: int = 30) -> list[dict]:
    """
    Every scheduled room booking in the next ``days`` days, sorted.

    A month window rather than three sampled days: a coordinator asks "what is
    on this calendar", and a grid with holes in it is not a calendar. Phase 3
    Sprint 14 asks for one combined view; this is the room half of it, with
    simulators and live sessions contributing their own windows.
    """
    now = timezone.now()
    horizon = now + datetime.timedelta(days=days)
    bookings = (
        ClassroomBooking.objects.filter(
            status="scheduled",
            start_at__gte=now,
            start_at__lt=horizon,
        )
        .select_related("classroom", "instructor")
        .order_by("start_at")
    )

    feed = []
    for booking in bookings:
        feed.append(
            {
                "resource": "classroom",
                "resource_id": booking.classroom_id,
                "label": f"{booking.classroom.code} · {booking.title}",
                "session_type": booking.session_type,
                "location": booking.classroom.location,
                "instructor": (booking.instructor.get_full_name() if booking.instructor_id else ""),
                "start_at": booking.start_at.isoformat(),
                "end_at": booking.end_at.isoformat(),
                "booking_id": booking.pk,
            }
        )
    return feed


def campus_timezone() -> str:
    """The zone rooms are booked in. The UI renders in this, not the laptop's."""
    return settings.TIME_ZONE
