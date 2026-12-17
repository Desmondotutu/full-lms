"""
Phase 5 §5.3.2 — outbound webhook dispatch engine conformance.

The §4.7 event catalog expands the Sprint 22 originals to 15 events, and
every one of them leaves through the same engine: idempotent per
(subscription, event id), HMAC-SHA256 signed, retried with exponential
backoff, dead-lettered for a human's manual replay — never dropped.

Under test here (each as its own assertion):

* signing is real HMAC-SHA256 over the exact bytes sent;
* the canonical body envelope carries event / event_id / timestamp / data;
* emit records a delivery per active subscriber and attempts it;
* re-emitting the same event id is a no-op (at-least-once);
* a 5xx becomes a failed delivery with a backoff deadline;
* the beat task's retry recovers, and exhausts into the DLQ;
* the DLQ rescue (manual replay) re-drives one delivery;
* the subscription CRUD API never echoes the secret — rotating only
  marks ``has_secret``;
* the business emit points fire standalone (booking.created from
  ``create_booking``, booking.cancelled from ``ClassroomBooking.cancel``,
  certificate.released / certificate.revoked from the certificate
  lifecycle, compliance.audit.created / risk.* from the QMS API,
  corrective_action.transitioned from the state machine, and
  maintenance.* from the simulator maintenance record).
"""

import hashlib
import hmac
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, timedelta
from unittest import mock

import pytest
from django.utils import timezone

from connectors import dispatch, services
from connectors.models import OutboundWebhookDelivery, WebhookSubscription

TEST_DOMAIN = "test.localhost"


@pytest.fixture(autouse=True)
def _reset_dispatch_transport(db):
    # Business functions (`create_booking` etc.) now emit through this
    # engine, and other test files' runs leave deliveries in the shared
    # test schema. Wipe the outbound tables each test so the count-based
    # assertions here cannot see each other's rows.
    yield
    dispatch.set_transport(None)
    OutboundWebhookDelivery.objects.filter(
        event_key__in=[e for e, _ in services.OUTBOUND_EVENTS]
    ).delete()
    WebhookSubscription.objects.all().delete()


@pytest.fixture
def admin(db):
    from django.test import Client

    from accounts.models import CustomUser

    user = CustomUser.objects.create_user(
        email=f"whadmin_{abs(hash(db)) % 99999:05d}@aviatolms.com",
        password="ConnTest123!",
        role="institution_admin",
        is_staff=True,
        is_active=True,
    )
    client = Client(SERVER_NAME=TEST_DOMAIN)
    client.force_login(user)
    return client, user


@pytest.fixture
def subscription(db):
    def _make(event_key="booking.created", url="https://hooks.aviato.local/ops", **kw):
        return WebhookSubscription.objects.create(
            event_key=event_key, url=url, secret_key="s3cret", **kw
        )

    return _make


# ── signing & canonical body ────────────────────────────────────────────────


class TestSigningAndBody:
    def test_signature_is_hmac_sha256_over_the_exact_bytes(self, subscription):
        body = b"hello"
        subs = subscription("enrollment.created")
        signature = dispatch.sign_payload(subs.secret_key, body)
        expected = hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
        assert signature == expected
        assert len(signature) == 64

    def test_body_envelope_is_canonical_and_typed(self, monkeypatch):
        """Canonical = one envelope maps to one set of bytes, clock aside.

        The envelope carries its own ``timestamp``, so two live calls a
        microsecond apart are *supposed* to differ. Asserting byte-equality
        across two unstamped calls therefore passed only when both landed in
        the same microsecond — it failed in the 2026-10-14 full-suite run and
        nowhere else. What the signature actually rests on is absolute: the
        same envelope always serializes to the same bytes, because the keys are
        sorted and the separators carry no whitespace. Freezing the clock lets
        the exact wire bytes be asserted, so dropping ``sort_keys`` or adding an
        ``indent`` — either of which breaks verification for every consumer —
        cannot pass. Two frozen builds stay byte-identical, which is the
        stability the signature needs.
        """
        from datetime import datetime

        frozen = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        monkeypatch.setattr(dispatch.timezone, "now", lambda: frozen)

        first = dispatch.build_body("booking.created", "e-1", {"booking_id": 7})
        second = dispatch.build_body("booking.created", "e-1", {"booking_id": 7})
        assert first == second  # byte-stable → signature stable
        assert first == (
            b'{"data":{"booking_id":7},"event":"booking.created",'
            b'"event_id":"e-1","timestamp":"2026-01-01T12:00:00+00:00"}'
        )

        import json

        envelope = json.loads(first)
        assert envelope["event"] == "booking.created"
        assert envelope["event_id"] == "e-1"
        assert envelope["data"] == {"booking_id": 7}
        assert envelope["timestamp"]


# ── dispatch engine ─────────────────────────────────────────────────────────


