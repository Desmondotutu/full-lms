"""
The duty ledger as one query service (Phase 3 consolidation).

Until this module existed, the same three numbers — daily hours, weekly
hours, consecutive days — were computed in three places and rendered in
two shapes:

* ``scheduling.check_duty`` (structured issues, for a booking write);
* ``scheduling.duty_report`` (windows *plus* prose strings, for a panel);
* ``operations.services.instructors._warnings_from_windows`` (structured
  again, rebuilt by parsing the first one's windows).

So the tests here are mostly about **one answer**: that a booking refusal, a
duty panel and an instructor workload cannot disagree. The tests that
matter most are the two at the bottom — they compare surfaces that used to
be allowed to drift.

The file owns the schedule and the policy, like its Sprint 10 sibling: the
duty ledger is tenant-wide by design, so a leftover row from the seeded
demo tenant would silently satisfy an assertion.
"""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from aviation.services import limits
from aviation.services.limits import (
    LimitWindow,
    duty_issues,
    duty_status,
    limit_windows,
)

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def empty_ledger(db):
    """This file owns the schedule and the policy."""
    from aviation.models import DutyTimePolicy, FlightLogEntry, ResourceBooking

    ResourceBooking.objects.all().delete()
    FlightLogEntry.objects.all().delete()
    DutyTimePolicy.objects.all().delete()


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Limits Academy {uuid.uuid4().hex[:6]}",
        short_name=f"LIM{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def pilot(db):
    from tests.aviation.test_training_programs import _user

    return _user("limitpilot", "student")


@pytest.fixture
def aircraft(institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="C172",
        manufacturer="Cessna",
    )


@pytest.fixture
def policy(institution):
    return _make_policy(institution)


def _make_policy(institution, **overrides):
    from aviation.models import DutyTimePolicy

    fields = {
        "institution": institution,
        "name": "EASA training base",
        "authority": "easa",
        "max_flight_hours_day": Decimal("8.00"),
        "max_flight_hours_week": Decimal("35.00"),
        "max_consecutive_days": 6,
        "warn_at_percent": 80,
        "hard_block": True,
    }
    fields.update(overrides)
    return DutyTimePolicy.objects.create(**fields)


def _log(*, student=None, aircraft=None, minutes=60, kind="flight", day_offset=0):
    from aviation.models import FlightLogEntry

    return FlightLogEntry.objects.create(
        student=student,
        aircraft_type=aircraft,
        kind=kind,
        duration_minutes=minutes,
        date=timezone.localdate() + datetime.timedelta(days=day_offset),
    )


def _window(windows, name):
    return next(w for w in windows if w.name == name)


# ---------------------------------------------------------------------------
# The windows
# ---------------------------------------------------------------------------


class TestLimitWindows:
    def test_every_rule_is_answered(self, pilot, policy, aircraft):
        windows = limit_windows(pilot)
        assert [w.name for w in windows] == ["day", "week", "consecutive_days"]
        assert {w.unit for w in windows} == {"hours", "days"}
        assert _window(windows, "day").limit == 8.0
        assert _window(windows, "week").limit == 35.0
        assert _window(windows, "consecutive_days").limit == 6.0

    def test_logged_and_booked_hours_are_both_duty(self, pilot, policy, institution, aircraft):
        """A booked-but-not-flown hour counts now; its log copy does not."""
        from aviation.models import ResourceBooking

        start = timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate(),
                datetime.time(9),
            )
        )
        ResourceBooking.objects.create(
            institution=institution,
            booking_type="flight",
            aircraft_type=aircraft,
            student=pilot,
            start_at=start,
            end_at=start + datetime.timedelta(hours=2),
            status="scheduled",
        )
        _log(student=pilot, aircraft=aircraft, minutes=180)  # 3h flown

        day = _window(limit_windows(pilot), "day")
        assert day.used == 5.0, "2h booked + 3h logged"
        assert day.projected == 5.0, "a standing report projects nothing"

    def test_a_candidate_booking_is_projected(self, pilot, policy, aircraft):
        _log(student=pilot, aircraft=aircraft, minutes=420)  # 7h of 8h
        timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate(),
                datetime.time(14),
            )
        )
        standing = _window(limit_windows(pilot), "day")
        projected = _window(
            limit_windows(pilot, candidate=2.0),
            "day",
        )
        assert standing.used == projected.used == 7.0
        assert standing.projected == 7.0
        assert projected.projected == 9.0

    def test_the_week_window_spans_monday_to_sunday(self, pilot, policy):
        monday, sunday = limits.week_bounds(timezone.localdate())
        assert monday.weekday() == 0 and sunday.weekday() == 6
        week = _window(limit_windows(pilot), "week")
        assert week.start_date == monday and week.end_date == sunday

    def test_no_policy_means_no_windows(self, pilot):
        assert limit_windows(pilot) == []


