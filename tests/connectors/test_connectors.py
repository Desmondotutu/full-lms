"""
Sprint 22 connector conformance suite.

The acceptance criteria under test:

* "a Monday.com board change syncs into the platform and vice versa" —
  the board pull applies through the stored mapping, and a push returns
  a normalised external reference;
* "an SIS roster import creates enrollments" — Banner's pull becomes
  Enrollment rows, with unmatched emails **reported, not dropped**;
* the quality gate: "data-reconciliation report (no silent drops)" —
  every row is applied, skipped-with-reason, or an error. Never lost.
"""

import pytest

from connectors import adapters, framework
from connectors.models import (ExternalConnector, IncomingWebhook,
                               SyncMapping, WebhookEventDefinition)

TEST_DOMAIN = "test.localhost"


@pytest.fixture(autouse=True)
def _reset_transport(settings):
    # Local fakes are opt-in since the real Monday transport landed;
    # these suites exercise the fake explicitly.
    settings.CONNECTORS_ALLOW_LOCAL_FAKES = True
    yield
    for system in ("monday", "banner", "peoplesoft", "workday_student",
                   "sap"):
        adapters.set_transport(None, system=system)


@pytest.fixture
def admin(db):
    from accounts.models import CustomUser
    from django.test import Client

    user = CustomUser.objects.create_user(
        email=f"connadmin_{abs(hash(db)) % 99999:05d}@aviatolms.com",
        password="ConnTest123!", role="institution_admin", is_staff=True,
        is_active=True)
    client = Client(SERVER_NAME=TEST_DOMAIN)
    client.force_login(user)
    return client, user


@pytest.fixture
def monday(db):
    row = ExternalConnector.objects.create(
        system="monday", is_authorised=True,
        settings_json={"board_id": "b-demo-1"})
    SyncMapping.objects.create(
        connector=row, external_entity="item",
        external_field="compliance_item", platform_entity="compliance",
        platform_field="title")
    SyncMapping.objects.create(
        connector=row, external_entity="item",
        external_field="session", platform_entity="session",
        platform_field="title")
    return row


class TestFrameworkRefusals:
    def test_unauthorised_connector_is_refused_naming_the_system(self, monday):
        monday.is_authorised = False
        monday.save(update_fields=["is_authorised"])
        adapter = framework.get_adapter(monday)
        with pytest.raises(framework.NotAuthorised) as caught:
            adapter.sync(direction="pull", entity="item")
        assert "Monday.com" in caught.value.detail
        assert caught.value.remediation["action"] == "authorise_account"

    def test_unknown_capability_lists_what_exists(self, monday):
        adapter = framework.get_adapter(monday)
        with pytest.raises(framework.CapabilityUnsupported) as caught:
            adapter._require_capability("pull_flight_plans")
        assert caught.value.remediation["capabilities"] == [
            "pull_board", "push_update", "ingest_webhook"]

    def test_authorised_system_without_adapter_is_adapter_missing(self, db):
        # ``sap`` has an adapter (Phase 5 §5.3.8); use a system that does
        # not yet, so the loud-refusal path stays covered.
        row = ExternalConnector.objects.create(
            system="oracle_erp", is_authorised=True)
        with pytest.raises(framework.ConnectorError) as caught:
            framework.get_adapter(row)
        assert caught.value.code == "adapter_missing"

    def test_unknown_system_is_404_at_the_api(self, admin):
        client, _ = admin
        response = client.post("/api/connectors/notasystem/sync/",
                               {"direction": "pull", "entity": "item"},
                               content_type="application/json")
        assert response.status_code == 404


class TestMondaySync:
    def test_board_pull_applies_through_the_mapping(self, monday, admin):
        client, user = admin
        response = client.post("/api/connectors/monday/sync/",
                               {"direction": "pull", "entity": "item"},
                               content_type="application/json")
        assert response.status_code == 200, response.content
        report = response.json()
        # item-1 maps compliance_item → title: applied.
        assert any(c["external_id"] == "item-1" for c in report["applied"])
        # item-2's "session" field maps too.
        assert any(c["external_id"] == "item-2" for c in report["applied"])
        # item-3 has *no* mapped fields: skipped with a reason, not lost.
        assert any(s["external_id"] == "item-3" and s["reason"]
                   for s in report["skipped"])

    def test_every_row_is_accounted_for(self, monday, admin):
        """The quality gate: applied + skipped + errors == fields seen.

        The unit of account is the *field*: each mapped field becomes a
        change, each unmapped field a skip-with-reason, so a board of
        three two-field items must produce exactly six accounted rows.
        """
        client, _ = admin
        report = client.post(
            "/api/connectors/monday/sync/",
            {"direction": "pull", "entity": "item"},
            content_type="application/json").json()
        total = (len(report["applied"]) + len(report["skipped"])
                 + len(report["errors"]))
        local = adapters._local_monday("pull_board", {"board_id": "b-demo-1"})
        field_count = sum(len(i["fields"]) for i in local["items"])
        assert total == field_count

    def test_push_returns_a_normalised_external_reference(
            self, monday, admin):
        client, _ = admin
        response = client.post(
            "/api/connectors/monday/sync/",
            {"direction": "push", "entity": "certificate"},
            content_type="application/json")
        assert response.status_code == 200
        applied = response.json()["applied"]
        assert applied and applied[0]["platform"]