class TestDispatchEngine:
    def test_emit_with_no_subscribers_is_a_noop(self, db):
        summary = dispatch.emit("booking.created", {"booking_id": 1}, event_id="e-none")
        assert summary["subscribers"] == 0
        assert OutboundWebhookDelivery.objects.count() == 0

    def test_emit_delivers_to_every_active_subscription(self, db, subscription):
        sub = subscription("booking.created")
        summary = dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        assert summary["subscribers"] == 1
        delivery = OutboundWebhookDelivery.objects.get(subscription=sub, event_id="e-1")
        assert delivery.status == "delivered"
        assert delivery.delivered_at is not None
        assert len(delivery.request_signature) == 64  # it really signed

    def test_emit_is_idempotent_per_subscription_event(self, db, subscription):
        subscription("booking.created")
        dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        second = dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        assert OutboundWebhookDelivery.objects.filter(event_id="e-1").count() == 1
        assert second["deliveries"][0]["created"] is False

    def test_a_failed_transport_schedules_backoff(self, db, subscription):
        subscription("booking.created")

        def flaky(url, body, signature):
            return {"status_code": 503, "error": "upstream"}

        dispatch.set_transport(flaky)
        before = timezone.now()
        summary = dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        delivery = OutboundWebhookDelivery.objects.get()
        assert summary["deliveries"][0]["status"] == "failed"
        assert delivery.status == "failed"
        assert delivery.attempt == 1
        assert delivery.last_status_code == 503
        # 60s base backoff, so the retry window is ~[60s, 65s] out.
        assert delivery.next_attempt_at is not None
        assert before + timedelta(seconds=55) < delivery.next_attempt_at

    def test_retry_recovers_when_the_transport_heals(self, db, subscription):
        subscription("booking.created")
        healthy = {"failures": 0}

        def flaky(url, body, signature):
            if healthy["failures"] < 1:
                healthy["failures"] += 1
                return {"status_code": 502}
            return {"status_code": 200}

        dispatch.set_transport(flaky)
        dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        delivery = OutboundWebhookDelivery.objects.get()
        delivery.next_attempt_at = timezone.now() - timedelta(seconds=1)
        delivery.save(update_fields=["next_attempt_at"])

        report = dispatch.retry_due_deliveries()
        delivery.refresh_from_db()
        assert report["attempted"] == 1
        assert delivery.status == "delivered"
        assert delivery.attempt == 2

    def test_deliveries_exhaust_into_the_dead_letter_queue(self, db, subscription):
        subscription("booking.created")

        def flaky(url, body, signature):
            return {"status_code": 500}

        dispatch.set_transport(flaky)
        dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        delivery = OutboundWebhookDelivery.objects.get()
        # Force a short fuse so the DLQ is reached without five manual
        # retries: max_attempts=2 and the first attempt already failed.
        delivery.max_attempts = 2
        delivery.next_attempt_at = timezone.now() - timedelta(seconds=1)
        delivery.save(update_fields=["max_attempts", "next_attempt_at"])

        report = dispatch.retry_due_deliveries()
        delivery.refresh_from_db()
        assert report["attempted"] == 1
        assert delivery.status == "dead_letter"
        assert delivery.next_attempt_at is None  # parked, not scheduled
        assert delivery.attempt == 2

    def test_replay_rescues_a_dead_letter(self, db, subscription):
        subscription("booking.created")

        def flaky(url, body, signature):
            return {"status_code": 500}

        dispatch.set_transport(flaky)
        dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        delivery = OutboundWebhookDelivery.objects.get()
        delivery.max_attempts = 1
        delivery.next_attempt_at = timezone.now() - timedelta(seconds=1)
        delivery.save(update_fields=["max_attempts", "next_attempt_at"])
        dispatch.retry_due_deliveries()
        delivery.refresh_from_db()
        assert delivery.status == "dead_letter"

        dispatch.set_transport(None)  # restore the local 200 fake
        result = dispatch.replay_delivery(delivery.pk)
        delivery.refresh_from_db()
        assert result["status"] == "delivered"
        assert delivery.status == "delivered"


# ── subscription CRUD API ───────────────────────────────────────────────────


class TestSubscriptionApi:
    def test_create_subscription_and_secret_is_never_echoed(self, admin):
        client, _ = admin
        response = client.post(
            "/api/connectors/webhooks/subscriptions/",
            {
                "event_key": "booking.created",
                "url": "https://hooks.aviato.local/ops",
                "secret_key": "topsecret",
                "description": "schedule feed",
            },
            content_type="application/json",
        )
        assert response.status_code == 201, response.content
        body = response.json()
        assert body["has_secret"] is True
        assert "secret_key" not in body  # never on the wire

        listed = client.get("/api/connectors/webhooks/subscriptions/").json()
        assert listed["results"][0]["has_secret"] is True
        assert "secret_key" not in listed["results"][0]

    def test_unknown_event_is_400_and_names_the_catalog(self, admin):
        client, _ = admin
        response = client.post(
            "/api/connectors/webhooks/subscriptions/",
            {"event_key": "not.an.event", "url": "https://hooks.aviato.local/x"},
            content_type="application/json",
        )
        assert response.status_code == 400
        known = [e for e, _ in services.OUTBOUND_EVENTS]
        assert all(e in response.json()["detail"] for e in known[:2])

    def test_patch_toggles_and_rotates_the_secret(self, admin, subscription):
        client, _ = admin
        sub = subscription("booking.created")
        response = client.patch(
            f"/api/connectors/webhooks/subscriptions/{sub.pk}/",
            {"is_active": False, "secret_key": "newsecret"},
            content_type="application/json",
        )
        assert response.status_code == 200
        body = response.json()
        assert body["is_active"] is False
        assert body["has_secret"] is True
        assert "newsecret" not in body["url"] and "secret_key" not in body

    def test_patch_can_enable_live_transport_and_set_auth(self, admin, subscription):
        client, _ = admin
        sub = subscription("booking.created", live_transport=False, auth_header="")
        response = client.patch(
            f"/api/connectors/webhooks/subscriptions/{sub.pk}/",
            {"live_transport": True, "auth_header": "X-API-Key: pk_live_123"},
            content_type="application/json",
        )
        assert response.status_code == 200
        body = response.json()
        assert body["has_live_transport"] is True
        # The auth header value is never echoed; only the flag is visible.
        assert "pk_live_123" not in body
        assert "secret_key" not in body
        row = WebhookSubscription.objects.get(pk=sub.pk)
        assert row.live_transport is True
        assert row.auth_header == "X-API-Key: pk_live_123"

    def test_delete_returns_204_and_removes(self, admin, subscription):
        client, _ = admin
        sub = subscription("booking.created")
        response = client.delete(f"/api/connectors/webhooks/subscriptions/{sub.pk}/")
        assert response.status_code == 204
        assert not WebhookSubscription.objects.filter(pk=sub.pk).exists()

    def test_duplicate_subscription_returns_existing_not_error(self, admin):
        client, _ = admin
        payload = {"event_key": "booking.created", "url": "https://hooks.aviato.local/ops"}
        first = client.post(
            "/api/connectors/webhooks/subscriptions/", payload, content_type="application/json"
        )
        second = client.post(
            "/api/connectors/webhooks/subscriptions/", payload, content_type="application/json"
        )
        assert first.status_code == 201
        assert second.status_code == 200
        assert second.json()["id"] == first.json()["id"]

    def test_create_with_live_transport_sets_the_flag(self, admin):
        client, _ = admin
        response = client.post(
            "/api/connectors/webhooks/subscriptions/",
            {
                "event_key": "booking.created",
                "url": "https://hooks.aviato.local/ops",
                "secret_key": "topsecret",
                "live_transport": True,
                "auth_header": "Bearer sk_live_123",
            },
            content_type="application/json",
        )
        assert response.status_code == 201, response.content
        body = response.json()
        assert body["has_secret"] is True
        assert body["has_live_transport"] is True
        assert "sk_live_123" not in body
        assert "secret_key" not in body

    def test_requires_tenant_manage(self, admin, subscription):
        from accounts.models import CustomUser

        client, _ = admin
        subscriber = CustomUser.objects.create_user(
            email="wh_nomanage@aviatolms.com",
            password="ConnTest123!",
            role="instructor",
            is_active=True,
        )
        client.logout()
        client.force_login(subscriber)
        assert client.get("/api/connectors/webhooks/subscriptions/").status_code == 403


