"""
Simulator fleet operations (Phase 3, Sprint 15 — Part III §3.7).

Four things the plan asks for, and where each one comes from:

1. **Registry / usage dashboard** — :func:`fleet`. Live status is *derived*,
   never stored, for the same reason the instructor board is: a stored
   "available" is a lie the moment someone books the unit. A unit is
   ``in_use`` while a session holds it, ``maintenance`` while an open record
   has started, ``reserved`` when its next session is today, else
   ``available``; a retired unit leaves the board entirely.
2. **Booking** — :func:`book_session`, which *delegates* to the Sprint 10
   gates (:func:`aviation.services.scheduling.validate_booking`) with the
   unit's code as the booking's ``tail_number``. Conflict detection, duty
   projection and the type-certificate gate are therefore the ones already
   tested, not a second scheduler. What Sprint 15 adds is the alternative a
   coordinator actually wants: **another unit of the same type is free**.
3. **Session logging** — :func:`log_session`, which writes the Phase 2
   ``FlightLogEntry`` and keeps the :class:`SimulatorSession` bridge, so the
   regulatory hours appear in the student's record and the row that produced
   them stays traceable.
4. **Compliance** — :func:`student_compliance`, which reuses the Sprint 11
   regulatory facts and the Sprint 8 ``hours_summary`` rather than counting
   hours a fourth time.

Refusals are data: :class:`SimulatorRefusal` carries ``code``, ``detail`` and
the ``alternatives`` a coordinator can take, in the same shape as the Sprint 10
scheduling refusal and the Sprint 14 assignment refusal.
"""

from __future__ import annotations

import contextlib
import datetime
import logging
from typing import Any

from django.db import transaction
from django.utils import timezone

from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, has_permission

logger = logging.getLogger(__name__)

#: Mirrors the Sprint 10 alternative scanner's teaching day, so "utilisation"
#: and "free at this hour" mean the same thing on both surfaces.
OPENING_HOUR = 6
CLOSING_HOUR = 20

#: A logged session may overrun its slot by this much. Overruns happen; a
#: session logged at double its booked length is a data-entry error.
MAX_OVERRUN_PERCENT = 25

STATUS_AVAILABLE = "available"
STATUS_IN_USE = "in_use"
STATUS_MAINTENANCE = "maintenance"
STATUS_RESERVED = "reserved"
STATUS_RETIRED = "retired"


class SimulatorRefusal(Exception):
    """A simulator operation cannot proceed, with the way out attached."""

    def __init__(
        self,
        detail: str,
        *,
        code: str = "simulator_refused",
        alternatives: list[dict] | None = None,
    ):
        self.code = code
        self.detail = detail
        self.alternatives = alternatives or []
        super().__init__(detail)

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "detail": self.detail,
            "alternatives": self.alternatives,
        }


def _audit(action: str, target_type: str, target_id, actor, **metadata) -> None:
    with contextlib.suppress(Exception):
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )


def _name(user: Any) -> str:
    if user is None:
        return ""
    full = f"{user.first_name} {user.last_name}".strip()
    return full or getattr(user, "email", "")


def may_manage_fleet(user) -> bool:
    """Registry, maintenance and bookings all need the schedule owner."""
    return has_permission(user, Permission.SCHEDULE_MANAGE)


# ---------------------------------------------------------------------------
# 1. The board
# ---------------------------------------------------------------------------


