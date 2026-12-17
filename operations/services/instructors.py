"""
Instructor availability, assignment and workload (Phase 3, Sprint 14 — §3.6).

The whole sprint is one question asked three ways: *can this instructor do
that?* The engine here answers it against **every** booking an instructor
holds, which is the piece the earlier sprints each owned separately:

* `ResourceBooking` (Sprint 10) — flying, simulator time, ground lessons;
* `ClassroomBooking` + `ClassroomInstructorAssignment` (Sprint 13/14) — rooms.

An instructor booked to fly at 09:00 and to teach a lecture at 10:00 is the
exact failure this sprint exists to prevent, and no single earlier engine
could see it because each knew only its own table.

Live status is **derived**, never stored: a stored status is a lie the moment
the timetable moves. Absence beats declaration beats duty — in that order.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from aviation.models import ResourceBooking
from operations.classroom_models import ClassroomBooking
from operations.instructor_models import (
    ClassroomInstructorAssignment,
    InstructorAbsence,
    InstructorAvailabilityWindow,
)

#: Live status values, in the order a coordinator triages them.
STATUS_IN_SESSION = "in_session"
STATUS_ON_LEAVE = "on_leave"
STATUS_AVAILABLE = "available"
STATUS_PREFERRED = "preferred"
STATUS_UNAVAILABLE = "unavailable"

STATUS_LABELS = {
    STATUS_IN_SESSION: "In session",
    STATUS_ON_LEAVE: "On leave",
    STATUS_AVAILABLE: "Available",
    STATUS_PREFERRED: "Preferred",
    STATUS_UNAVAILABLE: "Unavailable",
}


class AssignmentRefusal(Exception):
    """
    An instructor cannot take this assignment.

    Like the classroom and scheduling engines, the refusal carries the way
    out: which commitments clash, which absence covers the window, whether
    the window falls outside what they declared, and which *other*
    instructors are actually free — because "you cannot assign Bob" is not
    an answer a coordinator can act on.
    """

    code = "assignment_refused"

    def __init__(
        self,
        detail: str,
        *,
        clashes: list[dict] | None = None,
        absence: dict | None = None,
        outside_declaration: bool = False,
        duty_warnings: list[dict] | None = None,
        alternatives: list[dict] | None = None,
    ):
        self.detail = detail
        self.clashes = clashes or []
        self.absence = absence
        self.outside_declaration = outside_declaration
        self.duty_warnings = duty_warnings or []
        self.alternatives = alternatives or []
        super().__init__(detail)

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "detail": self.detail,
            "clashes": self.clashes,
            "absence": self.absence,
            "outside_declaration": self.outside_declaration,
            "duty_warnings": self.duty_warnings,
            "alternatives": self.alternatives,
        }


@dataclass
class Commitment:
    """One thing an instructor is already holding, from any table."""

    source: str  # "flight" | "room" | "simulator" | ...
    label: str
    start_at: datetime.datetime
    end_at: datetime.datetime
    reference: str = ""
    pk: int | None = None
    claims_duty: bool = False

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "label": self.label,
            "reference": self.reference,
            "start_at": self.start_at.isoformat(),
            "end_at": self.end_at.isoformat(),
            "claims_duty": self.claims_duty,
        }


# ---------------------------------------------------------------------------
# Loading commitments
# ---------------------------------------------------------------------------


def flight_commitments(
    instructor: Any, start: datetime.datetime, end: datetime.datetime
) -> list[Commitment]:
    """Sprint 10 bookings — the aircraft-side view of an instructor."""
    rows = ResourceBooking.objects.filter(
        instructor=instructor,
        status="scheduled",
        start_at__lt=end,
        end_at__gt=start,
    ).select_related("aircraft_type", "student")
    out = []
    for booking in rows:
        kind = booking.get_booking_type_display()
        if booking.aircraft_type_id:
            kind = f"{booking.aircraft_type.code} · {kind}"
        out.append(
            Commitment(
                source=booking.booking_type,
                label=kind,
                start_at=booking.start_at,
                end_at=booking.end_at,
                reference=f"resource-booking/{booking.pk}",
                pk=booking.pk,
                claims_duty=booking.claims_duty,
            )
        )
    return out


def room_commitments(
    instructor: Any, start: datetime.datetime, end: datetime.datetime
) -> list[Commitment]:
    """
    Sprint 13 room bookings — both the nominal teacher and any staffing.

    Two paths, because the data is: ``ClassroomBooking.instructor`` is who
    is responsible, and ``ClassroomInstructorAssignment`` adds assistants
    and observers. Reading only the first would leave an assistant free to
    be double-booked.
    """
    bookings = (
        ClassroomBooking.objects.filter(
            Q(instructor=instructor) | Q(assignments__instructor=instructor),
            status="scheduled",
            start_at__lt=end,
            end_at__gt=start,
        )
        .select_related("classroom", "instructor")
        .distinct()
    )

    out = []
    for booking in bookings:
        roles = [a.role for a in booking.assignments.all() if a.instructor_id == instructor.pk]
        role = (
            "nominal"
            if booking.instructor_id == instructor.pk
            else (", ".join(roles) if roles else "assigned")
        )
        out.append(
            Commitment(
                source="room",
                label=f"{booking.classroom.code} · {booking.title} ({role})",
                start_at=booking.start_at,
                end_at=booking.end_at,
                reference=f"classroom-booking/{booking.pk}",
                pk=booking.pk,
                # Ground time in a room does not count against flight duty limits.
                claims_duty=False,
            )
        )
    return out


def commitments(
    instructor: Any, start: datetime.datetime, end: datetime.datetime
) -> list[Commitment]:
    """Everything the instructor holds in the window, from every table."""
    return sorted(
        flight_commitments(instructor, start, end) + room_commitments(instructor, start, end),
        key=lambda c: c.start_at,
    )


def clashes_for(
    instructor: Any,
    start: datetime.datetime,
    end: datetime.datetime,
    *,
    exclude_booking: int | None = None,
) -> list[dict]:
    """Commitments in the window that overlap the proposed assignment."""
    hits = []
    for commitment in commitments(instructor, start, end):
        if exclude_booking and commitment.source == "room" and commitment.pk == exclude_booking:
            continue
        if commitment.start_at < end and start < commitment.end_at:
            hits.append(commitment.as_dict())
    return hits


# ---------------------------------------------------------------------------
# Availability declarations and absence
# ---------------------------------------------------------------------------


def declared_windows(instructor: Any, *, active_only: bool = True) -> list:
    qs = InstructorAvailabilityWindow.objects.filter(instructor=instructor)
    if active_only:
        qs = qs.filter(is_active=True)
    return list(qs.order_by("weekday", "start_time"))


def absences(instructor: Any, *, approved_only: bool = True) -> list:
    qs = InstructorAbsence.objects.filter(instructor=instructor)
    if approved_only:
        qs = qs.filter(status="approved")
    return list(qs.order_by("start_at"))


def absence_at(instructor: Any, moment: datetime.datetime) -> InstructorAbsence | None:
    return next((a for a in absences(instructor) if a.holds(moment)), None)


def is_declared_free(instructor: Any, start: datetime.datetime, end: datetime.datetime) -> bool:
    """
    Does a declaration cover the whole window?

    "Declared free" means *at least one* window covers the whole range and
    is not marked ``unavailable``. A person who declares Tue 09:00–12:00 is
    not thereby free all Tuesday, and silently rounding that up is how a
    coordinator ends up booking a 19:00 evening class for someone who never
    offered.
    """
    windows = declared_windows(instructor)
    if not windows:
        return False  # nothing declared ⇒ nothing promised
    steps = max(1, int((end - start).total_seconds() // 900))
    samples = [start + (end - start) * index / steps for index in range(steps + 1)]
    for moment in samples:
        local = timezone.localtime(moment)
        if not any(w.covers(local) for w in windows):
            return False
    return True


def live_status(instructor: Any, at: datetime.datetime | None = None) -> dict:
    """
    Where this instructor is, right now.

    Precedence, highest first:

    1. **in session** — an approved absence is overridden by a booking: the
       instructor is demonstrably working, so showing "on leave" would be
       wrong and would hide a real conflict.
    2. **on leave** — an approved absence covers this instant.
    3. **preferred / available** — a declaration covers this instant.
    4. **unavailable** — everything else, including "never declared".
    """
    moment = at or timezone.now()
    current = [c for c in commitments(instructor, moment, moment + datetime.timedelta(minutes=1))]
    if current:
        return {
            "user_id": instructor.pk,
            "name": _display_name(instructor),
            "status": STATUS_IN_SESSION,
            "label": STATUS_LABELS[STATUS_IN_SESSION],
            "detail": current[0].label,
            "until": current[0].end_at.isoformat(),
            "declared_today": _today_windows(instructor),
        }

    absence = absence_at(instructor, moment)
    if absence is not None:
        return {
            "user_id": instructor.pk,
            "name": _display_name(instructor),
            "status": STATUS_ON_LEAVE,
            "label": STATUS_LABELS[STATUS_ON_LEAVE],
            "detail": absence.get_category_display(),
            "until": absence.end_at.isoformat(),
            "declared_today": _today_windows(instructor),
        }

    local = timezone.localtime(moment)
    covering = [w for w in declared_windows(instructor) if w.covers(local)]
    covering = [w for w in covering if w.preference != "unavailable"]
    if covering:
        status = (
            STATUS_PREFERRED
            if any(w.preference == "preferred" for w in covering)
            else STATUS_AVAILABLE
        )
        return {
            "user_id": instructor.pk,
            "name": _display_name(instructor),
            "status": status,
            "label": STATUS_LABELS[status],
            "detail": (
                f"until {max(w.end_time for w in covering):%H:%M}"
                if status == STATUS_AVAILABLE
                else "prefers these hours"
            ),
            "until": None,
            "declared_today": _today_windows(instructor),
        }

    return {
        "user_id": instructor.pk,
        "name": _display_name(instructor),
        "status": STATUS_UNAVAILABLE,
        "label": STATUS_LABELS[STATUS_UNAVAILABLE],
        "detail": "No declaration covers this time",
        "until": None,
        "declared_today": _today_windows(instructor),
    }


def _today_windows(instructor: Any) -> list[dict]:
    """The declaration as it reads today — what the board shows underneath."""
    weekday = timezone.localtime().weekday()
    return [
        {
            "id": window.pk,
            "weekday": window.weekday,
            "start_time": window.start_time.strftime("%H:%M"),
            "end_time": window.end_time.strftime("%H:%M"),
            "preference": window.preference,
            "label": _weekday_name(window.weekday),
        }
        for window in declared_windows(instructor)
        if window.weekday == weekday
    ]


def _weekday_name(weekday: int) -> str:
    return [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ][max(0, min(6, weekday))]


def _display_name(user: Any) -> str:
    full = f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}".strip()
    return full or getattr(user, "email", str(user))


# ---------------------------------------------------------------------------
# Assignment
# ---------------------------------------------------------------------------


def assign_instructor(
    *,
    booking: ClassroomBooking,
    instructor: Any,
    actor,
    role: str = "lead",
    enforce_declaration: bool = False,
) -> ClassroomInstructorAssignment:
    """
    Attach an instructor to a room booking, or refuse with the way out.

    Refuses on three things, in order of how badly they matter:

    1. an **overlapping commitment** anywhere — aircraft *or* room;
    2. an **approved absence** covering the window;
    3. **duty warnings** from the Sprint 10 policy — a warning is *not* a
       refusal (the policy's own ``hard_block`` decides that separately), but
       it travels with the result so the coordinator sees it.

    ``enforce_declaration`` is opt-in because working outside a declared
    window is a normal, legitimate thing (a cover lesson, an evening class);
    it is a warning by default and a refusal when the caller asks.
    """
    clashes = clashes_for(instructor, booking.start_at, booking.end_at, exclude_booking=booking.pk)
    if clashes:
        names = ", ".join(c["label"] for c in clashes[:3])
        raise AssignmentRefusal(
            detail=(f"{_display_name(instructor)} already holds {names} at that time."),
            clashes=clashes,
            alternatives=free_instructors(
                booking.start_at,
                booking.end_at,
                exclude=instructor,
            ),
        )

    absence = next(
        (a for a in absences(instructor) if a.overlaps_range(booking.start_at, booking.end_at)),
        None,
    )
    if absence is not None:
        raise AssignmentRefusal(
            detail=(
                f"{_display_name(instructor)} is on {absence.get_category_display().lower()} "
                f"({absence.start_at:%d %b %H:%M}–{absence.end_at:%d %b %H:%M})."
            ),
            absence={
                "id": absence.pk,
                "category": absence.category,
                "reason": absence.reason,
                "start_at": absence.start_at.isoformat(),
                "end_at": absence.end_at.isoformat(),
                "substitute": (_display_name(absence.substitute) if absence.substitute_id else ""),
            },
            alternatives=free_instructors(
                booking.start_at,
                booking.end_at,
                exclude=instructor,
            ),
        )

    outside = not is_declared_free(
        instructor,
        booking.start_at,
        booking.end_at,
    )
    if enforce_declaration and outside:
        raise AssignmentRefusal(
            detail=(
                f"{_display_name(instructor)} has not declared availability "
                f"for {_window_phrase(booking)}."
            ),
            outside_declaration=True,
            alternatives=free_instructors(
                booking.start_at,
                booking.end_at,
                exclude=instructor,
            ),
        )

    warnings = duty_warnings_for(instructor, booking.start_at, booking.end_at)
    if any(w["severity"] == "blocked" for w in warnings):
        blocked = next(w for w in warnings if w["severity"] == "blocked")
        raise AssignmentRefusal(
            detail=blocked["message"],
            duty_warnings=warnings,
            alternatives=free_instructors(
                booking.start_at,
                booking.end_at,
                exclude=instructor,
            ),
        )

    assignment, created = ClassroomInstructorAssignment.objects.get_or_create(
        booking=booking,
        instructor=instructor,
        defaults={"role": role},
    )
    if created:
        assignment.assigned_by = actor
        assignment.save(update_fields=["assigned_by"])
        _audit(
            "operations.instructor_assigned",
            assignment.pk,
            actor,
            instructor=instructor.pk,
            booking=booking.pk,
            role=role,
            outside_declaration=outside,
        )
    return assignment


def _window_phrase(booking: ClassroomBooking) -> str:
    same_day = booking.start_at.date() == booking.end_at.date()
    if same_day:
        return f"{booking.start_at:%a %d %b %H:%M}–{booking.end_at:%H:%M}"
    return f"{booking.start_at:%a %d %b %H:%M}–{booking.end_at:%a %d %b %H:%M}"


def duty_warnings_for(
    instructor: Any, start: datetime.datetime, end: datetime.datetime
) -> list[dict]:
    """
    Project this instructor's duty against the active policy.

    A room session does not itself consume flight hours, so the projection
    is about the surrounding day: the Sprint 10 ledger already knows the
    flight and simulator time booked, and the coordinator needs to see the
    *approaching* limit here rather than discovering it on the day.
    """
    from aviation.services.limits import duty_issues

    issues = duty_issues(instructor, start=start, end=end)
    return [issue.as_dict() for issue in issues]


def free_instructors(
    start: datetime.datetime,
    end: datetime.datetime,
    *,
    exclude: Any = None,
    limit: int = 5,
    prefer_declared: bool = True,
) -> list[dict]:
    """
    Who else could take this window.

    The answer a coordinator needs after a refusal. Preference for people who
    actually declared availability, because an undeclared substitute is a
    last resort rather than an equal option.
    """
    from accounts.models import CustomUser

    qs = CustomUser.objects.filter(
        is_active=True,
        role__in=("instructor", "chief_flight_instructor"),
    )
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)

    free = []
    for person in qs[:40]:
        if clashes_for(person, start, end):
            continue
        if absence_at(person, start) is not None:
            continue
        declared = is_declared_free(person, start, end)
        if prefer_declared and not declared:
            continue
        free.append(
            {
                "user_id": person.pk,
                "name": _display_name(person),
                "role": person.role,
                "declared": declared,
            }
        )
        if len(free) >= limit:
            break
    return free


def _audit(action: str, target_id, actor, **metadata) -> None:
    try:
        from core_platform.audit import AuditLogger

        AuditLogger().log(
            actor=actor,
            action=action,
            target_type="instructor_assignment",
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Workload
# ---------------------------------------------------------------------------


def workload(instructor: Any, *, week_of: datetime.date | None = None) -> dict:
    """
    One instructor's week: teaching load, flight hours, duty standing.

    Teaching load comes from **both** tables, because Sprint 14's premise is
    that they are one load. Duty standing is delegated wholesale to the
    Sprint 10 ledger rather than recomputed here — two implementations of a
    regulatory limit would eventually disagree, and the regulator only reads
    one of them.
    """
    from aviation.services.limits import duty_status

    day = week_of or timezone.localdate()
    week_from = day - datetime.timedelta(days=day.weekday())
    week_to = week_from + datetime.timedelta(days=6)
    start = timezone.make_aware(datetime.datetime.combine(week_from, datetime.time.min))
    end = timezone.make_aware(datetime.datetime.combine(week_to, datetime.time.max))

    flights = flight_commitments(instructor, start, end)
    rooms = room_commitments(instructor, start, end)

    flight_hours = round(
        sum((c.end_at - c.start_at).total_seconds() / 3600 for c in flights if c.claims_duty),
        2,
    )
    room_hours = round(
        sum((c.end_at - c.start_at).total_seconds() / 3600 for c in rooms),
        2,
    )

    report = duty_status(instructor, day)
    # ``duty_warnings`` is the ledger's own ``issues`` list, verbatim. It is
    # the *standing*, not a projection: ``duty_warnings_for`` answers
    # "what if this booking were made", and passing it a whole week would ask
    # "what if this week were one 168-hour flight".
    week_warnings = list(report.get("issues", []))
    by_day: dict[str, dict] = {}
    for commitment in flights + rooms:
        key = timezone.localtime(commitment.start_at).date().isoformat()
        bucket = by_day.setdefault(key, {"date": key, "hours": 0.0, "items": []})
        bucket["hours"] += (commitment.end_at - commitment.start_at).total_seconds() / 3600
        bucket["items"].append(commitment.as_dict())
    for bucket in by_day.values():
        bucket["hours"] = round(bucket["hours"], 2)
        bucket["items"].sort(key=lambda item: item["start_at"])

    return {
        "user_id": instructor.pk,
        "name": _display_name(instructor),
        "week_from": week_from.isoformat(),
        "week_to": week_to.isoformat(),
        "timezone": settings.TIME_ZONE,
        "teaching": {
            "flight_sessions": len([c for c in flights if c.source == "flight"]),
            "simulator_sessions": len([c for c in flights if c.source == "simulator"]),
            "ground_sessions": len([c for c in flights if c.source == "ground"]),
            "room_sessions": len(rooms),
            "flight_hours": flight_hours,
            "room_hours": room_hours,
            "total_hours": round(flight_hours + room_hours, 2),
        },
        "days": [by_day[key] for key in sorted(by_day)],
        "duty": report,
        "duty_warnings": week_warnings,
        "status": live_status(instructor),
    }


def board(at: datetime.datetime | None = None) -> dict:
    """
    The coordinator's live board: every instructor, one status each.

    Sorted so the people who need attention come first — in session and on
    leave at the top, then preferred, available, unavailable — because a
    board sorted alphabetically makes you read to find the exception.
    """
    from accounts.models import CustomUser

    moment = at or timezone.now()
    people = CustomUser.objects.filter(
        is_active=True,
        role__in=("instructor", "chief_flight_instructor"),
    )
    rows = [live_status(person, moment) for person in people]

    order = {
        STATUS_IN_SESSION: 0,
        STATUS_ON_LEAVE: 1,
        STATUS_PREFERRED: 2,
        STATUS_AVAILABLE: 3,
        STATUS_UNAVAILABLE: 4,
    }
    rows.sort(key=lambda row: (order[row["status"]], row["name"].lower()))

    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {
        "at": moment.isoformat(),
        "timezone": settings.TIME_ZONE,
        "rows": rows,
        "counts": counts,
        "total": len(rows),
    }


# ---------------------------------------------------------------------------
# Unified calendar
# ---------------------------------------------------------------------------


def unified_calendar(days: int = 30) -> list[dict]:
    """
    One calendar from every resource type (Sprint 14 task 5).

    Rooms come from Sprint 13, aircraft and simulator time from Sprint 10,
    and live online sessions ride along with their room. One feed, because a
    coordinator planning a week should not have to open three screens to
    learn that the only free instructor is already in the simulator.
    """
    now = timezone.now()
    horizon = now + datetime.timedelta(days=days)
    feed: list[dict] = []

    for booking in ClassroomBooking.objects.filter(
        status="scheduled",
        start_at__gte=now,
        start_at__lt=horizon,
    ).select_related("classroom", "instructor"):
        feed.append(
            {
                "resource": "classroom",
                "resource_id": booking.classroom_id,
                "label": f"{booking.classroom.code} · {booking.title}",
                "kind": booking.session_type,
                "location": booking.classroom.location,
                "instructor": (_display_name(booking.instructor) if booking.instructor_id else ""),
                "start_at": booking.start_at.isoformat(),
                "end_at": booking.end_at.isoformat(),
                "reference": f"classroom-booking/{booking.pk}",
            }
        )

    for booking in ResourceBooking.objects.filter(
        status="scheduled",
        start_at__gte=now,
        start_at__lt=horizon,
    ).select_related("aircraft_type", "instructor", "student"):
        if booking.booking_type == "flight" and booking.aircraft_type_id:
            label = f"{booking.aircraft_type.code} · {booking.student or 'flight'}"
        elif booking.aircraft_type_id:
            label = f"{booking.aircraft_type.code} · simulator"
        else:
            label = "Ground lesson"
        feed.append(
            {
                "resource": "aircraft",
                "resource_id": booking.aircraft_type_id,
                "label": label,
                "kind": booking.booking_type,
                "location": booking.tail_number or "",
                "instructor": (_display_name(booking.instructor) if booking.instructor_id else ""),
                "start_at": booking.start_at.isoformat(),
                "end_at": booking.end_at.isoformat(),
                "reference": f"resource-booking/{booking.pk}",
            }
        )

    feed.sort(key=lambda item: item["start_at"])
    return feed


def coverage_gaps(start: datetime.datetime, end: datetime.datetime) -> list[dict]:
    """
    Declared-but-unstaffed windows in the teaching week.

    The inverse question: not "is Bob free" but "which advertised hours have
    nobody assigned". A coordinator publishes a timetable of availability and
    then has to discover the gaps by hand; this answers it in one call.
    """
    from accounts.models import CustomUser

    people = CustomUser.objects.filter(
        is_active=True,
        role__in=("instructor", "chief_flight_instructor"),
    )
    gaps: dict[tuple, dict] = {}
    for person in people:
        for window in declared_windows(person):
            if not window.overlaps_window(start, end):
                continue
            if window.preference == "unavailable":
                continue
            # Sample the window in hour steps within the requested range.
            cursor = start.replace(minute=0, second=0, microsecond=0)
            while cursor < end:
                if window.covers(cursor):
                    busy = bool(commitments(person, cursor, cursor + datetime.timedelta(minutes=1)))
                    if not busy and absence_at(person, cursor) is None:
                        key = (
                            timezone.localtime(cursor).date().isoformat(),
                            window.start_time.strftime("%H:%M"),
                        )
                        gap = gaps.setdefault(
                            key,
                            {
                                "date": key[0],
                                "start_time": key[1],
                                "hours": [],
                                "free_instructors": [],
                            },
                        )
                        # The uncovered hour itself, so a partially-staffed
                        # window says *which* hours are still open rather than
                        # leaving the coordinator to re-derive it.
                        gap["hours"].append(cursor.strftime("%H:%M"))
                        gap["free_instructors"].append(
                            {
                                "user_id": person.pk,
                                "name": _display_name(person),
                                "preference": window.preference,
                            }
                        )
                cursor += datetime.timedelta(hours=1)

    ordered = [gaps[key] for key in sorted(gaps)]
    for gap in ordered:
        # Deduplicate: one row per person, not one per sampled hour.
        seen: set[int] = set()
        unique = []
        for entry in gap["free_instructors"]:
            if entry["user_id"] in seen:
                continue
            seen.add(entry["user_id"])
            unique.append(entry)
        gap["free_instructors"] = unique
        gap["uncovered_hours"] = len(gap["hours"])
    return ordered