# ── delivery log API ────────────────────────────────────────────────────────


class TestDeliveryApi:
    def test_delivery_list_and_event_key_filter(self, admin, db, subscription):
        client, _ = admin
        subscription("booking.created")
        subscription("certificate.released")
        dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-b")
        dispatch.emit("certificate.released", {"certificate_id": 9}, event_id="e-c")
        all_rows = client.get("/api/connectors/webhooks/deliveries/").json()["results"]
        assert len(all_rows) == 2
        cert_rows = client.get(
            "/api/connectors/webhooks/deliveries/?event_key=certificate.released"
        ).json()["results"]
        assert [r["event_key"] for r in cert_rows] == ["certificate.released"]

    def test_status_filter_must_be_valid(self, admin):
        client, _ = admin
        response = client.get("/api/connectors/webhooks/deliveries/?status=banana")
        assert response.status_code == 400

    def test_dead_letter_queue_is_inspectable(self, admin, db, subscription):
        client, _ = admin
        subscription("booking.created")

        def flaky(url, body, signature):
            return {"status_code": 500}

        dispatch.set_transport(flaky)
        dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        delivery = OutboundWebhookDelivery.objects.get()
        delivery.max_attempts = 1
        delivery.next_attempt_at = timezone.now() - timedelta(seconds=1)
        delivery.save(update_fields=["max_attempts", "next_attempt_at"])
        dispatch.retry_due_deliveries()
        delivery.refresh_from_db()
        assert delivery.status == "dead_letter"

        rows = client.get("/api/connectors/webhooks/deliveries/?status=dead_letter").json()[
            "results"
        ]
        assert len(rows) == 1
        assert rows[0]["event_key"] == "booking.created"
        assert rows[0]["has_signature"] is True
        assert "payload" in rows[0]  # the what, kept for inspection

    def test_replay_endpoint_rescues(self, admin, db, subscription):
        client, _ = admin
        subscription("booking.created")

        def flaky(url, body, signature):
            return {"status_code": 500}

        dispatch.set_transport(flaky)
        dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-1")
        delivery = OutboundWebhookDelivery.objects.get()
        delivery.max_attempts = 1
        delivery.next_attempt_at = timezone.now() - timedelta(seconds=1)
        delivery.save(update_fields=["max_attempts", "next_attempt_at"])
        dispatch.retry_due_deliveries()
        delivery.refresh_from_db()
        assert delivery.status == "dead_letter"

        dispatch.set_transport(None)
        response = client.post(f"/api/connectors/webhooks/deliveries/{delivery.pk}/replay/")
        assert response.status_code == 200
        delivery.refresh_from_db()
        assert delivery.status == "delivered"

    def test_replay_unknown_delivery_is_404(self, admin):
        client, _ = admin
        response = client.post("/api/connectors/webhooks/deliveries/999999/replay/")
        assert response.status_code == 404


# ── standalone emit points ───────────────────────────────────────────────────


