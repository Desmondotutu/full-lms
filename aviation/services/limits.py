"""
Duty limits, queried one way (Phase 3 consolidation).

There used to be three readings of the same regulatory numbers in this
codebase, and they had already started to disagree:

1. ``scheduling.check_duty`` projected a candidate booking against the
   policy and returned structured ``DutyIssue`` objects.
2. ``scheduling.duty_report`` recomputed the same day/week/consecutive-day
   windows for the dashboard, and returned them again as **prose strings**.
3. ``operations.services.instructors._warnings_from_windows`` then parsed
   those windows a third time to rebuild structured warnings for the
   instructor workload — because the strings carried no severity and the
   windows carried no message.

Two implementations of a regulatory limit eventually disagree, and the
regulator only reads one of them. This module is that one: :func:`active_policy`
plus :func:`limit_windows` answer *what is the limit and how close is this
person to it*, and everything else — a booking refusal, a duty panel, an
instructor workload — is a rendering of the same answer. The message, the
severity, the numbers and the ``code`` all come from
:class:`LimitWindow`, so there is exactly one place where a rule becomes
prose.

Two questions, one computation:

* **standing** — "where does this person sit today?" (``candidate=0``), which
  is what a dashboard and a workload read;
* **projection** — "what would they reach if this booking were made?"
  (``candidate`` = the booking's hours), which is what a booking or an
  assignment is checked against.

The only difference between the two is the verb in the message, because
that is the only fact that differs. Every number, threshold, code and
severity is shared.
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from django.db.models import Q
from django.utils import timezone

from aviation.models import DutyTimePolicy, FlightLogEntry, ResourceBooking

#: Window names, stable in the API and in the UI.
WINDOW_DAY = "day"
WINDOW_WEEK = "week"
WINDOW_STREAK = "consecutive_days"

#: Flight hours come from the log *and* from bookings not yet flown; both
#: count toward duty, so a completed simulator session cannot vanish from
#: the ledger just because nobody logged it twice.
DUTY_BOOKING_TYPES = ("flight", "simulator")


def _display_name(user: Any) -> str:
    if user is None:
        return ""
    if hasattr(user, "get_full_name"):
        return user.get_full_name() or getattr(user, "email", "")
    return str(user)


# ---------------------------------------------------------------------------
# The policy
# ---------------------------------------------------------------------------


def active_policy() -> Optional[DutyTimePolicy]:
    """The one policy governing scheduling right now (tenant-scoped)."""
    return (
        DutyTimePolicy.objects.filter(is_active=True)
        .order_by("-updated_at")
        .first()
    )


def policy_snapshot(policy: Optional[DutyTimePolicy]) -> Optional[dict]:
    """The policy as the API renders it, in one place."""
    if policy is None:
        return None
    return {
        "id": policy.id,
        "name": policy.name,
        "authority": policy.authority,
        "max_flight_hours_day": float(policy.max_flight_hours_day),
        "max_flight_hours_week": float(policy.max_flight_hours_week),
        "max_consecutive_days": policy.max_consecutive_days,
        "warn_at_percent": policy.warn_at_percent,
        "hard_block": policy.hard_block,
    }


# ---------------------------------------------------------------------------
# The hours
# ---------------------------------------------------------------------------


def week_bounds(day: datetime.date) -> tuple[datetime.date, datetime.date]:
    """Monday–Sunday of the week containing ``day``."""
    monday = day - datetime.timedelta(days=day.weekday())
    return monday, monday + datetime.timedelta(days=6)


def logged_hours(user: Any, day_from: datetime.date,
                 day_to: datetime.date) -> float:
    """Logged block hours (as student or instructor) in [day_from, day_to]."""
    minutes = sum(
        FlightLogEntry.objects.filter(
            Q(student=user) | Q(instructor=user),
            kind__in=DUTY_BOOKING_TYPES,
            date__gte=day_from, date__lte=day_to,
        ).values_list("duration_minutes", flat=True)
    )
    return round(minutes / 60.0, 2)


def booked_hours(user: Any, day_from: datetime.date,
                 day_to: datetime.date,
                 *, exclude_pk: Optional[int] = None) -> float:
    """Scheduled (not yet flown) duty-claiming bookings in the window.

    Counted on their start date; completed bookings are excluded because
    their time already lives in the flight log.
    """
    qs = ResourceBooking.objects.filter(
        status="scheduled",
        booking_type__in=DUTY_BOOKING_TYPES,
        start_at__date__gte=day_from,
        start_at__date__lte=day_to,
    ).filter(Q(student=user) | Q(instructor=user))
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    minutes = sum(
        int((b.end_at - b.start_at).total_seconds() // 60) for b in qs
    )
    return round(minutes / 60.0, 2)


def used_hours(user: Any, day_from: datetime.date,
               day_to: datetime.date,
               *, exclude_pk: Optional[int] = None) -> float:
    """Logged **plus** already-booked duty hours in the window."""
    return round(
        logged_hours(user, day_from, day_to)
        + booked_hours(user, day_from, day_to, exclude_pk=exclude_pk),
        2,
    )


def consecutive_active_days(user: Any, through: datetime.date,
                            also_active: Optional[datetime.date] = None) -> int:
    """How many consecutive calendar days of flight activity end at
    ``through`` (``also_active`` forces that date to count, e.g. the day a
    candidate booking would add)."""
    active = set(
        FlightLogEntry.objects.filter(
            Q(student=user) | Q(instructor=user),
            date__lte=through,
        ).values_list("date", flat=True)
    )
    active |= set(
        ResourceBooking.objects.filter(
            status="scheduled",
            booking_type__in=DUTY_BOOKING_TYPES,
            start_at__date__lte=through,
        ).filter(Q(student=user) | Q(instructor=user))
        .values_list("start_at__date", flat=True)
    )
    if also_active is not None:
        active.add(also_active)
    if through not in active:
        return 0
    streak = 0
    cursor = through
    while cursor in active:
        streak += 1
        cursor -= datetime.timedelta(days=1)
    return streak


# ---------------------------------------------------------------------------
# The windows — the one calculation
# ---------------------------------------------------------------------------


@dataclass
class DutyIssue:
    """One person's standing or projection against one rule."""

    user: Any
    code: str
    severity: str          # "warning" | "blocked"
    window: str            # "day" | "week" | "consecutive_days"
    message: str
    used_hours: float = 0.0
    limit_hours: float = 0.0
    projected_hours: float = 0.0
    unit: str = "hours"

    def as_dict(self) -> dict:
        return {
            "user_id": getattr(self.user, "id", None),
            "user": _display_name(self.user),
            "code": self.code,
            "severity": self.severity,
            "window": self.window,
            "message": self.message,
            "used_hours": self.used_hours,
            "limit_hours": self.limit_hours,
            "projected_hours": self.projected_hours,
            "unit": self.unit,
        }