class TestSeverity:
    """One place decides the verdict, so the code cannot depend on the caller."""

    def _window(self, **overrides):
        base = dict(
            name="day",
            unit="hours",
            used=7.0,
            limit=8.0,
            warn_at_percent=80.0,
            hard_block=True,
        )
        base.update(overrides)
        return LimitWindow(**base)

    def test_healthy_below_the_threshold(self):
        window = self._window(used=5.0, candidate=1.0)
        assert window.severity is None
        assert window.issue(None) is None
        assert window.breached is False and window.warned is False

    def test_approaching_the_threshold_warns(self):
        window = self._window(used=7.0)
        assert window.severity == "warning"
        assert window.code == "duty_day_warn"

    def test_a_breach_blocks_when_the_policy_hard_blocks(self, aircraft):
        window = self._window(used=9.0)
        assert window.severity == "blocked"
        assert window.code == "duty_day"

    def test_a_breach_warns_but_stays_a_breach_under_a_soft_policy(self, aircraft):
        window = self._window(used=9.0, hard_block=False)
        assert window.severity == "warning"
        # The code names the *rule*, so "the limit was exceeded" survives the
        # policy's decision not to block on it.
        assert window.code == "duty_day"
        assert window.breached is True

    def test_the_percentage_is_the_used_ratio(self, aircraft):
        assert self._window(used=4.0).percent == 50.0
        assert self._window(used=0.0).percent == 0.0
        assert self._window(limit=0.0, used=3.0).percent == 0.0


# ---------------------------------------------------------------------------
# The two questions
# ---------------------------------------------------------------------------


class TestProjection:
    def test_a_breach_is_blocked_with_the_limit_named(self, pilot, policy, aircraft):
        _log(student=pilot, aircraft=aircraft, minutes=420)  # 7h, +2h proposed = 9 of 8
        start = timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate(),
                datetime.time(14),
            )
        )
        issues = duty_issues(
            pilot,
            start=start,
            end=start + datetime.timedelta(hours=2),
        )
        day = next(i for i in issues if i.window == "day")
        assert day.severity == "blocked"
        assert day.code == "duty_day"
        assert day.used_hours == 7.0 and day.projected_hours == 9.0
        assert "daily limit" in day.message

    def test_a_candidate_makes_its_own_day_count_towards_the_streak(
        self,
        pilot,
        institution,
        aircraft,
    ):
        _make_policy(institution, max_consecutive_days=2, warn_at_percent=100)
        _log(student=pilot, aircraft=aircraft, minutes=30, day_offset=-1)
        start = timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate(),
                datetime.time(9),
            )
        )
        issues = duty_issues(
            pilot,
            start=start,
            end=start + datetime.timedelta(hours=1),
        )
        streak = next(i for i in issues if i.window == "consecutive_days")
        assert streak.used_hours == 2.0
        assert "consecutive days" in streak.message
        # A streak is measured *through today*, so with nothing logged today
        # the standing streak is 0 — while the candidate booking would make
        # today the second day of one.
        standing = _window(limit_windows(pilot), "consecutive_days")
        assert standing.used == 0.0

    def test_healthy_people_get_nothing(self, pilot, policy, aircraft):
        start = timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate(),
                datetime.time(9),
            )
        )
        assert duty_issues(pilot, start=start, end=start) == []

    def test_no_policy_means_nothing_to_enforce(self, pilot, aircraft):
        start = timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate(),
                datetime.time(9),
            )
        )
        assert (
            duty_issues(
                pilot,
                start=start,
                end=start + datetime.timedelta(hours=9),
            )
            == []
        )