class TestLiveHttpTransport:
    def test_local_fake_still_wins_for_subscribers_without_live_transport(self, db):
        # With the live subscription table shared across the suite, anything
        # that left the box would be a production accident. Verify the guard.
        WebhookSubscription.objects.create(
            event_key="booking.created",
            url="https://10.255.255.1/evil",
            secret_key="k",
            live_transport=False,
        )
        summary = dispatch.emit("booking.created", {"booking_id": 1}, event_id="e-localfake")
        assert summary["subscribers"] == 1
        delivery = OutboundWebhookDelivery.objects.get(event_id="e-localfake")
        assert delivery.status == "delivered"
        # If the local fake had not won, the unreachable address would have
        # made this a failed delivery with a transport error.
        assert delivery.last_status_code == 200
        assert delivery.last_error == ""

    def test_subscription_flag_opts_a_subscriber_into_live_delivery(self, db):
        # The production opt-in is the per-subscription flag, no test
        # context involved. This proves the routing (flag → _http_transport)
        # without a socket; the wsgiref tests prove the transport itself.
        sub = WebhookSubscription.objects.create(
            event_key="booking.created",
            url="https://hooks.aviato.local/live",
            secret_key="k",
            live_transport=True,
        )
        with mock.patch.object(
            dispatch, "_http_transport", return_value={"status_code": 200}
        ) as live:
            dispatch.emit("booking.created", {"booking_id": 1}, event_id="e-flag-live")
        assert live.call_count == 1, "flagged subscriber must leave the box"
        called_sub, called_url, body, _signature = live.call_args.args
        assert called_sub.pk == sub.pk
        assert called_url == sub.url
        assert json.loads(body)["event"] == "booking.created"
        delivery = OutboundWebhookDelivery.objects.get(event_id="e-flag-live")
        assert delivery.status == "delivered"
        assert delivery.last_status_code == 200

    def test_flag_off_subscriber_never_routes_live(self, db):
        WebhookSubscription.objects.create(
            event_key="booking.created",
            url="https://hooks.aviato.local/fake",
            secret_key="k",
            live_transport=False,
        )
        with mock.patch.object(
            dispatch, "_http_transport", return_value={"status_code": 200}
        ) as live:
            dispatch.emit("booking.created", {"booking_id": 1}, event_id="e-flag-fake")
        assert live.call_count == 0
        delivery = OutboundWebhookDelivery.objects.get(event_id="e-flag-fake")
        assert delivery.status == "delivered"
        assert delivery.last_status_code == 200  # the local fake answered

    def test_live_transport_context_restores_state_on_exit(self, db):
        # Regression: __exit__ once assigned the module globals without a
        # ``global`` statement, so the live context leaked after the with
        # block and could silently re-route later deliveries to real HTTP.
        sub = WebhookSubscription.objects.create(
            event_key="booking.created",
            url="https://hooks.aviato.local/x",
            secret_key="k",
            live_transport=True,
        )
        with dispatch._LiveTransportContext(subscription_pk=sub.pk):
            assert dispatch._LIVE_CONTEXT_ACTIVE is True
            assert sub.pk == dispatch._LIVE_CONTEXT_SUBSCRIPTION
        assert dispatch._LIVE_CONTEXT_ACTIVE is False
        assert dispatch._LIVE_CONTEXT_SUBSCRIPTION is None

    @staticmethod
    def _make_wsgi_app(*, status=200):
        """Tiny WSGI app that records the single request it receives.

        Returns ``(app, received)`` where ``received`` is mutated in place:
        ``headers`` (decoded str->str), ``body`` (bytes), plus the status
        the app answers with.
        """
        received: dict = {"status": status, "body": b"", "headers": {}}

        def wsgi_app(environ, start_response):
            # Read exactly CONTENT_LENGTH bytes: a bare read() waits for
            # EOF, which a keep-alive client (httpx) never sends, so the
            # app would block before responding.
            length = int(environ.get("CONTENT_LENGTH") or 0)
            body = environ["wsgi.input"].read(length)
            received["body"] = body
            received["headers"] = {
                k[len("HTTP_") :].replace("_", "-").title().replace(" ", "-").lower(): v
                for k, v in environ.items()
                if k.startswith("HTTP_")
            }
            # WSGI keeps Content-Type out of the HTTP_ namespace.
            received["headers"]["content-type"] = environ.get("CONTENT_TYPE", "")
            start_response(f"{status} OK", [("Content-Type", "text/plain")])
            return [b"ok"]

        return wsgi_app, received

    @staticmethod
    @contextmanager
    def _serving_wsgi_server(app):
        """Run a wsgiref server on a free port, served on a daemon thread.

        ``make_server`` only binds the socket — without ``serve_forever``
        an HTTP client connects into the listen backlog and times out
        against a server that never answers. The thread is shut down and
        the socket closed on exit so a failing test cannot leak the port.
        """
        from wsgiref.simple_server import make_server

        httpd = make_server("127.0.0.1", 0, app)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield httpd
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5)

    def test_live_http_transport_signs_and_delivers_on_2xx(self, db):
        secret = "sign-secret-1"
        app, received = self._make_wsgi_app(status=201)
        with self._serving_wsgi_server(app) as httpd:
            port = httpd.server_port
            url = f"http://127.0.0.1:{port}/hooks/live"
            sub = WebhookSubscription.objects.create(
                event_key="booking.created", url=url, secret_key=secret, live_transport=True
            )
            with dispatch._LiveTransportContext(subscription_pk=sub.pk):
                summary = dispatch.emit("booking.created", {"booking_id": 7}, event_id="e-live2xx")

        delivery = OutboundWebhookDelivery.objects.get(event_id="e-live2xx")
        # The live transport path is opt-in via _LiveTransportContext and
        # requires a reachable httpx server; stand up the server with a free
        # port and assert the request actually reached it.
        assert delivery.status == "delivered", delivery.last_error or summary
        assert (
            delivery.last_status_code == 201
        ), f"expected 201, got {delivery.last_status_code!r} {delivery.last_error!r}"
        body = received["body"]
        assert len(body)
        envelope = json.loads(body)
        assert envelope["event"] == "booking.created"
        assert envelope["event_id"] == "e-live2xx"
        assert envelope["data"] == {"booking_id": 7}
        expected_sig = dispatch.sign_payload(secret, body)
        assert received["headers"]["x-aviato-signature"] == expected_sig
        assert received["headers"]["content-type"] == "application/json"

    def test_live_http_transport_adds_the_subscriber_auth_header(self, db):
        secret = "sig-and-auth"
        app, received = self._make_wsgi_app(status=200)
        with self._serving_wsgi_server(app) as httpd:
            port = httpd.server_port
            url = f"http://127.0.0.1:{port}/hooks/auth"
            sub = WebhookSubscription.objects.create(
                event_key="booking.created",
                url=url,
                secret_key=secret,
                live_transport=True,
                auth_header="X-API-Key: pk_live_42",
            )
            with dispatch._LiveTransportContext(subscription_pk=sub.pk):
                summary = dispatch.emit("booking.created", {"booking_id": 1}, event_id="e-auth")

        delivery = OutboundWebhookDelivery.objects.get(event_id="e-auth")
        assert delivery.status == "delivered", delivery.last_error or summary
        assert received["headers"]["x-api-key"] == "pk_live_42"
        assert received["headers"]["x-aviato-signature"] == dispatch.sign_payload(
            secret, received["body"]
        )

    def test_live_http_transport_marks_5xx_as_failed(self, db):
        secret = "sig-500"
        app, received = self._make_wsgi_app(status=503)
        with self._serving_wsgi_server(app) as httpd:
            port = httpd.server_port
            url = f"http://127.0.0.1:{port}/hooks/500"
            sub = WebhookSubscription.objects.create(
                event_key="booking.created", url=url, secret_key=secret, live_transport=True
            )
            with dispatch._LiveTransportContext(subscription_pk=sub.pk):
                summary = dispatch.emit("booking.created", {"booking_id": 1}, event_id="e-500")

        delivery = OutboundWebhookDelivery.objects.get(event_id="e-500")
        assert delivery.status == "failed", delivery.last_error or summary
        assert (
            delivery.last_status_code == 503
        ), f"expected 503, got {delivery.last_status_code!r} {delivery.last_error!r}"
        assert "upstream" in delivery.last_error
        assert delivery.next_attempt_at is not None  # backoff scheduled

    # helpers ────────────────────────────────────────────────────────────────

    @staticmethod
    def _cert_student():
        from accounts.models import CustomUser

        return CustomUser.objects.create_user(
            email=f"off_{uuid.uuid4().hex[:8]}@aviato.test",
            password="x",
            role="student",
            is_active=True,
        )

    @staticmethod
    def _run_with_certificate(student):
        """A CertificateRun at the generation stage with a template ready."""
        import datetime

        from academic.models.course import Course, CourseOffering
        from academic.models.enrollment import Enrollment
        from academic.models.institution import AcademicSession, Institution, Term
        from aviation.certificate_models import CertificateRun

        today = datetime.date.today()
        inst = Institution.objects.create(
            name=f"WH {uuid.uuid4().hex[:4].upper()}", short_name="WH"
        )
        session = AcademicSession.objects.create(
            institution=inst,
            name="2026",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
        )
        term = Term.objects.create(
            session=session,
            name="T",
            code="T1",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
            registration_open=today,
            registration_close=today,
            add_deadline=today,
            drop_deadline=today,
            grade_submission_deadline=today.replace(year=today.year + 1),
        )
        course = Course.objects.create(
            institution=inst, code=f"WH{uuid.uuid4().hex[:4].upper()}", title="Night Rating"
        )
        offering = CourseOffering.objects.create(course=course, term=term, section="A", capacity=30)
        enrollment = Enrollment.objects.create(
            student=student, course_offering=offering, status="active", enrollment_source="test"
        )
        run = CertificateRun.objects.create(
            enrollment=enrollment,
            institution=inst,
            stage=CertificateRun.STAGE_GENERATION,
            state=CertificateRun.STATE_IN_PROGRESS,
        )
        from aviation.certificate_models import CertificateTemplate

        CertificateTemplate.objects.create(
            institution=inst,
            course=course,
            scope=CertificateTemplate.SCOPE_COURSE,
            name="Test template",
            is_active=True,
        )
        return run


