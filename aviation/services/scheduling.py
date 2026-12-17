"""
Scheduling enforcement (Phase 2, Sprint 10 — Part III §3.2 scheduling).

One module answers every scheduling question so the API, the admin and any
future caller (Phase 3's classroom and simulator schedulers) get the same
answer from one place:

* **Conflicts** — an aircraft (type or tail), an instructor and a student
  may each be in only one scheduled booking at a time. Half-open
  intervals: bookings that merely touch endpoints do not conflict.
* **Alternatives** — a refusal that says only "no" is useless to a
  dispatcher, so every conflict refusal carries up to three alternative
  slots that are free for *all* involved resources.
* **Duty time** — flight hours logged plus scheduled bookings are projected
  against the active ``DutyTimePolicy``; warnings fire at ``warn_at_percent``,
  breaches block (or warn) per ``hard_block``. The rules themselves live in
  :mod:`aviation.services.limits`, the one place a limit becomes a number —
  this module decides *whether* a booking may proceed, not what the limit is.
* **Gates** — the Sprint 7 type-certificate gate (a student cannot be
  scheduled on a type they are not certificated for) and the
  prerequisite gate (a stage-gated lesson needs completed prerequisites
  or a recorded waiver).

Refusals raise :class:`SchedulingRefusal` with a machine-readable
``code``, a human ``detail`` and (for conflicts) ``alternatives``; the
view turns it into a 409 — a scheduling refusal is *data*, not an
authorization failure.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from django.db.models import Q
from django.utils import timezone

from aviation.models import (
    DutyTimePolicy,
    ResourceBooking,
    StageWaiver,
)
from aviation.services import limits
from aviation.services.limits import DutyIssue
from aviation.services.progression import APPROVER_ROLES, check_prerequisites
from aviation.services.type_certificates import can_act_on_type

logger = logging.getLogger(__name__)

#: Booking statuses that still hold their slot. Cancelled bookings never
#: conflict; completed ones are history (their time lives in the flight log).
HOLDING_STATUSES = ("scheduled",)

#: Scanning window for alternative suggestions: 06:00–20:00 local, 30-min steps.
_SLOT_STEP_MINUTES = 30
_DAY_START_HOUR = 6
_DAY_END_HOUR = 20
_ALTERNATIVE_HORIZON_DAYS = 4


class SchedulingRefusal(Exception):
    """A scheduling rule refused the request. ``code`` is machine-readable."""

    def __init__(self, code: str, detail: str, alternatives: list[dict] | None = None):
        self.code = code
        self.detail = detail
        self.alternatives = alternatives or []
        super().__init__(detail)


# ---------------------------------------------------------------------------
# Conflicts
# ---------------------------------------------------------------------------


@dataclass
class Conflict:
    """One resource that is already busy in the requested window."""

    resource: str  # "aircraft" | "instructor" | "student"
    label: str  # human name of the busy resource
    booking: ResourceBooking
    reason: str  # why this counts as a clash

    @property
    def detail(self) -> str:
        b = self.booking
        return (
            f"{self.label} is already booked "
            f"{b.start_at:%H:%M}–{b.end_at:%H:%M} on {b.start_at:%Y-%m-%d} "
            f"(booking #{b.id}" + (f", {b.purpose}" if b.purpose else "") + ")."
        )


@dataclass
class Busy:
    """Busy intervals per resource over one time horizon, loaded once."""

    aircraft: list[tuple[datetime, datetime, ResourceBooking]] = field(default_factory=list)
    instructor: list[tuple[datetime, datetime, ResourceBooking]] = field(default_factory=list)
    student: list[tuple[datetime, datetime, ResourceBooking]] = field(default_factory=list)

    @staticmethod
    def _overlaps(b_start: datetime, b_end: datetime, start: datetime, end: datetime) -> bool:
        return b_start < end and start < b_end

    def conflicts(
        self,
        *,
        start: datetime,
        end: datetime,
        aircraft_type: Any = None,
        tail_number: str = "",
        instructor: Any = None,
        student: Any = None,
    ) -> list[Conflict]:
        hits: list[Conflict] = []

        def overlaps_any(intervals):
            return [(bs, be, b) for (bs, be, b) in intervals if self._overlaps(bs, be, start, end)]

        if aircraft_type is not None:
            code = getattr(aircraft_type, "code", str(aircraft_type))
            label_tail = f"{code} · {tail_number}" if tail_number else code
            for _, _, b in overlaps_any(self.aircraft):
                if b.aircraft_type_id != aircraft_type.id:
                    continue
                same_tail = (
                    (b.tail_number or "").lower() == tail_number.lower() if tail_number else True
                )
                if tail_number and b.tail_number and not same_tail:
                    continue  # different airframe of the same type
                hits.append(
                    Conflict(
                        resource="aircraft",
                        label=label_tail,
                        booking=b,
                        reason="aircraft already booked",
                    )
                )
        if instructor is not None and instructor.id is not None:
            name = _display_name(instructor)
            for _, _, b in overlaps_any(self.instructor):
                if b.instructor_id == instructor.id:
                    hits.append(
                        Conflict(
                            resource="instructor",
                            label=f"instructor {name}",
                            booking=b,
                            reason="instructor already booked",
                        )
                    )
        if student is not None and student.id is not None:
            name = _display_name(student)
            for _, _, b in overlaps_any(self.student):
                if b.student_id == student.id:
                    hits.append(
                        Conflict(
                            resource="student",
                            label=f"student {name}",
                            booking=b,
                            reason="student already booked",
                        )
                    )
        return hits


def _display_name(user: Any) -> str:
    full = f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}".strip()
    return full or getattr(user, "email", str(user))


def _aircraft_rule_ok(candidate_tail: str, booking: ResourceBooking, aircraft_type_id: int) -> bool:
    """Does ``booking`` hold an airframe the candidate wants?

    - Candidate names a tail: conflicts with the same tail (iexact) and
      with any type-level (tail-less) claim on the type.
    - Candidate claims the type (no tail): conflicts with every booking
      on that type — a type-level reservation covers all airframes.
    """
    if booking.aircraft_type_id != aircraft_type_id:
        return False
    if candidate_tail:
        return not booking.tail_number or booking.tail_number.lower() == candidate_tail.lower()
    return True


def load_busy(
    bounds_start: datetime,
    bounds_end: datetime,
    *,
    aircraft_type: Any = None,
    tail_number: str = "",
    instructor: Any = None,
    student: Any = None,
    exclude_pk: int | None = None,
) -> Busy:
    """Fetch every slot-holding booking touching ``bounds`` for the
    resources involved, bucketed per resource. One query per resource."""
    qs = ResourceBooking.objects.filter(
        status__in=HOLDING_STATUSES,
        start_at__lt=bounds_end,
        end_at__gt=bounds_start,
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)

    busy = Busy()
    if aircraft_type is not None:
        for b in qs.filter(aircraft_type_id=aircraft_type.id).select_related(
            "aircraft_type", "student", "instructor"
        ):
            if _aircraft_rule_ok(tail_number, b, aircraft_type.id):
                busy.aircraft.append((b.start_at, b.end_at, b))
    if instructor is not None and instructor.id is not None:
        for b in qs.filter(instructor_id=instructor.id).select_related(
            "aircraft_type", "student", "instructor"
        ):
            busy.instructor.append((b.start_at, b.end_at, b))
    if student is not None and student.id is not None:
        for b in qs.filter(student_id=student.id).select_related(
            "aircraft_type", "student", "instructor"
        ):
            busy.student.append((b.start_at, b.end_at, b))
    return busy


def find_conflicts(
    *,
    start: datetime,
    end: datetime,
    aircraft_type: Any = None,
    tail_number: str = "",
    instructor: Any = None,
    student: Any = None,
    exclude_pk: int | None = None,
) -> list[Conflict]:
    """Resource clashes for the requested window (DB-backed, one shot)."""
    busy = load_busy(
        start,
        end,
        aircraft_type=aircraft_type,
        tail_number=tail_number,
        instructor=instructor,
        student=student,
        exclude_pk=exclude_pk,
    )
    return busy.conflicts(
        start=start,
        end=end,
        aircraft_type=aircraft_type,
        tail_number=tail_number,
        instructor=instructor,
        student=student,
    )


# ---------------------------------------------------------------------------
# Alternatives
# ---------------------------------------------------------------------------


def find_alternatives(
    *,
    start: datetime,
    end: datetime,
    aircraft_type: Any = None,
    tail_number: str = "",
    instructor: Any = None,
    student: Any = None,
    exclude_pk: int | None = None,
    limit: int = 3,
) -> list[dict]:
    """Up to ``limit`` slots of the same duration that are free for every
    resource involved, scanned over the next few days 06:00–20:00 in
    30-minute steps. The busy set is loaded once and scanned in memory —
    a refusal path must not hammer the database."""
    duration = end - start
    horizon_end = start + timedelta(days=_ALTERNATIVE_HORIZON_DAYS)
    busy = load_busy(
        start,
        horizon_end,
        aircraft_type=aircraft_type,
        tail_number=tail_number,
        instructor=instructor,
        student=student,
        exclude_pk=exclude_pk,
    )

    alternatives: list[dict] = []
    day = start.date()
    last_day = day + timedelta(days=_ALTERNATIVE_HORIZON_DAYS)
    while day <= last_day and len(alternatives) < limit:
        slot = datetime.combine(day, time(_DAY_START_HOUR, 0), tzinfo=start.tzinfo)
        day_end = datetime.combine(day, time(_DAY_END_HOUR, 0), tzinfo=start.tzinfo)
        while slot + duration <= day_end and len(alternatives) < limit:
            slot_end = slot + duration
            clashes = busy.conflicts(
                start=slot,
                end=slot_end,
                aircraft_type=aircraft_type,
                tail_number=tail_number,
                instructor=instructor,
                student=student,
            )
            if not clashes and slot != start:
                alternatives.append(
                    {
                        "start_at": slot.isoformat(),
                        "end_at": slot_end.isoformat(),
                    }
                )
                break  # one suggestion per day keeps the list spread out
            slot += timedelta(minutes=_SLOT_STEP_MINUTES)
        day += timedelta(days=1)
    return alternatives


# ---------------------------------------------------------------------------
# Duty time
# ---------------------------------------------------------------------------


def active_policy() -> DutyTimePolicy | None:
    """The one policy governing scheduling right now (tenant-scoped)."""
    return limits.active_policy()


def check_duty(
    users: Iterable[Any],
    *,
    start: datetime,
    end: datetime,
    policy: DutyTimePolicy | None = None,
    exclude_pk: int | None = None,
) -> list[DutyIssue]:
    """Project a candidate booking against the duty policy for every
    participant. Returns issues; a ``blocked`` one means the policy
    hard-blocks. Empty list + no policy = nothing to enforce.

    The rules themselves live in :mod:`aviation.services.limits`, which is
    also what the duty panel and the instructor workload read — so a
    booking refusal, a dashboard and a workload cannot disagree about what
    the limit is. This stays the booking-side entry point because it takes
    *participants* rather than one person.
    """
    return limits.duty_issues_for(
        users,
        start=start,
        end=end,
        exclude_pk=exclude_pk,
        policy=policy,
    )


# ---------------------------------------------------------------------------
# The full booking validation (gates in order)
# ---------------------------------------------------------------------------


def _waiver_covers(student: Any, stage) -> bool:
    """A recorded, unexpired waiver for this (student, stage) pair —
    failing closed, like progression does: no visible waiver, no override."""
    if student is None or stage is None:
        return False
    return (
        StageWaiver.objects.filter(
            student=student,
            stage=stage,
            approved_by__role__in=APPROVER_ROLES,
        )
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gte=timezone.localdate()))
        .exists()
    )


def validate_booking(
    *,
    start: datetime,
    end: datetime,
    booking_type: str = "flight",
    aircraft_type: Any = None,
    tail_number: str = "",
    student: Any = None,
    instructor: Any = None,
    stage: Any = None,
    exclude_pk: int | None = None,
    policy: DutyTimePolicy | None = None,
) -> list[DutyIssue]:
    """Run every scheduling gate for a (candidate) booking.

    Order matters: certify the people first (cheapest, most actionable),
    then prerequisites, then resource conflicts (with alternatives), then
    duty time (with next-day alternatives). Returns non-blocking duty
    warnings; raises :class:`SchedulingRefusal` on anything that must not
    happen.

    The type-certificate gate consults the *student* — blueprint Sprint 7
    task 3: "a student cannot be scheduled on a type they are not
    certificated for". Instructor certification is probe-able via the
    can_act endpoint for dispatcher review.
    """
    # 1. Type-certificate gate (Sprint 7 task 3, consumed here).
    if (
        student is not None
        and aircraft_type is not None
        and booking_type in ("flight", "simulator")
    ):
        ok, reason = can_act_on_type(student, aircraft_type)
        if not ok:
            raise SchedulingRefusal(
                "type_certificate",
                f"{_display_name(student)} may not be scheduled on {aircraft_type.code}: {reason}.",
            )

    # 2. Stage prerequisite gate (Sprint 7 task 2 — same answer as entry).
    if student is not None and stage is not None:
        check = check_prerequisites(student, stage)
        if not check.satisfied and not _waiver_covers(student, stage):
            raise SchedulingRefusal(
                "prerequisite",
                f"Cannot schedule {_display_name(student)} into stage "
                f"'{stage.title}': unmet prerequisites — "
                f"{'; '.join(check.unmet)}. A training-staff waiver can "
                f"override this.",
            )

    # 3. Resource conflicts — with alternatives, per the acceptance criteria.
    conflicts = find_conflicts(
        start=start,
        end=end,
        aircraft_type=aircraft_type,
        tail_number=tail_number,
        instructor=instructor,
        student=student,
        exclude_pk=exclude_pk,
    )
    if conflicts:
        first = conflicts[0]
        detail = first.detail
        if len(conflicts) > 1:
            others = ", ".join(sorted({c.label for c in conflicts[1:]}))
            detail += f" Also busy: {others}."
        alternatives = find_alternatives(
            start=start,
            end=end,
            aircraft_type=aircraft_type,
            tail_number=tail_number,
            instructor=instructor,
            student=student,
            exclude_pk=exclude_pk,
        )
        raise SchedulingRefusal("conflict", detail, alternatives=alternatives)

    # 4. Duty time — warnings before breach, hard blocks per policy.
    issues = check_duty(
        [student, instructor],
        start=start,
        end=end,
        policy=policy,
        exclude_pk=exclude_pk,
    )
    blockers = [i for i in issues if i.severity == "blocked"]
    if blockers:
        alternatives = _duty_alternatives(
            start=start,
            end=end,
            aircraft_type=aircraft_type,
            tail_number=tail_number,
            instructor=instructor,
            student=student,
            exclude_pk=exclude_pk,
            policy=policy,
        )
        raise SchedulingRefusal(
            "duty",
            " ".join(i.message for i in blockers),
            alternatives=alternatives,
        )
    return issues


def _duty_alternatives(
    *,
    start,
    end,
    aircraft_type,
    tail_number,
    instructor,
    student,
    exclude_pk,
    policy: DutyTimePolicy | None,
) -> list[dict]:
    """Next-day slots where neither conflicts nor duty block the booking."""
    duration = end - start
    alternatives: list[dict] = []
    day = start.date() + timedelta(days=1)
    last_day = start.date() + timedelta(days=_ALTERNATIVE_HORIZON_DAYS)
    while day <= last_day and len(alternatives) < 2:
        candidate = datetime.combine(day, start.timetz())
        candidate_end = candidate + duration
        try:
            validate_booking(
                start=candidate,
                end=candidate_end,
                booking_type="flight" if aircraft_type else "ground",
                aircraft_type=aircraft_type,
                tail_number=tail_number,
                student=student,
                instructor=instructor,
                exclude_pk=exclude_pk,
                policy=policy,
            )
        except SchedulingRefusal:
            day += timedelta(days=1)
            continue
        alternatives.append(
            {
                "start_at": candidate.isoformat(),
                "end_at": candidate_end.isoformat(),
            }
        )
        day += timedelta(days=1)
    return alternatives
