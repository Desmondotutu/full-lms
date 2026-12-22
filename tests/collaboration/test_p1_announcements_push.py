"""
P1 items 11–12 — announcement scheduling/email/notifications (F1) and the
Web Push sender (F5).

Pinned behaviour:
* a scheduled (future publish_at) announcement is invisible to students,
  visible to staff, and goes live + notifies exactly once when due
  (check-on-read promotion and the management command share the claim);
* publishing notifies enrolled students in-app, and by email only when
  send_email_copy was opted into;
* web-push deliveries are marked skipped with a reason when VAPID is
  unconfigured — never fake-sent — and sent via pywebpush when configured;
* subscription CRUD is per-user and mirrors a web PushDevice.
"""
import datetime
from unittest import mock

import pytest
from django.core import mail
from django.utils import timezone

pytestmark = pytest.mark.django_db

LOCMEM = "django.core.mail.backends.locmem.EmailBackend"
ENDPOINT = "https://push.example.com/sub/abc123"


def _announcement(instructor, offering, **kw):
    from academic.models import Announcement

    defaults = dict(
        tenant_wide=False, course_offering=offering, title="Exam moved",
        body="Room 2 instead.", author=instructor,
    )
    defaults.update(kw)
    return Announcement.objects.create(**defaults)


def _ids(resp):
    data = resp.data
    rows = data["results"] if isinstance(data, dict) else data
    return [row["id"] for row in rows]


def _in_app_count(user):
    from communications.models import InAppNotification

    return InAppNotification.objects.filter(
        recipient=user, notification_type="announcement").count()


# ── Item 11: scheduling visibility ──────────────────────────────────────

class TestSchedulingVisibility:
    def test_scheduled_hidden_from_student_visible_to_instructor(
            self, api_client, instructor, student, offering, enrolled):
        ann = _announcement(
            instructor, offering, is_published=True,
            publish_at=timezone.now() + datetime.timedelta(hours=2))
        student_ids = _ids(api_client(student).get("/api/announcements/"))
        instructor_ids = _ids(api_client(instructor).get("/api/announcements/"))
        assert ann.id not in student_ids
        assert ann.id in instructor_ids
        # Direct fetch is also closed to the student.
        assert api_client(student).get(
            f"/api/announcements/{ann.id}/").status_code == 404

    def test_due_scheduled_promotes_on_read_and_notifies_once(
            self, api_client, instructor, student, offering, enrolled):
        ann = _announcement(
            instructor, offering, is_published=True,
            publish_at=timezone.now() - datetime.timedelta(minutes=1))
        ids = _ids(api_client(student).get("/api/announcements/"))
        assert ann.id in ids
        ann.refresh_from_db()
        assert ann.published_at is not None
        assert ann.notifications_sent_at is not None
        assert _in_app_count(student) == 1
        # Second read does not re-notify.
        api_client(student).get("/api/announcements/")
        assert _in_app_count(student) == 1

    def test_publish_action_sets_publish_at_now_and_notifies(
            self, api_client, instructor, student, offering, enrolled):
        ann = _announcement(
            instructor, offering, is_published=True,
            publish_at=timezone.now() + datetime.timedelta(days=1))
        before = timezone.now()
        resp = api_client(instructor).post(
            f"/api/announcements/{ann.id}/publish/")
        assert resp.status_code == 200
        ann.refresh_from_db()
        assert before <= ann.publish_at <= timezone.now()
        assert _in_app_count(student) == 1

    def test_create_scheduled_via_api_does_not_notify_early(
            self, api_client, instructor, student, offering, enrolled):
        future = (timezone.now() + datetime.timedelta(hours=3)).isoformat()
        resp = api_client(instructor).post("/api/announcements/", {
            "title": "Later", "body": "Soon.", "tenant_wide": False,
            "course_offering": offering.id, "is_published": True,
            "publish_at": future,
        }, format="json")
        assert resp.status_code == 201, resp.data
        assert resp.data["publish_at"] is not None
        assert resp.data["notifications_sent_at"] is None
        assert _in_app_count(student) == 0