class TestSISRosterImport:
    @pytest.fixture
    def banner(self, db, offering):
        return ExternalConnector.objects.create(
            system="banner", is_authorised=True,
            settings_json={"course_ref": f"{offering.course.code}-"
                                         f"{offering.section}"})

    @pytest.fixture
    def offering(self, db):
        from academic.models.course import Course, CourseOffering
        from academic.models.institution import (AcademicSession, Institution,
                                                 Term)
        import datetime

        today = datetime.date.today()
        inst = Institution.objects.create(name="Conn Academy", short_name="CA")
        session = AcademicSession.objects.create(
            institution=inst, name="S", code="S1",
            start_date=today, end_date=today.replace(year=today.year + 1))
        term = Term.objects.create(
            session=session, name="T", code="T1", start_date=today,
            end_date=today.replace(year=today.year + 1),
            registration_open=today,
            registration_close=today.replace(year=today.year + 1),
            add_deadline=today,
            drop_deadline=today.replace(year=today.year + 1),
            grade_submission_deadline=today.replace(year=today.year + 1))
        course = Course.objects.create(institution=inst, code="AV101",
                                       title="Avionics")
        return CourseOffering.objects.create(course=course, term=term,
                                             section="A")

    def test_roster_import_creates_enrollments(self, admin, banner, offering):
        from accounts.models import CustomUser
        from academic.models.enrollment import Enrollment

        client, _ = admin
        # Two of the three roster emails exist on the platform.
        CustomUser.objects.create_user(
            email="sis.student1@aviato.test", password="x",
            role="student", is_active=True)
        CustomUser.objects.create_user(
            email="sis.student2@aviato.test", password="x",
            role="student", is_active=True)

        response = client.post(
            "/api/connectors/banner/import-roster/",
            {"offering": offering.pk}, content_type="application/json")
        assert response.status_code == 200, response.content
        report = response.json()
        assert len(report["applied"]) == 2
        assert Enrollment.objects.filter(course_offering=offering).count() == 2

        # The third is skipped *with a reason* — no silent drop.
        assert report["skipped"] == [
            {"external_id": report["skipped"][0]["external_id"],
             "email": "sis.student3@aviato.test",
             "reason": "no_platform_account"}]

    def test_reimport_is_idempotent(self, admin, banner, offering):
        from accounts.models import CustomUser
        from academic.models.enrollment import Enrollment

        client, _ = admin
        CustomUser.objects.create_user(
            email="sis.student1@aviato.test", password="x",
            role="student", is_active=True)
        first = client.post(
            "/api/connectors/banner/import-roster/",
            {"offering": offering.pk}, content_type="application/json").json()
        second = client.post(
            "/api/connectors/banner/import-roster/",
            {"offering": offering.pk}, content_type="application/json").json()
        assert first["applied"][0]["created"] is True
        assert second["applied"][0]["created"] is False
        assert Enrollment.objects.filter(
            course_offering=offering).count() == 1

    def test_unauthorised_sis_is_403_naming_the_system(self, admin, banner,
                                                       offering):
        client, _ = admin
        banner.is_authorised = False
        banner.save(update_fields=["is_authorised"])
        response = client.post(
            "/api/connectors/banner/import-roster/",
            {"offering": offering.pk}, content_type="application/json")
        assert response.status_code == 403
        assert response.json()["remediation"]["system"] == "banner"