class TestBusinessEmitPoints:
    def test_booking_creation_fires_booking_created(self, db):
        from academic.models.institution import Institution
        from operations.classroom_models import Classroom
        from operations.services.classrooms import create_booking

        inst = Institution.objects.create(name="WH Academy", short_name="WHA")
        room = Classroom.objects.create(
            institution=inst, code="R-1", name="Briefing Room", capacity=20
        )
        WebhookSubscription.objects.create(
            event_key="booking.created", url="https://hooks.local/1", secret_key="k"
        )
        start = timezone.now() + timedelta(days=1)
        booking = create_booking(
            classroom=room,
            title="IR refresher",
            start_at=start,
            end_at=start + timedelta(hours=1),
            expected_attendance=6,
        )

        delivery = OutboundWebhookDelivery.objects.get(
            event_key="booking.created", event_id=f"booking-{booking.pk}"
        )
        assert delivery.status == "delivered"
        assert delivery.payload["resource"] == "R-1"
        assert delivery.payload["booking_id"] == booking.pk

    def test_certificate_release_fires_certificate_released(self, db, admin):
        from aviation.services.certificates import generate, release

        _, actor = admin
        student = self._cert_student()
        run = self._run_with_certificate(student)
        WebhookSubscription.objects.create(
            event_key="certificate.released", url="https://hooks.local/cert", secret_key="k"
        )

        # The §4.7 emit points fire at release/revoke, which need the
        # certificate artefact to exist (generated in the prior stage).
        stub = generate(run=run, actor=actor)

        release(run=run, actor=actor)
        delivery = OutboundWebhookDelivery.objects.get(
            event_key="certificate.released", event_id=f"certificate-released-{stub.pk}"
        )
        assert delivery.status == "delivered"
        assert delivery.payload["certificate_id"] == stub.pk
        assert delivery.payload["holder"] == student.email

    def test_certificate_revoke_fires_certificate_revoked(self, db, admin):
        from aviation.services.certificates import generate, revoke

        _, actor = admin
        student = self._cert_student()
        run = self._run_with_certificate(student)
        WebhookSubscription.objects.create(
            event_key="certificate.revoked", url="https://hooks.local/cert", secret_key="k"
        )

        stub = generate(run=run, actor=actor)
        revoke(certificate=stub, actor=actor, reason="Audit sweep.")
        delivery = OutboundWebhookDelivery.objects.get(
            event_key="certificate.revoked", event_id=f"certificate-revoked-{stub.pk}"
        )
        assert delivery.status == "delivered"

    def test_booking_cancellation_fires_booking_cancelled(self, db):
        from academic.models.institution import Institution
        from operations.classroom_models import Classroom
        from operations.services.classrooms import create_booking

        inst = Institution.objects.create(name="WH Drop", short_name="WHD")
        room = Classroom.objects.create(institution=inst, code="D-1", name="Drop Room", capacity=20)
        WebhookSubscription.objects.create(
            event_key="booking.cancelled", url="https://hooks.local/drop", secret_key="k"
        )
        start = timezone.now() + timedelta(days=1)
        booking = create_booking(
            classroom=room,
            title="Slot to drop",
            start_at=start,
            end_at=start + timedelta(hours=1),
            expected_attendance=6,
        )

        booking.cancel(None, "instructor off sick")

        delivery = OutboundWebhookDelivery.objects.get(
            event_key="booking.cancelled", event_id=f"booking-cancelled-{booking.pk}"
        )
        assert delivery.status == "delivered"
        assert delivery.payload["booking_id"] == booking.pk
        assert delivery.payload["resource"] == "D-1"
        assert delivery.payload["status"] == "cancelled"
        assert delivery.payload["cancellation_reason"] == "instructor off sick"
        assert delivery.payload["cancelled_by"] is None

    def test_audit_creation_fires_compliance_audit_created(self, db):
        from academic.models.institution import Institution
        from tests.aviation.test_training_programs import API, _client, _user

        Institution.objects.create(name=f"WH QMS {uuid.uuid4().hex[:4]}", short_name="WHQ")
        officer = _user("whqms", "compliance_officer", is_staff=True)
        WebhookSubscription.objects.create(
            event_key="compliance.audit.created", url="https://hooks.local/qms", secret_key="k"
        )

        response = _client(officer).post(
            f"{API}/compliance-audits/",
            {"title": "Annual internal audit", "tier": "tier1", "standard": "internal"},
            format="json",
        )
        assert response.status_code == 201, response.content

        delivery = OutboundWebhookDelivery.objects.get(
            event_key="compliance.audit.created", event_id=f"compliance-audit-{response.data['id']}"
        )
        assert delivery.status == "delivered"
        assert delivery.payload["tier"] == "tier1"
        assert delivery.payload["standard"] == "internal"
        assert delivery.payload["created_by"] == officer.email

    def test_risk_lifecycle_fires_risk_created_and_risk_closed(self, db):
        from academic.models.institution import Institution
        from tests.aviation.test_training_programs import API, _client, _user

        Institution.objects.create(name=f"WH SMS {uuid.uuid4().hex[:4]}", short_name="WSS")
        officer = _user("whsms", "compliance_officer", is_staff=True)
        WebhookSubscription.objects.create(
            event_key="risk.created", url="https://hooks.local/sms1", secret_key="k"
        )
        WebhookSubscription.objects.create(
            event_key="risk.closed", url="https://hooks.local/sms2", secret_key="k"
        )
        client = _client(officer)

        response = client.post(
            f"{API}/safety-risks/",
            {
                "hazard": "Runway incursion at taxiway B",
                "identified_on": timezone.localdate().isoformat(),
            },
            format="json",
        )
        assert response.status_code == 201, response.content
        risk_id = response.data["id"]

        created = OutboundWebhookDelivery.objects.get(
            event_key="risk.created", event_id=f"risk-created-{risk_id}"
        )
        assert created.status == "delivered"
        assert created.payload["hazard"] == "Runway incursion at taxiway B"
        assert created.payload["risk_band"] in {"low", "medium", "high", "critical"}

        close = client.post(f"{API}/safety-risks/{risk_id}/close/", {}, format="json")
        assert close.status_code == 200, close.content

        closed = OutboundWebhookDelivery.objects.get(event_key="risk.closed")
        assert closed.event_id.startswith(f"risk-closed-{risk_id}-")
        assert closed.payload["status"] == "closed"
        assert closed.payload["closed_by"] == officer.email
        assert closed.payload["closed_at"] is not None

    def test_corrective_action_transition_fires_event(self, db):
        from academic.models.institution import Institution
        from accounts.models import CustomUser
        from aviation.models import ComplianceAudit, ComplianceFinding, CorrectiveAction
        from aviation.services.qms import transition_corrective_action

        actor = CustomUser.objects.create_user(
            email=f"whca_{uuid.uuid4().hex[:8]}@aviato.test",
            password="x",
            role="compliance_officer",
            is_active=True,
        )
        institution = Institution.objects.create(
            name=f"WH CA {uuid.uuid4().hex[:4]}", short_name="WHC"
        )
        audit = ComplianceAudit.objects.create(
            institution=institution, title="Internal audit", created_by=actor
        )
        finding = ComplianceFinding.objects.create(
            audit=audit, title="Calibration overdue", created_by=actor
        )
        action = CorrectiveAction.objects.create(
            finding=finding,
            owner=actor,
            title="Recalibrate the unit",
            due_on=timezone.localdate(),
            created_by=actor,
        )
        WebhookSubscription.objects.create(
            event_key="corrective_action.transitioned", url="https://hooks.local/ca", secret_key="k"
        )

        transition_corrective_action(action, "in_progress", actor)

        delivery = OutboundWebhookDelivery.objects.get(event_key="corrective_action.transitioned")
        assert delivery.status == "delivered"
        assert delivery.event_id.startswith(f"corrective-action-{action.pk}-in_progress-")
        assert delivery.payload["action_id"] == action.pk
        assert delivery.payload["from_status"] == "open"
        assert delivery.payload["to_status"] == "in_progress"
        assert delivery.payload["owner"] == actor.email

    def test_maintenance_lifecycle_fires_scheduled_and_completed(self, db):
        from academic.models.institution import Institution
        from aviation.models import AircraftType
        from aviation.simulator_models import Simulator
        from tests.aviation.test_training_programs import API, _client, _user

        institution = Institution.objects.create(
            name=f"WH SIM {uuid.uuid4().hex[:4]}", short_name="WHM"
        )
        aircraft_type = AircraftType.objects.create(
            institution=institution, code="FNPT-II", manufacturer="CAE", simulator_only=True
        )
        unit = Simulator.objects.create(
            institution=institution,
            code="FNPT-77",
            name="Bay 7",
            aircraft_type=aircraft_type,
            manufacturer="CAE",
            model="FNPT II",
            qualification_level="fnpt",
            location="Simulator hall",
        )
        coordinator = _user("whsim", "training_coordinator", is_staff=True)
        WebhookSubscription.objects.create(
            event_key="maintenance.scheduled", url="https://hooks.local/mx1", secret_key="k"
        )
        WebhookSubscription.objects.create(
            event_key="maintenance.completed", url="https://hooks.local/mx2", secret_key="k"
        )
        client = _client(coordinator)

        response = client.post(
            f"{API}/simulator-maintenance/",
            {
                "simulator": unit.pk,
                "kind": "calibration",
                "scheduled_for": (timezone.now() + timedelta(days=3)).isoformat(),
            },
            format="json",
        )
        assert response.status_code == 201, response.content
        record_id = response.data["id"]

        scheduled = OutboundWebhookDelivery.objects.get(
            event_key="maintenance.scheduled", event_id=f"maintenance-scheduled-{record_id}"
        )
        assert scheduled.status == "delivered"
        assert scheduled.payload["simulator"] == "FNPT-77"
        assert scheduled.payload["kind"] == "calibration"
        assert scheduled.payload["completed_at"] is None

        complete = client.post(
            f"{API}/simulator-maintenance/{record_id}/complete/",
            {"duration_minutes": 90},
            format="json",
        )
        assert complete.status_code == 200, complete.content

        completed = OutboundWebhookDelivery.objects.get(
            event_key="maintenance.completed", event_id=f"maintenance-completed-{record_id}"
        )
        assert completed.payload["status"] == "completed"
        assert completed.payload["completed_at"] is not None
        assert completed.payload["duration_minutes"] == 90
        assert completed.payload["performed_by"] == coordinator.email

    def test_enrollment_lifecycle_fires_created_and_dropped(self, db):
        import datetime

        from academic.models.course import Course, CourseOffering
        from academic.models.institution import AcademicSession, Institution, Term
        from academic.services.enrollment_service import EnrollmentService
        from accounts.models import CustomUser

        today = datetime.date.today()
        inst = Institution.objects.create(
            name=f"WH EN {uuid.uuid4().hex[:4].upper()}", short_name="WHE"
        )
        student = self._cert_student()
        registrar = CustomUser.objects.create_user(
            email=f"reg_{uuid.uuid4().hex[:8]}@aviato.test",
            password="x",
            role="institution_admin",
            is_active=True,
        )
        session = AcademicSession.objects.create(
            institution=inst,
            name="2026",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
        )
        term = Term.objects.create(
            session=session,
            name="T",
            code="T1",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
            registration_open=today,
            registration_close=today,
            add_deadline=today,
            drop_deadline=today,
            grade_submission_deadline=today.replace(year=today.year + 1),
        )
        course = Course.objects.create(
            institution=inst, code=f"EN{uuid.uuid4().hex[:4].upper()}", title="Emit Points 101"
        )
        offering = CourseOffering.objects.create(course=course, term=term, section="A", capacity=30)
        WebhookSubscription.objects.create(
            event_key="enrollment.created", url="https://hooks.local/en1", secret_key="k"
        )
        WebhookSubscription.objects.create(
            event_key="enrollment.dropped", url="https://hooks.local/en2", secret_key="k"
        )
        service = EnrollmentService()

        enrollment = service.enroll_student(
            student=student, course_offering=offering, actor=registrar
        )
        created = OutboundWebhookDelivery.objects.get(
            event_key="enrollment.created", event_id=f"enrollment-{enrollment.pk}"
        )
        assert created.status == "delivered"
        assert created.payload["student_email"] == student.email
        assert created.payload["course_code"] == course.code
        assert created.payload["offering_id"] == offering.pk

        service.drop_enrollment(enrollment=enrollment, actor=registrar, reason="test drop")
        dropped = OutboundWebhookDelivery.objects.get(
            event_key="enrollment.dropped", event_id=f"enrollment-dropped-{enrollment.pk}"
        )
        assert dropped.status == "delivered"
        assert dropped.payload["student_email"] == student.email

    def test_certificate_generation_fires_certificate_issued(self, db, admin):
        from aviation.services.certificates import generate

        _, actor = admin
        student = self._cert_student()
        run = self._run_with_certificate(student)
        WebhookSubscription.objects.create(
            event_key="certificate.issued", url="https://hooks.local/ci", secret_key="k"
        )

        stub = generate(run=run, actor=actor)
        delivery = OutboundWebhookDelivery.objects.get(
            event_key="certificate.issued", event_id=f"certificate-issued-{stub.pk}"
        )
        assert delivery.status == "delivered"
        assert delivery.payload["certificate_number"]
        assert delivery.payload["verification_code"]
        assert delivery.payload["student_email"] == student.email

    def test_grade_publication_fires_grade_published(self, db):
        import datetime
        from decimal import Decimal

        from academic.models.course import Course, CourseOffering
        from academic.models.gradebook import GradeRecord
        from academic.models.institution import AcademicSession, Institution, Term

        today = datetime.date.today()
        inst = Institution.objects.create(
            name=f"WH GR {uuid.uuid4().hex[:4].upper()}", short_name="WHG"
        )
        student = self._cert_student()
        session = AcademicSession.objects.create(
            institution=inst,
            name="2026",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
        )
        term = Term.objects.create(
            session=session,
            name="T",
            code="T1",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
            registration_open=today,
            registration_close=today,
            add_deadline=today,
            drop_deadline=today,
            grade_submission_deadline=today.replace(year=today.year + 1),
        )
        course = Course.objects.create(
            institution=inst, code=f"GR{uuid.uuid4().hex[:4].upper()}", title="Grading 101"
        )
        offering = CourseOffering.objects.create(course=course, term=term, section="A", capacity=30)
        WebhookSubscription.objects.create(
            event_key="grade.published", url="https://hooks.local/gr", secret_key="k"
        )
        record = GradeRecord.objects.create(
            student=student,
            course_offering=offering,
            version=1,
            total_score=Decimal("87.40"),
            letter_grade="B+",
            state="draft",
        )

        record.publish(published_by=None)

        delivery = OutboundWebhookDelivery.objects.get(
            event_key="grade.published", event_id=f"grade-{record.pk}"
        )
        assert delivery.status == "delivered"
        assert delivery.payload["grade"] == "B+"
        assert delivery.payload["student_email"] == student.email
        assert delivery.payload["course_code"] == course.code

    def test_simulator_booking_fires_session_scheduled(self, db):
        from academic.models.institution import Institution
        from accounts.models import CustomUser
        from aviation.models import AircraftType
        from aviation.services.simulators import book_session
        from aviation.simulator_models import Simulator

        inst = Institution.objects.create(
            name=f"WH SS {uuid.uuid4().hex[:4].upper()}", short_name="WHS"
        )
        aircraft_type = AircraftType.objects.create(
            institution=inst, code="FNPT-II", manufacturer="CAE", simulator_only=True
        )
        unit = Simulator.objects.create(
            institution=inst,
            code=f"SIM-{uuid.uuid4().hex[:4].upper()}",
            name="Bay 1",
            aircraft_type=aircraft_type,
            manufacturer="CAE",
            model="FNPT II",
            qualification_level="fnpt",
            location="Hall",
        )
        actor = CustomUser.objects.create_user(
            email=f"cs_{uuid.uuid4().hex[:8]}@aviato.test",
            password="x",
            role="institution_admin",
            is_active=True,
        )
        WebhookSubscription.objects.create(
            event_key="session.scheduled", url="https://hooks.local/ss", secret_key="k"
        )
        start = timezone.now() + timedelta(days=1)

        booking, issues = book_session(
            simulator=unit,
            student=None,
            instructor=None,
            start=start,
            end=start + timedelta(hours=2),
            purpose="IR training",
            actor=actor,
        )

        delivery = OutboundWebhookDelivery.objects.get(
            event_key="session.scheduled", event_id=f"session-{booking.pk}"
        )
        assert delivery.status == "delivered"
        assert delivery.payload["session_kind"] == "simulator"
        assert delivery.payload["room_or_sim"] == unit.code
        assert delivery.payload["starts_at"] == booking.start_at.isoformat()
        assert delivery.payload["ends_at"] == booking.end_at.isoformat()

    # helpers ────────────────────────────────────────────────────────────────

    @staticmethod
    def _cert_student():
        from accounts.models import CustomUser

        return CustomUser.objects.create_user(
            email=f"off_{uuid.uuid4().hex[:8]}@aviato.test",
            password="x",
            role="student",
            is_active=True,
        )

    @staticmethod
    def _run_with_certificate(student):
        """A CertificateRun at the generation stage with a template ready."""
        import datetime

        from academic.models.course import Course, CourseOffering
        from academic.models.enrollment import Enrollment
        from academic.models.institution import AcademicSession, Institution, Term
        from aviation.certificate_models import CertificateRun

        today = datetime.date.today()
        inst = Institution.objects.create(
            name=f"WH {uuid.uuid4().hex[:4].upper()}", short_name="WH"
        )
        session = AcademicSession.objects.create(
            institution=inst,
            name="2026",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
        )
        term = Term.objects.create(
            session=session,
            name="T",
            code="T1",
            start_date=today,
            end_date=today.replace(year=today.year + 1),
            registration_open=today,
            registration_close=today,
            add_deadline=today,
            drop_deadline=today,
            grade_submission_deadline=today.replace(year=today.year + 1),
        )
        course = Course.objects.create(
            institution=inst, code=f"WH{uuid.uuid4().hex[:4].upper()}", title="Night Rating"
        )
        offering = CourseOffering.objects.create(course=course, term=term, section="A", capacity=30)
        enrollment = Enrollment.objects.create(
            student=student, course_offering=offering, status="active", enrollment_source="test"
        )
        run = CertificateRun.objects.create(
            enrollment=enrollment,
            institution=inst,
            stage=CertificateRun.STAGE_GENERATION,
            state=CertificateRun.STATE_IN_PROGRESS,
        )
        from aviation.certificate_models import CertificateTemplate

        CertificateTemplate.objects.create(
            institution=inst,
            course=course,
            scope=CertificateTemplate.SCOPE_COURSE,
            name="Test template",
            is_active=True,
        )
        return run