@dataclass(frozen=True)
class LimitWindow:
    """
    One rule, one person's distance from it.

    ``used`` is what they have; ``candidate`` is what a proposed booking
    would add (0 for a standing report); ``severity`` is the verdict, or
    ``None`` when they are inside the limit and below the warn threshold.
    A window that is healthy still knows how to describe itself and to
    render itself as a bar, so no caller has to recompute a percentage.
    """

    name: str
    unit: str                    # "hours" | "days"
    used: float
    limit: float
    start_date: Optional[datetime.date] = None
    end_date: Optional[datetime.date] = None
    candidate: float = 0.0
    policy_name: str = ""
    warn_at_percent: float = 100.0
    hard_block: bool = False

    # -- derived ---------------------------------------------------------

    @property
    def projected(self) -> float:
        return round(self.used + self.candidate, 2)

    @property
    def warn_at(self) -> float:
        return round(self.limit * self.warn_at_percent / 100.0, 2)

    @property
    def percent(self) -> float:
        if not self.limit:
            return 0.0
        return round(self.used / self.limit * 100, 1)

    @property
    def breached(self) -> bool:
        return self.projected > self.limit

    @property
    def warned(self) -> bool:
        return self.projected >= self.warn_at

    @property
    def severity(self) -> Optional[str]:
        """``"blocked"``, ``"warning"`` or ``None`` — decided here, once."""
        if not self.warned:
            return None
        if self.breached:
            return "blocked" if self.hard_block else "warning"
        return "warning"

    @property
    def code(self) -> str:
        """
        ``duty_day`` when the limit is breached, ``duty_day_warn`` when it
        is merely approached.

        Driven by *breach*, not by severity: under a soft policy a breach
        is still a breach — reported as a warning, but named ``duty_day``
        so the code keeps meaning "this rule's limit was exceeded".
        """
        if self.breached:
            return f"duty_{self.name}"
        return f"duty_{self.name}_warn" if self.warned else f"duty_{self.name}"

    @property
    def projecting(self) -> bool:
        return self.candidate > 0

    # -- rendering -------------------------------------------------------

    def scope(self) -> str:
        if self.name == WINDOW_DAY:
            return f"on {self.start_date}"
        if self.name == WINDOW_WEEK:
            return f"this week ({self.start_date}–{self.end_date})"
        return "on consecutive days"

    def subject(self) -> str:
        """The numbers without a verb — for a caller rendering its own text."""
        if self.unit == "days":
            return f"{self.used:g} of {self.limit:g} consecutive duty days"
        return f"{self.used:g} of {self.limit:g} flight hours {self.scope()}"

    def message(self, user: Any = None) -> str:
        """
        The one sentence that describes this window.

        Only the verb differs between a standing report and a projection;
        the rule, the numbers, the threshold and the policy name are shared,
        so the booking refusal and the dashboard can never disagree about
        what the limit is.
        """
        name = _display_name(user) if user is not None else ""
        warn = f"{self.warn_at_percent:g}% warn threshold"
        who = f"{name} " if name else ""
        # The only difference between a standing report and a projection.
        active = "would be" if self.projecting else "has been"
        reach = "would reach" if self.projecting else "has reached"

        if self.severity == "blocked":
            if self.unit == "days":
                return (
                    f"{name} {active} active {self.used:g} consecutive days, "
                    f"over the {self.limit:g}-day limit "
                    f"({self.policy_name}) — a rest period is required."
                )
            label = "daily" if self.name == WINDOW_DAY else "weekly"
            return (
                f"{name} {reach} {self.projected:g} flight hours "
                f"{self.scope()}, over the {self.limit:g}h {label} limit "
                f"({self.policy_name})."
            )

        if self.unit == "days":
            return (
                f"{who}{active} active {self.used:g} consecutive days "
                f"({self.limit:g}-day limit, {warn})."
            )
        label = "daily" if self.name == WINDOW_DAY else "weekly"
        return (
            f"{who}{reach} {self.projected:g} of {self.limit:g} "
            f"{label} flight hours ({warn})."
        )

    def issue(self, user: Any) -> Optional[DutyIssue]:
        """The structured verdict, or ``None`` when this window is healthy."""
        if self.severity is None:
            return None
        return DutyIssue(
            user=user,
            code=self.code,
            severity=self.severity,
            window=self.name,
            message=self.message(user),
            used_hours=self.used,
            limit_hours=self.limit,
            projected_hours=self.projected,
            unit=self.unit,
        )

    def as_dict(self) -> dict:
        """
        The API window shape.

        Per-window keys (``used_hours``/``days``) are kept because they are
        an established contract the duty panel reads; ``unit``, ``severity``
        and ``code`` are added so a caller can style a breach without
        parsing prose.
        """
        payload = {
            "name": self.name,
            "unit": self.unit,
            "used": self.used,
            "limit": self.limit,
            "percent": self.percent,
            "warned": self.warned,
            "breached": self.breached,
            "severity": self.severity,
            "code": self.code,
        }
        if self.name == WINDOW_STREAK:
            payload.update({"days": self.used, "limit": self.limit})
        else:
            payload.update({
                "used_hours": self.used,
                "limit_hours": self.limit,
            })
            if self.name == WINDOW_DAY:
                payload["date"] = (
                    self.start_date.isoformat() if self.start_date else None
                )
            else:
                payload["week_start"] = (
                    self.start_date.isoformat() if self.start_date else None
                )
                payload["week_end"] = (
                    self.end_date.isoformat() if self.end_date else None
                )
        return payload