# ── Item 11: email copy opt-in ──────────────────────────────────────────

class TestEmailCopy:
    @pytest.fixture(autouse=True)
    def _locmem_email(self, settings):
        settings.EMAIL_BACKEND = LOCMEM

    def test_no_email_without_opt_in(
            self, api_client, instructor, student, offering, enrolled):
        ann = _announcement(instructor, offering, send_email_copy=False)
        api_client(instructor).post(f"/api/announcements/{ann.id}/publish/")
        assert _in_app_count(student) == 1
        assert len(mail.outbox) == 0

    def test_email_sent_with_opt_in(
            self, api_client, instructor, student, offering, enrolled):
        ann = _announcement(instructor, offering, send_email_copy=True)
        api_client(instructor).post(f"/api/announcements/{ann.id}/publish/")
        assert _in_app_count(student) == 1
        assert [m.to for m in mail.outbox] == [[student.email]]

    def test_unenrolled_student_not_notified(
            self, api_client, instructor, student, other_student,
            offering, enrolled):
        ann = _announcement(instructor, offering)
        api_client(instructor).post(f"/api/announcements/{ann.id}/publish/")
        assert _in_app_count(student) == 1
        assert _in_app_count(other_student) == 0


# ── Item 12: subscription CRUD ──────────────────────────────────────────

class TestSubscriptionCrud:
    def test_create_list_delete(self, api_client, student, enable_flags):
        from collaboration.models import PushDevice
        from communications.models import WebPushSubscription

        enable_flags(push=True)
        client = api_client(student)
        resp = client.post("/api/collaboration/push/subscriptions/", {
            "endpoint": ENDPOINT,
            "keys": {"p256dh": "p256-key", "auth": "auth-secret"},
        }, format="json")
        assert resp.status_code == 201, resp.data
        assert WebPushSubscription.objects.filter(user=student).count() == 1
        # Mirrored as a web PushDevice so the delivery queue covers it.
        assert PushDevice.objects.filter(
            user=student, platform="web", token=ENDPOINT,
            is_active=True).exists()

        listed = client.get("/api/collaboration/push/subscriptions/").data
        assert [row["endpoint"] for row in listed] == [ENDPOINT]

        resp = client.delete("/api/collaboration/push/subscriptions/",
                             {"endpoint": ENDPOINT}, format="json")
        assert resp.status_code == 204
        assert WebPushSubscription.objects.filter(user=student).count() == 0
        assert not PushDevice.objects.filter(
            user=student, token=ENDPOINT, is_active=True).exists()

    def test_subscription_is_per_user(
            self, api_client, student, other_student, enable_flags):
        enable_flags(push=True)
        api_client(student).post("/api/collaboration/push/subscriptions/", {
            "endpoint": ENDPOINT, "keys": {"p256dh": "k", "auth": "a"},
        }, format="json")
        assert api_client(other_student).get(
            "/api/collaboration/push/subscriptions/").data == []

    def test_vapid_key_endpoint_reports_unconfigured(
            self, api_client, student, enable_flags, monkeypatch):
        enable_flags(push=True)
        for var in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY",
                    "VAPID_CLAIMS_EMAIL"):
            monkeypatch.delenv(var, raising=False)
        resp = api_client(student).get(
            "/api/collaboration/push/vapid-public-key/")
        assert resp.status_code == 200
        assert resp.data == {"public_key": "", "configured": False}


# ── Item 12: sender ─────────────────────────────────────────────────────

def _queued_web_delivery(student):
    from collaboration.push import queue_push, register_web_subscription

    register_web_subscription(
        user=student, endpoint=ENDPOINT, p256dh="p256-key", auth="auth")
    rows = queue_push(user=student, notification_type="announcement",
                      title="Hi", body="Body", link_url="/announcements")
    assert len(rows) == 1
    return rows[0]


