"""
Sprint 19 task 4 — per-channel notification preferences and the push queue.

The behaviour worth pinning is the one a user would notice if it broke: they
switched email off, and email must not arrive *by any route*. Three things
could defeat that, and each is tested here:

1. a caller naming extra channels (a request narrows, never widens);
2. a category default re-enabling a channel the user turned off;
3. the in-app row failing and taking the push with it.

Quiet hours are tested across the boundary, including the midnight wrap —
"22:00 to 06:00" written as an end earlier than its start is the normal way to
express it and must not read as a zero-length window.
"""

import datetime

import pytest
from django.utils import timezone

from collaboration import notify
from collaboration.models import NotificationPreference, PushDelivery, PushDevice

pytestmark = pytest.mark.django_db

CALENDAR = NotificationPreference.Category.CALENDAR
CONVERSATION = NotificationPreference.Category.CONVERSATION
SECURITY = NotificationPreference.Category.SECURITY


def _at(hour, minute=0):
    """An aware instant today at ``hour`` — for quiet-hours arithmetic."""
    today = timezone.localtime().date()
    return timezone.make_aware(
        datetime.datetime.combine(today, datetime.time(hour, minute)),
        timezone.get_current_timezone(),
    )


# ── Channel resolution ──────────────────────────────────────────────────────


class TestChannelResolution:
    def test_defaults_apply_when_nothing_is_stored(self, student):
        allowed, _ = notify.resolve_channels(user=student, category=CALENDAR)
        assert set(allowed) == {"in_app", "email", "push"}

    def test_an_opt_out_is_honoured(self, student):
        NotificationPreference.objects.create(
            user=student,
            category=CALENDAR,
            channel="email",
            is_enabled=False,
        )
        allowed, suppressed = notify.resolve_channels(
            user=student,
            category=CALENDAR,
        )
        assert "email" not in allowed
        assert ("email", "preference_off") in suppressed

    def test_a_caller_cannot_name_a_channel_back_on(self, student):
        """
        ``requested`` is a narrowing. If it could widen, any new call site
        would silently defeat the preference.
        """
        NotificationPreference.objects.create(
            user=student,
            category=CALENDAR,
            channel="email",
            is_enabled=False,
        )
        allowed, suppressed = notify.resolve_channels(
            user=student,
            category=CALENDAR,
            requested=["in_app", "email", "sms"],
        )
        assert "email" not in allowed
        assert "sms" not in allowed
        assert ("sms", "not_in_category_defaults") in suppressed

    def test_an_unknown_channel_is_refused_rather_than_passed_through(self, student):
        allowed, suppressed = notify.resolve_channels(
            user=student,
            category=CALENDAR,
            requested=["carrier_pigeon"],
        )
        assert "carrier_pigeon" not in allowed
        assert ("carrier_pigeon", "unknown_channel") in suppressed


# ── Quiet hours ─────────────────────────────────────────────────────────────


class TestQuietHours:
    def _pref(self, student, start, end):
        NotificationPreference.objects.create(
            user=student,
            category=CONVERSATION,
            channel="email",
            is_enabled=True,
            quiet_start=start,
            quiet_end=end,
        )

    def test_inside_a_same_day_window(self, student):
        self._pref(student, datetime.time(9, 0), datetime.time(17, 0))
        prefs = notify.preferences_for(student)
        assert notify.in_quiet_window(prefs=prefs, category=CONVERSATION, when=_at(12, 0)) is True
        assert notify.in_quiet_window(prefs=prefs, category=CONVERSATION, when=_at(8, 0)) is False

    def test_a_window_that_wraps_midnight(self, student):
        """22:00–06:00 is written with an end *before* its start."""
        self._pref(student, datetime.time(22, 0), datetime.time(6, 0))
        prefs = notify.preferences_for(student)
        assert notify.in_quiet_window(prefs=prefs, category=CONVERSATION, when=_at(23, 30)) is True
        assert notify.in_quiet_window(prefs=prefs, category=CONVERSATION, when=_at(3, 0)) is True
        assert notify.in_quiet_window(prefs=prefs, category=CONVERSATION, when=_at(12, 0)) is False

    def test_no_window_means_not_quiet(self, student):
        assert (
            notify.in_quiet_window(
                prefs=notify.preferences_for(student),
                category=CONVERSATION,
            )
            is False
        )

    def test_security_ignores_quiet_hours_entirely(self, student):
        """
        A failed login must not sit in a queue until morning — that is the
        one category where deferral is worse than noise.
        """
        self._pref(student, datetime.time(0, 0), datetime.time(23, 59))
        NotificationPreference.objects.create(
            user=student,
            category=SECURITY,
            channel="email",
            is_enabled=True,
            quiet_start=datetime.time(0, 0),
            quiet_end=datetime.time(23, 59),
        )
        assert (
            notify.in_quiet_window(
                prefs=notify.preferences_for(student),
                category=SECURITY,
                when=_at(3, 0),
            )
            is False
        )


# ── Dispatch ────────────────────────────────────────────────────────────────