def unit_bookings(code: str, start, end, *, exclude_pk: int | None = None):
    """Holdings on one unit in a window (the code *is* the tail number)."""
    from aviation.models import ResourceBooking

    qs = ResourceBooking.objects.filter(
        booking_type="simulator",
        tail_number__iexact=code,
        status__in=("scheduled", "completed"),
        start_at__lt=end,
        end_at__gt=start,
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.select_related("student", "instructor", "aircraft_type")


def unit_booking_now(code: str, moment: datetime.datetime):
    """The session holding ``code`` at ``moment``, if any.

    A window scan from "now" for an hour would miss a three-hour session
    that started at 09:00, so the overlap is asked for directly.
    """
    from aviation.models import ResourceBooking

    return (
        ResourceBooking.objects.filter(
            booking_type="simulator",
            tail_number__iexact=code,
            status="scheduled",
            start_at__lte=moment,
            end_at__gt=moment,
        )
        .select_related("student", "instructor")
        .order_by("start_at")
        .first()
    )


def unit_state(simulator: Any, at: datetime.datetime | None = None) -> dict:
    """
    Where one unit stands right now.

    Derived, in this order, because the order is the truth: a retired unit
    is gone; a unit under an open maintenance record that has started is
    out of service regardless of bookings; a unit inside a booking is in
    use; a unit with a session still to come today is reserved.
    """
    moment = at or timezone.now()
    code = simulator.code

    if not simulator.in_service:
        return {
            "status": STATUS_RETIRED,
            "label": "Retired",
            "detail": (simulator.notes[:120] or "This unit is out of the fleet."),
            "until": None,
        }

    maintenance = simulator.maintenance_window(moment)
    if maintenance is not None:
        return {
            "status": STATUS_MAINTENANCE,
            "label": "Maintenance",
            "detail": (
                f"{maintenance.get_kind_display()} — {maintenance.reference or 'no reference'}"
            ),
            "until": maintenance.next_due,
        }

    current = unit_booking_now(code, moment)
    if current is not None:
        return {
            "status": STATUS_IN_USE,
            "label": "In use",
            "detail": (
                f"{_name(current.student) or 'a session'} until "
                f"{timezone.localtime(current.end_at):%H:%M}"
            ),
            "until": current.end_at,
        }

    day_end = moment.replace(
        hour=CLOSING_HOUR,
        minute=0,
        second=0,
        microsecond=0,
    )
    if day_end <= moment:
        day_end = day_end + datetime.timedelta(days=1)
    upcoming = unit_bookings(code, moment, day_end).order_by("start_at").first()
    if upcoming is not None:
        return {
            "status": STATUS_RESERVED,
            "label": "Reserved",
            "detail": (
                f"{_name(upcoming.student) or 'a session'} at "
                f"{timezone.localtime(upcoming.start_at):%H:%M}"
            ),
            "until": upcoming.start_at,
        }

    return {
        "status": STATUS_AVAILABLE,
        "label": "Available",
        # Every other status spends `detail` on the fact that is not
        # already on the card (who has it, until when, for what). An
        # available unit has no such fact, so it names the hardware —
        # re-printing the qualification level and location that the
        # board row already carries just says the same thing twice.
        "detail": " · ".join(part for part in (simulator.manufacturer, simulator.model) if part)
        or "Free to book.",
        "until": None,
    }


def unit_row(simulator: Any, at: datetime.datetime | None = None) -> dict:
    """One board row: the registry fields plus the derived standing."""
    state = unit_state(simulator, at)
    return {
        "id": simulator.pk,
        "code": simulator.code,
        "name": simulator.name,
        "aircraft_type": simulator.aircraft_type_id,
        "aircraft_type_code": simulator.aircraft_type.code,
        "qualification_level": simulator.qualification_level,
        "qualification_level_display": simulator.get_qualification_level_display(),
        "location": simulator.location,
        "status": state["status"],
        "label": state["label"],
        "detail": state["detail"],
        "until": state["until"],
        "is_active": simulator.is_active,
        "next_booking": _next_booking(simulator, at),
        "next_due": _next_due(simulator),
        "open_maintenance": simulator.maintenance_records.filter(
            status__in=("scheduled", "in_progress"),
        ).count(),
    }


def _next_booking(simulator: Any, at: datetime.datetime | None = None) -> dict | None:
    """
    The next session on this unit, whenever it is.

    "Available" answers *now*; a coordinator still needs to know that the
    unit is spoken for tomorrow before they promise it to somebody.
    """
    from aviation.models import ResourceBooking

    booking = (
        ResourceBooking.objects.filter(
            booking_type="simulator",
            tail_number__iexact=simulator.code,
            status="scheduled",
            end_at__gt=at or timezone.now(),
        )
        .select_related("student")
        .order_by("start_at")
        .first()
    )
    if booking is None:
        return None
    return {
        "booking": booking.pk,
        "start_at": booking.start_at.isoformat(),
        "end_at": booking.end_at.isoformat(),
        "student": _name(booking.student),
    }


def _next_due(simulator: Any) -> datetime.datetime | None:
    """The soonest upcoming maintenance date — the thing that gets missed."""
    record = (
        simulator.maintenance_records.filter(
            status__in=("scheduled", "in_progress"),
            scheduled_for__gte=timezone.now(),
        )
        .order_by("scheduled_for")
        .first()
    )
    return record.scheduled_for if record else None


def fleet(at: datetime.datetime | None = None, *, institution=None) -> dict:
    """
    The usage dashboard: every unit, its live state, and the day's counts.

    Sorted exceptions-first, like the instructor board: a coordinator opening
    this page is looking for the unit that cannot be used.

    Not filtered by institution unless a caller asks: the schema *is* the
    tenant, so defaulting to "the first institution row" would hide every
    unit belonging to a second campus.
    """
    from aviation.models import Simulator

    moment = at or timezone.now()
    qs = Simulator.objects.select_related("aircraft_type")
    if institution is not None:
        qs = qs.filter(institution=institution)

    rows = [unit_row(simulator, moment) for simulator in qs]
    order = {
        STATUS_IN_USE: 0,
        STATUS_MAINTENANCE: 1,
        STATUS_RESERVED: 2,
        STATUS_AVAILABLE: 3,
        STATUS_RETIRED: 4,
    }
    rows.sort(key=lambda row: (order.get(row["status"], 9), row["code"]))

    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    day = timezone.localtime(moment).date()
    todays = _day_sessions(day)
    return {
        "at": moment.isoformat(),
        "timezone": timezone.get_current_timezone_name(),
        "date": day.isoformat(),
        "rows": rows,
        "counts": counts,
        "total": len(rows),
        "today": {
            "sessions": len(todays),
            "booked_hours": round(
                sum(b.duration_minutes for b in todays) / 60.0,
                2,
            ),
            "by_unit": _by_unit(todays),
        },
        "open_maintenance": _open_maintenance(institution),
    }


def _open_maintenance(institution=None) -> int:
    """Open maintenance records across the fleet (the audit number)."""
    from aviation.models import SimulatorMaintenance

    qs = SimulatorMaintenance.objects.filter(
        status__in=("scheduled", "in_progress"),
    )
    if institution is not None:
        qs = qs.filter(simulator__institution=institution)
    return qs.count()


def _day_sessions(day: datetime.date):
    """Simulator bookings on a day — the load the dashboard reports."""
    from aviation.models import ResourceBooking

    return list(
        ResourceBooking.objects.filter(
            booking_type="simulator",
            status__in=("scheduled", "completed"),
            start_at__date=day,
        ).select_related("student", "instructor")
    )


def _by_unit(bookings) -> dict:
    out: dict[str, int] = {}
    for booking in bookings:
        out[booking.tail_number] = out.get(booking.tail_number, 0) + booking.duration_minutes
    return {code: round(minutes / 60.0, 2) for code, minutes in sorted(out.items())}


# ---------------------------------------------------------------------------
# 2. Booking
# ---------------------------------------------------------------------------


def maintenance_conflict(simulator: Any, start, end):
    """
    The maintenance record that takes this unit out for that window.

    Window-aware rather than "is anything open right now", because booking a
    *past* window to log a delivered session must not be blocked by a
    calibration that started afterwards.
    """
    for record in simulator.maintenance_records.filter(
        status__in=("scheduled", "in_progress", "completed"),
    ):
        if record.overlaps(start, end):
            return record
    return None


def free_units(
    simulator: Any, start, end, *, exclude_pk: int | None = None, limit: int = 4
) -> list[dict]:
    """
    Other units of the same type that are free for this window.

    The alternative a coordinator actually wants when a simulator is taken:
    not another *hour*, another *machine* — same qualification, same
    syllabus stage, ready now.
    """
    from aviation.models import Simulator

    peers = Simulator.objects.filter(
        aircraft_type_id=simulator.aircraft_type_id,
        institution_id=simulator.institution_id,
        is_active=True,
        status="available",
    ).exclude(pk=simulator.pk)

    out: list[dict] = []
    for peer in peers:
        record = peer.maintenance_window()
        if record is not None:
            continue
        if unit_bookings(peer.code, start, end, exclude_pk=exclude_pk).exists():
            continue
        out.append(
            {
                "id": peer.pk,
                "code": peer.code,
                "name": peer.name,
                "location": peer.location,
                "qualification_level": peer.qualification_level,
            }
        )
        if len(out) >= limit:
            break
    return out


def book_session(
    *,
    simulator: Any,
    student: Any = None,
    instructor: Any = None,
    start: datetime.datetime,
    end: datetime.datetime,
    stage: Any = None,
    purpose: str = "",
    notes: str = "",
    actor=None,
) -> tuple[Any, list[dict]]:
    """
    Book a unit, running the Sprint 10 gates and refusing with alternatives.

    Returns ``(booking, duty_issues)``. Raises :class:`SimulatorRefusal` with
    the unit alternatives attached when the unit is out of service or busy —
    the sprint's own refusal — and re-raises the Sprint 10 refusal (already a
    409 body with time alternatives) for conflicts on the *people*.
    """
    from aviation.services.scheduling import SchedulingRefusal, validate_booking

    if not simulator.in_service:
        raise SimulatorRefusal(
            f"{simulator.code} is not in service.",
            code="simulator_retired",
        )
    clash = maintenance_conflict(simulator, start, end)
    if clash is not None:
        raise SimulatorRefusal(
            f"{simulator.code} is out for "
            f"{clash.get_kind_display().lower()}"
            + (f" ({clash.reference})" if clash.reference else "")
            + f" around {timezone.localtime(start):%d %b %H:%M}.",
            code="simulator_maintenance",
        )

    try:
        issues = validate_booking(
            start=start,
            end=end,
            booking_type="simulator",
            aircraft_type=simulator.aircraft_type,
            tail_number=simulator.code,
            student=student,
            instructor=instructor,
            stage=stage,
        )
    except SchedulingRefusal as refusal:
        if refusal.code == "conflict":
            alternatives = free_units(simulator, start, end)
            if alternatives:
                names = ", ".join(a["code"] for a in alternatives[:3])
                raise SimulatorRefusal(
                    f"{simulator.code} is already booked for that window. "
                    f"{names} {'is' if len(alternatives) == 1 else 'are'} free.",
                    code=refusal.code,
                    alternatives=alternatives,
                ) from refusal
        raise

    from aviation.models import ResourceBooking

    booking = ResourceBooking.objects.create(
        institution=simulator.institution,
        booking_type="simulator",
        aircraft_type=simulator.aircraft_type,
        tail_number=simulator.code,
        student=student,
        instructor=instructor,
        stage=stage,
        start_at=start,
        end_at=end,
        purpose=purpose,
        notes=notes,
        created_by=actor,
    )
    _audit(
        "aviation.simulator_booked",
        "simulator",
        simulator.pk,
        actor,
        booking=booking.pk,
        start_at=start.isoformat(),
        student_id=getattr(student, "id", None),
        instructor_id=getattr(instructor, "id", None),
    )
    emit_session_scheduled(booking)
    return booking, [issue.as_dict() for issue in issues]


def emit_session_scheduled(booking) -> None:
    """Fire the §4.7 outbound event for a scheduled simulator session.

    Best-effort by design: a webhook fault must never roll back a slot
    that was successfully booked. The payload is the published contract
    in ``docs/integrations/WEBHOOK-EVENT-CATALOG.md`` (classroom sessions
    surface through ``booking.created`` instead).
    """
    try:
        from connectors.dispatch import emit

        emit(
            "session.scheduled",
            {
                "session_kind": "simulator",
                "room_or_sim": booking.tail_number,
                "starts_at": booking.start_at.isoformat(),
                "ends_at": booking.end_at.isoformat(),
            },
            event_id=f"session-{booking.pk}",
        )
    except Exception:  # noqa: BLE001 — outbound side effects never crash the write
        logger.exception("session.scheduled webhook emit failed")


# ---------------------------------------------------------------------------
# 3. Session logging → the training record
# ---------------------------------------------------------------------------


def simulator_for_booking(booking: Any):
    """The unit a simulator booking holds, resolved from its tail number."""
    from aviation.models import Simulator

    if not booking.tail_number:
        return None
    return Simulator.objects.filter(code__iexact=booking.tail_number).first()


def log_session(
    *,
    booking: Any,
    actor,
    duration_minutes: int | None = None,
    scenario: str = "",
    remarks: str = "",
    role: str = "dual",
) -> Any:
    """
    Write the delivered session into the student's training record.

    The hours are not re-entered by anyone: they become a ``FlightLogEntry``
    with ``kind="simulator"`` and ``source="simulator_session"``, which is
    what ``training_record.hours_summary`` and the regulatory facts already
    read. The :class:`SimulatorSession` row keeps the provenance, and the
    one-to-one on the booking makes a second log for the same session
    impossible at the database level, not just in this function.
    """
    from aviation.models import FlightLogEntry, SimulatorSession

    if booking.booking_type != "simulator":
        raise SimulatorRefusal(
            f"Booking #{booking.pk} is a {booking.get_booking_type_display().lower()}, "
            "not a simulator session.",
            code="not_a_simulator_session",
        )
    if booking.student_id is None:
        raise SimulatorRefusal(
            "A simulator session must name a student — hours counted with "
            "nobody to attribute them to are not hours.",
            code="no_student",
        )
    if booking.status == "cancelled":
        raise SimulatorRefusal(
            f"Booking #{booking.pk} was cancelled; a cancelled session cannot "
            "be logged into the training record.",
            code="booking_cancelled",
        )
    if SimulatorSession.objects.filter(booking=booking).exists():
        raise SimulatorRefusal(
            f"Booking #{booking.pk} has already been logged into the training "
            "record — the hours would be counted twice.",
            code="already_logged",
        )
    if booking.start_at > timezone.now():
        raise SimulatorRefusal(
            "That session has not started yet; hours cannot be logged before they are flown.",
            code="not_started",
        )

    simulator = simulator_for_booking(booking)
    if simulator is None:
        raise SimulatorRefusal(
            f"No simulator unit is registered with the code "
            f"{booking.tail_number!r}, so the hours have nowhere to be "
            "attributed.",
            code="unknown_simulator",
        )
    if simulator.status == "retired":
        raise SimulatorRefusal(
            f"{simulator.code} is retired; log this session against the unit "
            "it ran on while it was in service.",
            code="simulator_retired",
        )

    booked = booking.duration_minutes
    minutes = int(duration_minutes or booked)
    if minutes <= 0:
        raise SimulatorRefusal(
            "A logged session needs a positive duration.",
            code="no_duration",
        )
    ceiling = int(booked * (100 + MAX_OVERRUN_PERCENT) / 100) or 1
    if minutes > ceiling:
        raise SimulatorRefusal(
            f"{minutes} minutes is more than the {booked}-minute slot allows "
            f"(plus {MAX_OVERRUN_PERCENT}% overrun). Extend or rebook the "
            "session instead.",
            code="duration_overrun",
        )

    with transaction.atomic():
        entry = FlightLogEntry.objects.create(
            student=booking.student,
            instructor=booking.instructor,
            aircraft_type=booking.aircraft_type or simulator.aircraft_type,
            stage=booking.stage,
            kind="simulator",
            date=booking.start_at.date(),
            duration_minutes=minutes,
            role=role,
            scenario=scenario or booking.purpose,
            remarks=remarks,
            source="simulator_session",
            created_by=actor,
        )
        session = SimulatorSession.objects.create(
            booking=booking,
            simulator=simulator,
            log_entry=entry,
            logged_by=actor,
        )
        if booking.status == "scheduled":
            booking.status = "completed"
            booking.save(update_fields=["status", "updated_at"])

    _audit(
        "aviation.simulator_session_logged",
        "simulator",
        simulator.pk,
        actor,
        booking=booking.pk,
        log_entry=entry.pk,
        minutes=minutes,
        student_id=booking.student_id,
    )
    return session


def cancel_session(booking: Any, *, reason: str = "", actor=None) -> Any:
    """Release a booked unit (the Sprint 10 cancel vocabulary, audited)."""
    if booking.booking_type != "simulator":
        raise SimulatorRefusal(
            "That booking is not a simulator session.",
            code="not_a_simulator_session",
        )
    if booking.status != "scheduled":
        raise SimulatorRefusal(
            f"Booking #{booking.pk} is {booking.status}; only scheduled sessions can be cancelled.",
            code="booking_not_scheduled",
        )
    booking.status = "cancelled"
    if reason:
        booking.notes = f"{booking.notes}\n---\nCancelled: {reason}".strip()
    booking.save(update_fields=["status", "notes", "updated_at"])
    _audit(
        "aviation.simulator_session_cancelled", "resource_booking", booking.pk, actor, reason=reason
    )
    return booking


# ---------------------------------------------------------------------------
# 4. Utilisation
# ---------------------------------------------------------------------------


def unit_utilisation(simulator: Any, on_day: datetime.date | None = None) -> dict:
    """Booked hours against the open teaching day, for one unit."""
    day = on_day or timezone.localtime().date()
    minutes = sum(
        b.duration_minutes
        for b in unit_bookings(
            simulator.code,
            timezone.make_aware(datetime.datetime.combine(day, datetime.time.min)),
            timezone.make_aware(datetime.datetime.combine(day, datetime.time.max)),
        )
    )
    open_minutes = (CLOSING_HOUR - OPENING_HOUR) * 60
    return {
        "date": day.isoformat(),
        "unit": simulator.code,
        "booked_hours": round(minutes / 60.0, 2),
        "open_hours": round(open_minutes / 60.0, 2),
        "utilisation_percent": (round(minutes / open_minutes * 100, 1) if open_minutes else 0.0),
    }


def fleet_utilisation(on_day: datetime.date | None = None) -> dict:
    """Fleet-wide utilisation for a day, plus the loggable-hours total."""
    from aviation.models import Simulator

    day = on_day or timezone.localtime().date()
    units = list(Simulator.objects.select_related("aircraft_type"))
    rows = [unit_utilisation(simulator, day) for simulator in units]
    booked = sum(r["booked_hours"] for r in rows)
    capacity = sum(r["open_hours"] for r in rows)
    return {
        "date": day.isoformat(),
        "units": rows,
        "booked_hours": round(booked, 2),
        "open_hours": round(capacity, 2),
        "utilisation_percent": (round(booked / capacity * 100, 1) if capacity else 0.0),
    }


# ---------------------------------------------------------------------------
# 5. Regulatory hours
# ---------------------------------------------------------------------------


def student_hours(student: Any) -> dict:
    """Simulator hours for one student, by unit type — Sprint 8's aggregator."""
    from aviation.services.training_record import hours_summary

    return hours_summary(student, kind="simulator")


def student_compliance(student: Any, authority: str = "easa") -> dict:
    """
    How many simulator hours this student has, against the authority.

    Delegated twice over: ``training_record.hours_summary`` for the
    aggregation, ``regulatory.gather_facts`` for the per-authority rule set.
    A fourth place that counted hours would be a fourth answer.
    """
    from aviation.services.regulatory import evaluate_requirements, gather_facts

    hours = student_hours(student)
    facts = gather_facts(student)
    requirements = evaluate_requirements(facts, authority)
    hour_rules = [
        rule for rule in requirements if rule.get("evidence", {}).get("simulator") is not None
    ]
    return {
        "user_id": student.pk,
        "name": _name(student),
        "authority": authority,
        "simulator_hours": hours["total"]["hours"],
        "sessions": hours["total"]["count"],
        "by_type": hours["by_type"],
        "total_hours": round(facts.hours_total, 2),
        "authority_hours": [
            {
                "key": rule.get("key"),
                "label": rule.get("label"),
                "reference": rule.get("reference"),
                "met": rule.get("met"),
                "simulator_hours": rule.get("evidence", {}).get("simulator"),
                "minimum": rule.get("evidence", {}).get("minimum"),
            }
            for rule in hour_rules
        ],
    }


def student_sessions(student: Any, *, limit: int = 20) -> list[dict]:
    """The logged sessions behind those hours, newest first."""
    from aviation.models import SimulatorSession

    rows = (
        SimulatorSession.objects.filter(booking__student=student)
        .select_related("simulator", "log_entry", "booking")
        .order_by("-logged_at")[:limit]
    )
    return [
        {
            "session_id": session.pk,
            "simulator": session.simulator.code,
            "simulator_name": session.simulator.name,
            "qualification_level": session.simulator.qualification_level,
            "booking": session.booking_id,
            "log_entry": session.log_entry_id,
            "date": session.log_entry.date.isoformat(),
            "start_at": session.booking.start_at.isoformat(),
            "end_at": session.booking.end_at.isoformat(),
            "duration_minutes": session.log_entry.duration_minutes,
            "scenario": session.log_entry.scenario,
            "instructor": _name(session.log_entry.instructor),
        }
        for session in rows
    ]