def limit_windows(user: Any, *, on_day: Optional[datetime.date] = None,
                  exclude_pk: Optional[int] = None, candidate: float = 0.0,
                  policy: Optional[DutyTimePolicy] = None) -> list[LimitWindow]:
    """
    Every duty rule, answered for one person on one day.

    ``candidate`` is the duty-claiming hours a proposed booking would add;
    pass 0 for a standing report. The windows are returned in rule order
    (day, week, consecutive days) because that is the order a reader
    cares in.
    """
    policy = policy if policy is not None else active_policy()
    if policy is None:
        return []

    day = on_day or timezone.localdate()
    week_from, week_to = week_bounds(day)
    warn_at = float(policy.warn_at_percent)
    # A projected booking makes its own day count towards the streak; a
    # standing report asks about the streak as it stands today.
    also_active = day if candidate > 0 else None

    day_used = used_hours(user, day, day, exclude_pk=exclude_pk)
    week_used = used_hours(user, week_from, week_to, exclude_pk=exclude_pk)
    streak = float(consecutive_active_days(user, day, also_active=also_active))

    common = {
        "candidate": round(max(0.0, candidate), 2),
        "policy_name": policy.name,
        "warn_at_percent": warn_at,
        "hard_block": policy.hard_block,
    }
    return [
        LimitWindow(
            name=WINDOW_DAY, unit="hours", used=day_used,
            limit=float(policy.max_flight_hours_day),
            start_date=day, end_date=day, **common,
        ),
        LimitWindow(
            name=WINDOW_WEEK, unit="hours", used=week_used,
            limit=float(policy.max_flight_hours_week),
            start_date=week_from, end_date=week_to, **common,
        ),
        LimitWindow(
            name=WINDOW_STREAK, unit="days", used=streak,
            limit=float(policy.max_consecutive_days),
            start_date=day, end_date=day, **common,
        ),
    ]