class TestPushSender:
    def test_skipped_with_reason_when_unconfigured(
            self, student, monkeypatch):
        from collaboration.models import PushDelivery
        from collaboration.push import drain_push_queue

        for var in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY",
                    "VAPID_CLAIMS_EMAIL"):
            monkeypatch.delenv(var, raising=False)
        delivery = _queued_web_delivery(student)
        result = drain_push_queue()
        assert result["skipped"] == 1 and result["sent"] == 0
        delivery.refresh_from_db()
        assert delivery.status == PushDelivery.Status.SKIPPED
        assert "VAPID" in delivery.error
        assert delivery.sent_at is None

    def test_sent_via_pywebpush_when_configured(
            self, student, monkeypatch):
        from collaboration.models import PushDelivery
        from collaboration.push import drain_push_queue

        monkeypatch.setenv("VAPID_PUBLIC_KEY", "pub-key")
        monkeypatch.setenv("VAPID_PRIVATE_KEY", "priv-key")
        monkeypatch.setenv("VAPID_CLAIMS_EMAIL", "ops@example.com")
        delivery = _queued_web_delivery(student)
        with mock.patch("pywebpush.webpush") as webpush:
            result = drain_push_queue()
        assert result["sent"] == 1
        delivery.refresh_from_db()
        assert delivery.status == PushDelivery.Status.SENT
        assert delivery.sent_at is not None
        kwargs = webpush.call_args.kwargs
        assert kwargs["subscription_info"]["endpoint"] == ENDPOINT
        assert kwargs["subscription_info"]["keys"] == {
            "p256dh": "p256-key", "auth": "auth"}
        assert kwargs["vapid_claims"] == {"sub": "mailto:ops@example.com"}

    def test_gone_subscription_deactivated(self, student, monkeypatch):
        from pywebpush import WebPushException

        from collaboration.models import PushDelivery, PushDevice
        from collaboration.push import drain_push_queue
        from communications.models import WebPushSubscription

        monkeypatch.setenv("VAPID_PUBLIC_KEY", "pub-key")
        monkeypatch.setenv("VAPID_PRIVATE_KEY", "priv-key")
        monkeypatch.setenv("VAPID_CLAIMS_EMAIL", "ops@example.com")
        delivery = _queued_web_delivery(student)
        gone = WebPushException("gone", response=mock.Mock(status_code=410))
        with mock.patch("pywebpush.webpush", side_effect=gone):
            result = drain_push_queue()
        assert result["failed"] == 1
        delivery.refresh_from_db()
        assert delivery.status == PushDelivery.Status.FAILED
        assert not WebPushSubscription.objects.get(
            endpoint=ENDPOINT).is_active
        assert not PushDevice.objects.get(token=ENDPOINT).is_active

    def test_non_web_delivery_left_queued(self, student, monkeypatch):
        from collaboration.models import PushDelivery
        from collaboration.push import drain_push_queue, queue_push, register_device

        monkeypatch.delenv("VAPID_PUBLIC_KEY", raising=False)
        register_device(user=student, token="ios-token", platform="ios")
        queue_push(user=student, notification_type="x", title="t")
        result = drain_push_queue()
        assert result["remaining_non_web"] == 1
        assert PushDelivery.objects.get().status == \
            PushDelivery.Status.QUEUED


class TestManagementCommands:
    def test_publish_due_command(self, instructor, student, offering,
                                 enrolled):
        from io import StringIO

        from django.core.management import call_command

        ann = _announcement(
            instructor, offering, is_published=True,
            publish_at=timezone.now() - datetime.timedelta(minutes=5))
        out = StringIO()
        call_command("publish_due_announcements", stdout=out)
        assert "Promoted 1" in out.getvalue()
        assert _in_app_count(student) == 1
        ann.refresh_from_db()
        assert ann.notifications_sent_at is not None

    def test_drain_push_queue_command(self, student, monkeypatch):
        from io import StringIO

        from django.core.management import call_command

        monkeypatch.delenv("VAPID_PUBLIC_KEY", raising=False)
        monkeypatch.delenv("VAPID_PRIVATE_KEY", raising=False)
        monkeypatch.delenv("VAPID_CLAIMS_EMAIL", raising=False)
        _queued_web_delivery(student)
        out = StringIO()
        call_command("drain_push_queue", stdout=out)
        assert "skipped=1" in out.getvalue()