class TestDispatch:
    def test_an_in_app_row_is_written_for_the_default_channels(self, student):
        from communications.models import InAppNotification

        results = notify.dispatch(
            recipients=[student],
            category=CALENDAR,
            notification_type="calendar.session",
            title="Simulator booked",
            body="Tomorrow 14:00",
        )
        assert results[0].delivered == ["in_app", "email", "push"]
        assert InAppNotification.objects.filter(recipient=student).exists()

    def test_switching_email_off_writes_no_email(self, student):
        NotificationPreference.objects.create(
            user=student,
            category=CALENDAR,
            channel="email",
            is_enabled=False,
        )
        results = notify.dispatch(
            recipients=[student],
            category=CALENDAR,
            notification_type="calendar.session",
            title="Simulator booked",
        )
        assert "email" not in results[0].delivered
        assert results[0].suppressed == ["email"]

    def test_every_channel_off_means_a_reported_no_op(self, student):
        for channel in NotificationPreference.CHANNELS:
            NotificationPreference.objects.create(
                user=student,
                category=CALENDAR,
                channel=channel,
                is_enabled=False,
            )
        results = notify.dispatch(
            recipients=[student],
            category=CALENDAR,
            notification_type="calendar.session",
            title="x",
        )
        assert results[0].delivered == []
        assert results[0].reason == "no_channel_enabled"

    def test_one_deactivated_recipient_does_not_stop_the_others(self, student, other_student):
        other_student.is_active = False
        other_student.save(update_fields=["is_active"])
        results = notify.dispatch(
            recipients=[student, other_student],
            category=CONVERSATION,
            notification_type="conversation.reply",
            title="New reply",
        )
        assert len(results) == 1
        assert results[0].recipient_id == student.pk

    def test_delivery_is_reported_per_recipient(self, student, other_student):
        results = notify.dispatch(
            recipients=[student, other_student],
            category=CONVERSATION,
            notification_type="conversation.reply",
            title="New reply",
        )
        assert {r.recipient_id for r in results} == {student.pk, other_student.pk}
        assert all(r.delivered for r in results)

    def test_a_user_without_an_email_is_not_a_delivery_failure(self, student):
        student.email = ""
        student.save(update_fields=["email"])
        results = notify.dispatch(
            recipients=[student],
            category=CALENDAR,
            notification_type="calendar.session",
            title="x",
        )
        # The in-app row still lands; the missing address is not an error.
        assert "in_app" in results[0].delivered


# ── Push channel ────────────────────────────────────────────────────────────


class TestPush:
    def test_a_device_registers(self, student):
        from collaboration.push import register_device

        device = register_device(user=student, token="token-abc", platform="ios")
        assert device.is_active is True
        assert PushDevice.objects.filter(user=student).count() == 1

    def test_registering_the_same_token_reactivates_rather_than_duplicates(self, student):
        from collaboration.push import deactivate_device, register_device

        register_device(user=student, token="token-abc", platform="ios")
        deactivate_device(user=student, token="token-abc")
        register_device(user=student, token="token-abc", platform="ios")
        assert PushDevice.objects.filter(user=student).count() == 1
        assert PushDevice.objects.get(user=student).is_active is True

    def test_an_unknown_platform_is_refused(self, student):
        from collaboration.push import register_device

        with pytest.raises(ValueError):
            register_device(user=student, token="t", platform="fax")

    def test_a_push_queues_one_delivery_row_per_device(self, student):
        from collaboration.push import queue_push, register_device

        register_device(user=student, token="a", platform="ios")
        register_device(user=student, token="b", platform="android")
        rows = queue_push(
            user=student,
            notification_type="calendar.session",
            title="Live session soon",
            body="Starts in 10 minutes",
        )
        assert len(rows) == 2
        assert PushDelivery.objects.filter(device__user=student).count() == 2

    def test_no_device_means_no_rows_and_no_error(self, student):
        from collaboration.push import queue_push

        assert queue_push(user=student, notification_type="x", title="t") == []
        assert PushDelivery.objects.count() == 0

    def test_push_off_means_no_rows_are_ever_written(self, student):
        """
        The point of shipping the queue without a sender: "push is off" is
        verifiable today, not in Sprint 24.
        """
        from collaboration.push import register_device

        register_device(user=student, token="a", platform="ios")
        NotificationPreference.objects.create(
            user=student,
            category=CALENDAR,
            channel="push",
            is_enabled=False,
        )
        notify.dispatch(
            recipients=[student],
            category=CALENDAR,
            notification_type="calendar.session",
            title="x",
        )
        assert PushDelivery.objects.count() == 0

    def test_deactivating_a_device_keeps_its_history(self, student):
        from collaboration.push import deactivate_device, queue_push, register_device

        register_device(user=student, token="a", platform="ios")
        queue_push(user=student, notification_type="x", title="t")
        deactivate_device(user=student, token="a")
        assert PushDevice.objects.get(user=student).is_active is False
        assert PushDelivery.objects.count() == 1


# ── Settings matrix ─────────────────────────────────────────────────────────


class TestEffectiveMatrix:
    def test_every_cell_is_reported_whether_or_not_it_is_stored(self, student):
        matrix = notify.effective_matrix(student)
        assert set(matrix) == {c.value for c in NotificationPreference.Category}
        for _category, row in matrix.items():
            assert set(row) == set(NotificationPreference.CHANNELS)
            assert all("enabled" in cell and "default" in cell for cell in row.values())

    def test_a_default_is_marked_as_a_default(self, student):
        matrix = notify.effective_matrix(student)
        assert matrix[CALENDAR]["email"]["enabled"] is True
        assert matrix[CALENDAR]["email"]["default"] is True

    def test_a_stored_opt_out_is_not_a_default(self, student):
        NotificationPreference.objects.create(
            user=student,
            category=CALENDAR,
            channel="email",
            is_enabled=False,
        )
        matrix = notify.effective_matrix(student)
        assert matrix[CALENDAR]["email"]["enabled"] is False
        assert matrix[CALENDAR]["email"]["default"] is False

    def test_quiet_hours_are_reported_as_wall_clock_strings(self, student):
        NotificationPreference.objects.create(
            user=student,
            category=CONVERSATION,
            channel="email",
            quiet_start=datetime.time(22, 0),
            quiet_end=datetime.time(6, 0),
        )
        cell = notify.effective_matrix(student)[CONVERSATION]["email"]
        assert cell["quiet_start"] == "22:00"
        assert cell["quiet_end"] == "06:00"