def issues_for_windows(windows: Iterable[LimitWindow], user: Any) -> list[DutyIssue]:
    """The structured verdicts for a set of windows, healthy ones dropped."""
    return [issue for issue in (w.issue(user) for w in windows) if issue]


# ---------------------------------------------------------------------------
# The two questions
# ---------------------------------------------------------------------------


def duty_issues(user: Any, *, start: datetime.datetime, end: datetime.datetime,
                exclude_pk: Optional[int] = None,
                policy: Optional[DutyTimePolicy] = None) -> list[DutyIssue]:
    """
    Project one proposed booking against every rule, for one person.

    This is what a booking write and a classroom assignment are checked
    against; a ``blocked`` issue means the policy hard-blocks.
    """
    hours = round(max(0.0, (end - start).total_seconds() / 3600.0), 2)
    windows = limit_windows(
        user, on_day=timezone.localdate(start), exclude_pk=exclude_pk,
        candidate=hours, policy=policy,
    )
    return issues_for_windows(windows, user)


def duty_issues_for(users: Iterable[Any], *, start: datetime.datetime,
                    end: datetime.datetime, exclude_pk: Optional[int] = None,
                    policy: Optional[DutyTimePolicy] = None) -> list[DutyIssue]:
    """The same projection for several people (a booking has participants)."""
    issues: list[DutyIssue] = []
    for user in {u for u in users if u is not None and getattr(u, "id", None)}:
        issues.extend(duty_issues(
            user, start=start, end=end, exclude_pk=exclude_pk, policy=policy,
        ))
    return issues


def duty_status(user: Any, on_day: Optional[datetime.date] = None) -> dict:
    """
    Where this person stands today: policy, every window, every issue.

    The payload behind ``GET /aviation/duty-status/`` and the duty block of
    the instructor workload. It carries **structured** issues only — there
    is no second, prose-only representation to drift out of step.
    """
    day = on_day or timezone.localdate()
    policy = active_policy()
    windows = limit_windows(user, on_day=day, policy=policy)
    return {
        "user_id": getattr(user, "id", None),
        "date": day.isoformat(),
        "enforced": policy is not None,
        "policy": policy_snapshot(policy),
        "windows": [window.as_dict() for window in windows],
        "issues": [issue.as_dict() for issue in issues_for_windows(windows, user)],
        "consecutive_days": (
            int(windows[-1].used) if windows
            else consecutive_active_days(user, day)
        ),
    }