class TestWebhookIngestion:
    def test_delivery_is_idempotent(self, monday, admin):
        client, _ = admin
        body = {"delivery_id": "abc-123", "event_type": "change_column_value",
                "board_id": "b-demo-1", "pulse_id": "item-1"}
        first = client.post("/api/connectors/monday/webhook/", body,
                            content_type="application/json")
        second = client.post("/api/connectors/monday/webhook/", body,
                             content_type="application/json")
        assert first.json() == {"duplicate": False,
                                "event_type": "change_column_value"}
        assert second.json() == {"duplicate": True}
        assert IncomingWebhook.objects.filter(
            delivery_id="abc-123").count() == 1

    def test_delivery_without_id_is_400(self, monday, admin):
        client, _ = admin
        response = client.post("/api/connectors/monday/webhook/",
                               {"event_type": "x"},
                               content_type="application/json")
        assert response.status_code == 400

    def test_unknown_system_webhook_is_404(self, admin):
        client, _ = admin
        response = client.post("/api/connectors/okta/webhook/",
                               {"delivery_id": "d1"},
                               content_type="application/json")
        assert response.status_code == 404

    # ── Sprint 28: inbound signature verification ────────────────────────

    SIGNING_SECRET = "inbound-test-secret"

    @staticmethod
    def _sign(body: bytes) -> str:
        import hashlib
        import hmac
        return hmac.new(TestWebhookIngestion.SIGNING_SECRET.encode(),
                        body, hashlib.sha256).hexdigest()

    @staticmethod
    def _post(client, *, delivery_id="sig-1", signature=None, body=None):
        import json
        body = body or json.dumps({
            "delivery_id": delivery_id,
            "event_type": "change_column_value",
        }).encode()
        kwargs = {"content_type": "application/json"}
        if signature is not None:
            kwargs["HTTP_X_AVIATO_SIGNATURE"] = signature
        return client.post("/api/connectors/monday/webhook/", body, **kwargs), body

    def test_no_secret_configured_keeps_the_endpoint_open(self, monday, admin):
        """Without CONNECTORS_INBOUND_WEBHOOK_SECRET the Sprint 22
        behavior is unchanged: no signature required."""
        client, _ = admin
        response, _ = self._post(client, delivery_id="no-secret-1")
        assert response.status_code == 200
        assert response.json() == {"duplicate": False,
                                   "event_type": "change_column_value"}

    def test_valid_signature_is_accepted(self, monday, admin, settings):
        settings.CONNECTORS_INBOUND_WEBHOOK_SECRET = self.SIGNING_SECRET
        client, _ = admin
        body = (b'{"delivery_id": "sig-accept-1", '
                b'"event_type": "change_column_value"}')
        response, _ = self._post(client, delivery_id="sig-accept-1",
                                 signature=self._sign(body), body=body)
        assert response.status_code == 200
        assert response.json()["duplicate"] is False
        assert IncomingWebhook.objects.filter(
            delivery_id="sig-accept-1").count() == 1

    def test_missing_signature_is_rejected_401(self, monday, admin, settings):
        """With a secret configured, an unsigned delivery is refused."""
        from communications.models import AuditEvent

        settings.CONNECTORS_INBOUND_WEBHOOK_SECRET = self.SIGNING_SECRET
        client, _ = admin
        response, _ = self._post(client, delivery_id="sig-missing-1",
                                 signature="")
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid webhook signature."}
        assert not IncomingWebhook.objects.filter(
            delivery_id="sig-missing-1").exists()
        assert AuditEvent.objects.filter(
            action="connector.webhook_signature_rejected",
            metadata__reason="missing_signature").exists()

    def test_invalid_signature_is_rejected_401_with_audit(self, monday, admin,
                                                          settings):
        """A wrong signature is refused and audited — never stored."""
        from communications.models import AuditEvent

        settings.CONNECTORS_INBOUND_WEBHOOK_SECRET = self.SIGNING_SECRET
        client, _ = admin
        response, _ = self._post(
            client, delivery_id="sig-invalid-1",
            signature="0" * 64)
        assert response.status_code == 401
        assert not IncomingWebhook.objects.filter(
            delivery_id="sig-invalid-1").exists()
        row = AuditEvent.objects.filter(
            action="connector.webhook_signature_rejected",
            metadata__reason="invalid_signature").first()
        assert row is not None
        assert row.actor is None
        assert row.target_id == "monday"

    def test_replayed_delivery_with_valid_signature_is_duplicate(
            self, monday, admin, settings):
        """Replay protection holds under signing: the same delivery id
        signed twice ingests once, the second response is a duplicate."""
        settings.CONNECTORS_INBOUND_WEBHOOK_SECRET = self.SIGNING_SECRET
        client, _ = admin
        body = (b'{"delivery_id": "sig-replay-1", '
                b'"event_type": "change_column_value"}')
        signature = self._sign(body)
        first, _ = self._post(client, delivery_id="sig-replay-1",
                              signature=signature, body=body)
        second, _ = self._post(client, delivery_id="sig-replay-1",
                               signature=signature, body=body)
        assert first.status_code == 200
        assert second.status_code == 200
        assert second.json() == {"duplicate": True}
        assert IncomingWebhook.objects.filter(
            delivery_id="sig-replay-1").count() == 1


class TestOutboundCatalog:
    def test_catalog_registers_additive_events(self, db):
        from connectors.services import sync_outbound_catalog

        created = sync_outbound_catalog()
        # Sprint 22's 5 events plus the Phase 5 §4.7 catalog's 10.
        assert created == 15
        # Re-running adds nothing new but changes nothing either.
        assert sync_outbound_catalog() == 0
        assert WebhookEventDefinition.objects.filter(
            event_key="enrollment.created").exists()
        assert WebhookEventDefinition.objects.filter(
            event_key="booking.created").exists()

    def test_catalog_has_a_schema_version(self, db):
        from connectors.services import sync_outbound_catalog

        sync_outbound_catalog()
        assert WebhookEventDefinition.objects.filter(
            schema_version=1).count() == 15