class TestStatus:
    def test_the_status_carries_structured_issues_only(self, pilot, policy, aircraft):
        _log(student=pilot, aircraft=aircraft, minutes=420)  # 7 of 8h — over the 80% threshold
        status = duty_status(pilot)
        assert status["enforced"] is True
        assert "warnings" not in status, "the prose-only shape is retired"
        day = next(i for i in status["issues"] if i["window"] == "day")
        assert day["severity"] == "warning"
        assert day["unit"] == "hours"
        assert day["message"]

    def test_a_healthy_person_has_no_issues(self, pilot, policy, aircraft):
        status = duty_status(pilot)
        assert status["issues"] == []
        assert len(status["windows"]) == 3
        assert status["consecutive_days"] == 0

    def test_without_a_policy_the_status_says_so(self, pilot, aircraft):
        status = duty_status(pilot)
        assert status["enforced"] is False
        assert status["policy"] is None
        assert status["windows"] == [] and status["issues"] == []

    def test_the_window_dict_is_self_describing(self, pilot, policy, aircraft):
        _log(student=pilot, aircraft=aircraft, minutes=420)
        windows = {w["name"]: w for w in duty_status(pilot)["windows"]}
        assert windows["day"]["severity"] == "warning"
        assert windows["day"]["code"] == "duty_day_warn"
        assert windows["day"]["used"] == 7.0 == windows["day"]["used_hours"]
        assert windows["consecutive_days"]["unit"] == "days"
        assert windows["consecutive_days"]["days"] == 1


# ---------------------------------------------------------------------------
# One answer, several surfaces — the point of the consolidation
# ---------------------------------------------------------------------------


class TestSingleSourceOfTruth:
    def test_the_booking_gate_delegates_to_the_service(self, pilot, policy, aircraft):
        from aviation.services.scheduling import check_duty

        _log(student=pilot, aircraft=aircraft, minutes=420)
        start = timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate(),
                datetime.time(14),
            )
        )
        end = start + datetime.timedelta(hours=2)
        through_gate = check_duty([pilot], start=start, end=end)
        direct = duty_issues(pilot, start=start, end=end)
        assert [i.as_dict() for i in through_gate] == [i.as_dict() for i in direct]

    def test_the_workload_reads_the_ledger_rather_than_reparsing_it(
        self,
        pilot,
        policy,
        aircraft,
    ):
        """
        The bug this consolidation exists to prevent.

        The workload used to read the duty panel's *windows* and rebuild
        warnings from them with its own prose, so the two pages could
        describe the same breach differently. Now ``duty_warnings`` is the
        ledger's own issue list — the same objects, the same codes, the
        same sentences.
        """
        from operations.services.instructors import workload

        _log(student=pilot, aircraft=aircraft, minutes=420)  # 7 of 8h — over the threshold
        status = duty_status(pilot)
        report = workload(pilot)

        assert report["duty_warnings"] == status["issues"]
        assert report["duty"]["issues"] == status["issues"]
        assert "warnings" not in report["duty"]

    def test_the_workload_projection_is_not_the_standing(self, pilot, policy, aircraft):
        """
        A workload is a *standing*, not a candidate booking.

        Passing a whole week to the projection helper used to ask "what if
        this week were one 168-hour flight", which produced a spectacular
        and meaningless number in the UI. ``duty_warnings_for`` is still a
        candidate projection — it is correct for an assignment — so the
        guarantee belongs to the workload payload: nothing in it may carry
        a projection, so every number equals what has been used.
        """
        from operations.services.instructors import workload

        _log(student=pilot, aircraft=aircraft, minutes=420)  # 7 of 8h
        warnings = workload(pilot)["duty_warnings"]
        assert warnings, "a week at 87.5% of the daily limit must say so"
        for issue in warnings:
            assert issue["projected_hours"] == issue["used_hours"]
            assert (
                issue["projected_hours"] <= 8.0
            ), "a week of teaching must not be projected as one booking"
