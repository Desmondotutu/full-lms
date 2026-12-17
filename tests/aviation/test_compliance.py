"""
Sprint 11 — QMS/SMS + licensing/currency (Phase 2, Part III §3.2).

Two halves, two acceptance criteria from the sprint document:

1. *A corrective action flows from finding → owner → evidence →
   closure* — and the flow is a state machine that refuses shortcuts
   (no evidence ⇒ no verification; the owner cannot verify their own
   work; an audit cannot close over open findings).
2. *An expiring medical certificate triggers alerts to the student,
   instructor, and coordinator* — and the recipients are derived from
   real teaching relationships, not a hard-coded list.

Plus the safety risk register's derived bands, credential currency states,
and the Part-IS requirement/evidence coverage map.

Both directions are asserted wherever it matters: a compliance officer
can run the workflow, a student can only read their own currency, and an
owner without compliance rights can move their own action forward but
not verify it.
"""

import datetime
import uuid

import pytest
from django.utils import timezone

from tests.aviation.test_training_programs import (
    API,
    _client,
    _user,
)

AUDITS = f"{API}/compliance-audits"
FINDINGS = f"{API}/compliance-findings"
ACTIONS = f"{API}/corrective-actions"
RISKS = f"{API}/safety-risks"
LICENCES = f"{API}/pilot-licences"
MEDICALS = f"{API}/medical-certificates"
RATINGS = f"{API}/type-ratings"
REQUIREMENTS = f"{API}/compliance-requirements"
EVIDENCE = f"{API}/requirement-evidence"
CURRENCY = f"{API}/currency"
COVERAGE = f"{API}/compliance-coverage"
ALERTS = f"{API}/currency/alerts"


def _days(n: int) -> datetime.date:
    return timezone.localdate() + datetime.timedelta(days=n)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"QMS Academy {uuid.uuid4().hex[:6]}",
        short_name=f"QMS{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def coordinator(db):
    return _user("qmscoord", "training_coordinator", is_staff=True)


@pytest.fixture
def compliance(db):
    """Compliance officer — audit.export holder, writes the QMS."""
    return _user("qmscompliance", "compliance_officer", is_staff=True)


@pytest.fixture
def cfi(db):
    return _user("qmscfi", "chief_flight_instructor", is_staff=True)


@pytest.fixture
def pilot(db):
    return _user("qmspilot", "student")


@pytest.fixture
def instructor(db):
    return _user("qmsinstr", "instructor")


@pytest.fixture
def c172(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="C172",
        manufacturer="Cessna",
    )


@pytest.fixture
def audit(db, institution, coordinator):
    from aviation.models import ComplianceAudit

    return ComplianceAudit.objects.create(
        institution=institution,
        reference="QMS-2026-014",
        title="Annual internal compliance audit",
        tier="tier1",
        standard="icao",
        status="in_progress",
        conducted_on=timezone.localdate(),
        conducted_by=coordinator,
        created_by=coordinator,
    )


@pytest.fixture
def finding(db, audit, coordinator):
    from aviation.models import ComplianceFinding

    return ComplianceFinding.objects.create(
        audit=audit,
        code="F-01",
        title="Training records incomplete",
        description="Two endorsements lacked evidence.",
        severity="major",
        category="Records",
        due_on=_days(14),
        created_by=coordinator,
    )


@pytest.fixture
def action(db, finding, coordinator):
    from aviation.models import CorrectiveAction

    return CorrectiveAction.objects.create(
        finding=finding,
        owner=coordinator,
        title="Re-issue endorsements",
        description="Collect countersigned pages.",
        due_on=_days(10),
        created_by=coordinator,
    )


@pytest.fixture(autouse=True)
def qms_isolation(db):
    """QMS/licensing tests own their rows: the shared ``test`` schema is
    seeded for browser work and a seeded audit or licence would answer
    assertions meant for this test."""
    from aviation.models import (
        ComplianceAudit,
        ComplianceFinding,
        ComplianceRequirement,
        CorrectiveAction,
        MedicalCertificate,
        PilotLicense,
        RequirementEvidence,
        SafetyRiskEntry,
        TypeRating,
    )

    for model in (
        RequirementEvidence,
        ComplianceRequirement,
        CorrectiveAction,
        ComplianceFinding,
        ComplianceAudit,
        SafetyRiskEntry,
        TypeRating,
        MedicalCertificate,
        PilotLicense,
    ):
        model.objects.all().delete()


# ---------------------------------------------------------------------------
# 1. Corrective actions: finding → owner → evidence → closure
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestCorrectiveActionWorkflow:
    def _transition(self, client, action_id, **body):
        return client.post(f"{ACTIONS}/{action_id}/transition/", body, format="json")

    def test_happy_path_finding_owner_evidence_closure(
        self,
        coordinator,
        compliance,
        finding,
        action,
    ):
        c = _client(compliance)

        r = self._transition(c, action.id, to_status="in_progress")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "in_progress"

        r = self._transition(
            c,
            action.id,
            to_status="evidence_submitted",
            evidence="Countersigned pages filed and scanned (ref EV-118).",
        )
        assert r.status_code == 200
        assert r.data["evidence_count"] == 1
        assert r.data["evidence"][0]["note"].startswith("Countersigned")

        r = self._transition(
            c,
            action.id,
            to_status="verified",
            verification_notes="Evidence checked against the register.",
        )
        assert r.status_code == 200
        assert r.data["verified_by"] == compliance.id

        r = self._transition(c, action.id, to_status="closed")
        assert r.status_code == 200
        assert r.data["closed_by"] == compliance.id
        assert r.data["closed_at"]

    def test_status_cannot_be_patched_directly(self, compliance, action):
        """The state machine is the only way through — a PATCH cannot move
        an action (status is read-only on the serializer)."""
        r = _client(compliance).patch(
            f"{ACTIONS}/{action.id}/", {"status": "closed"}, format="json"
        )
        assert r.status_code == 200
        assert r.data["status"] == "open", "the client cannot skip the flow"

    def test_illegal_jump_is_refused_with_the_allowed_moves(
        self,
        compliance,
        action,
    ):
        r = self._transition(_client(compliance), action.id, to_status="closed")
        assert r.status_code == 409
        assert r.data["code"] == "illegal_transition"
        assert "allowed" in r.data["detail"].lower()
        assert "in_progress" in r.data["detail"]
        again = _client(compliance).get(f"{ACTIONS}/{action.id}/")
        assert again.data["status"] == "open"
        assert "in_progress" in again.data["allowed_transitions"]

    def test_verification_without_evidence_is_refused(self, compliance, action):
        c = _client(compliance)
        assert self._transition(c, action.id, to_status="in_progress").status_code == 200
        r = self._transition(c, action.id, to_status="evidence_submitted")
        assert r.status_code == 200  # reaching evidence_submitted is fine…
        # …but an action with no recorded evidence cannot be verified.
        from aviation.models import CorrectiveAction

        row = CorrectiveAction.objects.get(pk=action.pk)
        row.evidence = []
        row.save(update_fields=["evidence"])
        refused = self._transition(c, action.id, to_status="verified")
        assert refused.status_code == 409
        assert refused.data["code"] == "evidence_required"

    def test_owner_cannot_verify_their_own_action(self, coordinator, action):
        c = _client(coordinator)
        assert self._transition(c, action.id, to_status="in_progress").status_code == 200
        assert (
            self._transition(
                c, action.id, to_status="evidence_submitted", evidence="Filed."
            ).status_code
            == 200
        )
        refused = self._transition(c, action.id, to_status="verified")
        assert refused.status_code == 409
        assert refused.data["code"] == "segregation_of_duties"

    def test_compliance_officer_with_audit_export_may_verify_own_action(
        self,
        compliance,
        finding,
    ):
        from aviation.models import CorrectiveAction

        row = CorrectiveAction.objects.create(
            finding=finding,
            owner=compliance,
            title="Fix the register",
            due_on=_days(5),
            created_by=compliance,
        )
        c = _client(compliance)
        self._transition(c, row.id, to_status="in_progress")
        self._transition(c, row.id, to_status="evidence_submitted", evidence="Register corrected.")
        verified = self._transition(c, row.id, to_status="verified")
        assert verified.status_code == 200, verified.content

    def test_student_cannot_move_somebody_elses_action(self, pilot, action):
        r = self._transition(_client(pilot), action.id, to_status="in_progress")
        assert r.status_code in (403, 404)

    def test_action_owner_without_compliance_rights_can_progress_own_work(
        self,
        instructor,
        finding,
    ):
        from aviation.models import CorrectiveAction

        row = CorrectiveAction.objects.create(
            finding=finding,
            owner=instructor,
            title="Rebuild the file",
            due_on=_days(7),
            created_by=instructor,
        )
        c = _client(instructor)
        assert c.get(f"{ACTIONS}/{row.id}/").status_code == 200
        assert self._transition(c, row.id, to_status="in_progress").status_code == 200
        assert (
            self._transition(
                c, row.id, to_status="evidence_submitted", evidence="File rebuilt."
            ).status_code
            == 200
        )
        refused = self._transition(c, row.id, to_status="verified")
        assert refused.status_code == 403, "only compliance verifies"

    def test_listing_is_scoped_to_the_owner(self, compliance, instructor, finding, action):
        from aviation.models import CorrectiveAction

        mine = CorrectiveAction.objects.create(
            finding=finding,
            owner=instructor,
            title="Instructor's own task",
            due_on=_days(3),
            created_by=instructor,
        )
        as_owner = _client(instructor).get(f"{ACTIONS}/")
        assert [row["id"] for row in as_owner.data["results"]] == [mine.id]
        as_compliance = _client(compliance).get(f"{ACTIONS}/")
        assert {row["id"] for row in as_compliance.data["results"]} == {action.id, mine.id}

    def test_raising_an_action_notifies_the_owner_and_marks_the_finding(
        self,
        compliance,
        finding,
        instructor,
    ):
        from communications.models import InAppNotification

        r = _client(compliance).post(
            f"{FINDINGS}/{finding.id}/actions/",
            {
                "title": "Collect the missing pages",
                "owner": instructor.id,
                "due_on": str(_days(21)),
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["owner"] == instructor.id
        finding.refresh_from_db()
        assert finding.status == "actioned"
        assert InAppNotification.objects.filter(
            recipient=instructor,
            title__icontains="Corrective action assigned",
        ).exists(), "the owner is told they own the action"

    def test_overdue_is_computed_not_stored(self, compliance, finding):
        from aviation.models import CorrectiveAction

        row = CorrectiveAction.objects.create(
            finding=finding,
            owner=compliance,
            title="Late task",
            due_on=_days(-3),
            created_by=compliance,
        )
        assert row.is_overdue is True
        r = _client(compliance).get(f"{ACTIONS}/{row.id}/")
        assert r.data["is_overdue"] is True


@pytest.mark.django_db
class TestAuditAndFindingClosure:
    def test_finding_needs_a_corrective_action_before_closure(self, compliance, finding):
        r = _client(compliance).post(f"{FINDINGS}/{finding.id}/close/")
        assert r.status_code == 409
        assert r.data["code"] == "action_required"

    def test_finding_closes_once_actions_are_closed(self, compliance, finding, action):
        from aviation.models import CorrectiveAction

        row = CorrectiveAction.objects.get(pk=action.pk)
        row.status = "closed"
        row.evidence = [
            {"note": "Filed", "recorded_by": "x", "recorded_at": timezone.now().isoformat()}
        ]
        row.save()
        r = _client(compliance).post(f"{FINDINGS}/{finding.id}/close/")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "closed"
        assert r.data["closed_by"] == compliance.id

    def test_observation_finding_closes_without_an_action(self, compliance, audit):
        from aviation.models import ComplianceFinding

        observation = ComplianceFinding.objects.create(
            audit=audit,
            code="F-90",
            title="Notice board out of date",
            severity="observation",
            created_by=compliance,
        )
        r = _client(compliance).post(f"{FINDINGS}/{observation.id}/close/")
        assert r.status_code == 200, r.content

    def test_audit_cannot_close_over_open_findings(self, compliance, audit, finding):
        r = _client(compliance).post(f"{AUDITS}/{audit.id}/close/")
        assert r.status_code == 409
        assert r.data["code"] == "findings_open"
        assert "F-01" in r.data["detail"]

    def test_audit_closes_when_findings_are_closed(self, compliance, audit, finding):
        finding.status = "closed"
        finding.save(update_fields=["status"])
        r = _client(compliance).post(f"{AUDITS}/{audit.id}/close/")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "closed"

    def test_audit_report_is_the_auditor_rollup(self, compliance, audit, finding, action):
        body = _client(compliance).get(f"{AUDITS}/{audit.id}/report/").data
        assert body["findings_total"] == 1
        assert body["findings_open"] == 1
        assert body["findings_by_severity"] == {"major": 1}
        assert body["actions_total"] == 1
        assert body["actions_by_status"] == {"open": 1}
        assert body["can_close"] is False

    def test_students_cannot_read_the_qms(self, pilot, audit):
        assert _client(pilot).get(f"{AUDITS}/").status_code == 403
        assert _client(pilot).get(f"{AUDITS}/{audit.id}/").status_code == 403

    def test_cfi_writes_without_schedule_manage(self, cfi, institution):
        payload = {
            "title": "Training oversight audit",
            "tier": "tier1",
            "standard": "part_is",
            "conducted_on": str(timezone.localdate()),
        }
        r = _client(cfi).post(f"{AUDITS}/", payload, format="json")
        assert r.status_code == 201, r.content

    def test_qms_mutations_are_audited(self, compliance, finding):
        from communications.models import AuditEvent

        _client(compliance).post(
            f"{FINDINGS}/{finding.id}/actions/", {"title": "Something to do"}, format="json"
        )
        actions = set(AuditEvent.objects.values_list("action", flat=True))
        assert "aviation.corrective_action_created" in actions


# ---------------------------------------------------------------------------
# 2. Safety risk register
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSafetyRiskRegister:
    def _payload(self, **overrides):
        payload = {
            "hazard": "Runway incursion during circuit training",
            "description": "Student crosses the hold line under instruction.",
            "area": "Line ops",
            "initial_likelihood": 4,
            "initial_severity": 5,
            "identified_on": str(_days(-10)),
            "review_due": str(_days(80)),
        }
        payload.update(overrides)
        return payload

    def test_risk_band_is_derived_not_stored(self, compliance, institution):
        r = _client(compliance).post(f"{RISKS}/", self._payload(), format="json")
        assert r.status_code == 201, r.content
        assert r.data["initial_risk"] == 20
        assert r.data["risk_band"] == "critical"
        # Residual controls drop it two bands.
        assert r.data["residual_band"] == "critical"  # falls back to initial

    def test_residual_controls_reduce_the_rating(self, compliance, institution):
        r = _client(compliance).post(
            f"{RISKS}/",
            self._payload(
                residual_likelihood=2,
                residual_severity=4,
                controls="Briefed hold-line discipline + instructor positioning rule",
            ),
            format="json",
        )
        assert r.status_code == 201
        assert r.data["residual_risk"] == 8
        assert r.data["residual_band"] == "medium"

    def test_scales_outside_one_to_five_are_refused(self, compliance):
        r = _client(
            compliance
        ).post(  # preflight-skip: 400 from validation before institution resolution
            f"{RISKS}/", self._payload(initial_severity=9), format="json"
        )
        assert r.status_code == 400
        assert "1" in str(r.data)

    def test_risk_acceptance_names_a_person(self, coordinator, institution):
        r = _client(coordinator).post(f"{RISKS}/", self._payload(), format="json")
        entry_id = r.data["id"]
        accepted = _client(coordinator).post(f"{RISKS}/{entry_id}/accept/")
        assert accepted.status_code == 200, accepted.content
        assert accepted.data["accepted_by"] == coordinator.id

    def test_mitigate_then_close(self, coordinator, institution):
        entry_id = _client(coordinator).post(f"{RISKS}/", self._payload(), format="json").data["id"]
        c = _client(coordinator)
        assert c.post(f"{RISKS}/{entry_id}/mitigate/").data["status"] == "mitigated"
        closed = c.post(f"{RISKS}/{entry_id}/close/")
        assert closed.data["status"] == "closed"
        assert closed.data["closed_by"] == coordinator.id

    def test_summary_counts_bands_and_unowned(self, coordinator, compliance, institution):
        c = _client(compliance)
        c.post(f"{RISKS}/", self._payload(), format="json")
        c.post(
            f"{RISKS}/",
            self._payload(hazard="Bird strike", initial_likelihood=2, initial_severity=2),
            format="json",
        )
        body = c.get(f"{RISKS}/summary/").data
        assert body["total"] == 2
        assert body["by_band"]["critical"] == 1
        assert body["by_band"]["low"] == 1
        assert body["unowned"] == 2

    def test_summary_counts_mitigated_but_not_closed(self, coordinator, compliance, institution):
        """Mitigated risks are still live register items; closed ones are not."""
        c = _client(compliance)
        open_id = c.post(f"{RISKS}/", self._payload(), format="json").data["id"]
        done_id = c.post(
            f"{RISKS}/",
            self._payload(hazard="Closed hazard", initial_likelihood=2, initial_severity=2),
            format="json",
        ).data["id"]
        c.post(f"{RISKS}/{open_id}/mitigate/")
        c.post(f"{RISKS}/{done_id}/mitigate/")
        c.post(f"{RISKS}/{done_id}/close/")
        body = c.get(f"{RISKS}/summary/").data
        assert body["total"] == 1
        assert body["by_band"]["critical"] == 1
        assert body["by_band"].get("low") is None

    def test_students_cannot_touch_the_register(self, pilot):
        assert (
            _client(pilot)
            .post(  # preflight-skip: 403 before institution resolution
                f"{RISKS}/", self._payload(), format="json"
            )
            .status_code
            == 403
        )


# ---------------------------------------------------------------------------
# 3. Licences, medicals, ratings and currency
# ---------------------------------------------------------------------------


def _medical(pilot, *, expires_in=200, number=None, revoked=False):
    from aviation.models import MedicalCertificate

    return MedicalCertificate.objects.create(
        pilot=pilot,
        certificate_number=number or f"MED-{uuid.uuid4().hex[:8]}",
        medical_class="class1",
        authority="FAA",
        issued_on=_days(-100),
        expires_on=_days(expires_in),
        revoked=revoked,
    )


@pytest.mark.django_db
class TestCurrencyAndAlerts:
    def test_medical_recorded_and_reported(self, coordinator, pilot, c172):
        r = _client(coordinator).post(
            f"{MEDICALS}/",
            {
                "pilot": pilot.id,
                "certificate_number": "MED-9001",
                "medical_class": "class1",
                "issued_on": str(_days(-100)),
                "expires_on": str(_days(20)),
                "authority": "FAA",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["expiry_state"] == "expiring"
        assert r.data["days_until_expiry"] == 20

        report = _client(coordinator).get(f"{CURRENCY}/?user={pilot.id}").data
        assert report["expiring"] == 1
        assert report["expired"] == 0
        assert report["can_fly"] is True, "expiring is a warning, not a block"
        assert report["next_expiry"]["kind"] == "medical"

    def test_expired_medical_blocks_and_reports_expired(self, coordinator, pilot):
        _medical(pilot, expires_in=-3)
        report = _client(coordinator).get(f"{CURRENCY}/?user={pilot.id}").data
        assert report["expired"] == 1
        assert report["can_fly"] is False
        assert report["blockers"][0]["state"] == "expired"

    def test_type_rating_and_proficiency_check_report_separately(
        self,
        coordinator,
        pilot,
        c172,
    ):
        from aviation.models import TypeRating

        TypeRating.objects.create(
            pilot=pilot,
            aircraft_type=c172,
            issued_on=_days(-500),
            expires_on=_days(400),
            proficiency_check_due=_days(10),
            rating_reference="TR-77",
        )
        items = _client(coordinator).get(f"{CURRENCY}/?user={pilot.id}").data["items"]
        kinds = {i["kind"] for i in items}
        assert kinds == {"rating", "proficiency_check"}
        check = next(i for i in items if i["kind"] == "proficiency_check")
        assert check["state"] == "expiring"

    def test_licence_types_and_expiry(self, coordinator, pilot):
        from aviation.models import PilotLicense

        PilotLicense.objects.create(
            pilot=pilot,
            licence_number="PPL-12345",
            licence_type="ppl",
            issued_on=_days(-200),
            expires_on=_days(-1),
        )
        report = _client(coordinator).get(f"{CURRENCY}/?user={pilot.id}").data
        licence_item = next(i for i in report["items"] if i["kind"] == "licence")
        assert licence_item["state"] == "expired"
        assert licence_item["reference"] == "PPL-12345"

    def test_students_see_only_their_own_currency(self, pilot):
        from accounts.models.custom_user import CustomUser

        somebody = CustomUser.objects.create_user(
            email=f"other_pilot_{uuid.uuid4().hex[:6]}@aviatolms.com",
            password="AviationTest123!",
            role="student",
        )
        _medical(pilot, expires_in=5)
        _medical(somebody, expires_in=400)
        rows = _client(pilot).get(f"{MEDICALS}/").data["results"]
        assert len(rows) == 1
        # Another pilot's ledger needs compliance authority.
        assert _client(pilot).get(f"{CURRENCY}/?user={somebody.id}").status_code == 403
        assert (
            _client(_user("qmscoord2", "training_coordinator"))
            .get(f"{CURRENCY}/?user={somebody.id}")
            .status_code
            == 200
        )

    def test_expiry_alerts_reach_pilot_instructor_and_coordinator(
        self,
        coordinator,
        pilot,
        instructor,
        c172,
    ):
        from aviation.models import FlightLogEntry
        from communications.models import InAppNotification

        # The instructor relationship is real, not asserted: they flew with
        # the pilot last week.
        FlightLogEntry.objects.create(
            student=pilot,
            instructor=instructor,
            aircraft_type=c172,
            kind="flight",
            duration_minutes=120,
            date=_days(-7),
        )
        _medical(pilot, expires_in=10)

        r = _client(coordinator).post(
            f"{ALERTS}/",
            {"horizon_days": 30, "dry_run": True},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["pilots"] == 1
        assert r.data["dry_run"] is True

        _client(coordinator).post(f"{ALERTS}/", {"horizon_days": 30}, format="json")
        notified = {
            user.email: InAppNotification.objects.filter(recipient=user).count()
            for user in (pilot, instructor, coordinator)
        }
        assert notified[pilot.email] >= 1, "the pilot is told"
        assert (
            notified[instructor.email] >= 1
        ), "the instructor who taught the pilot must be alerted"
        assert notified[coordinator.email] >= 1, "coordinators are alerted"

    def test_alerts_respect_the_horizon(self, coordinator, pilot):
        from communications.models import InAppNotification

        _medical(pilot, expires_in=200)
        summary = _client(coordinator).post(f"{ALERTS}/", {"horizon_days": 30}, format="json").data
        assert summary["pilots"] == 0
        assert InAppNotification.objects.filter(recipient=pilot).count() == 0

    def test_alert_scan_is_audited(self, coordinator, pilot):
        from communications.models import AuditEvent

        _medical(pilot, expires_in=5)
        _client(coordinator).post(f"{ALERTS}/", {"horizon_days": 30}, format="json")
        assert AuditEvent.objects.filter(action="aviation.licence_expiry_alert").exists()

    def test_students_cannot_run_the_alert_scan(self, pilot):
        r = _client(pilot).post(f"{ALERTS}/", {}, format="json")
        assert r.status_code == 403

    def test_credential_recording_is_audited(self, coordinator, pilot):
        from communications.models import AuditEvent

        _client(coordinator).post(
            f"{LICENCES}/",
            {
                "pilot": pilot.id,
                "licence_number": "CPL-777",
                "licence_type": "cpl",
                "issued_on": str(_days(-30)),
            },
            format="json",
        )
        assert AuditEvent.objects.filter(action="aviation.licence_recorded").exists()

    def test_management_command_dry_run(self, pilot, capsys):
        from django.core.management import call_command

        _medical(pilot, expires_in=7)
        call_command("alert_licence_expiry", "--dry-run", verbosity=0)
        out = capsys.readouterr().out
        assert "pilot(s) with expiries" in out

    def test_expiry_before_issue_is_refused(self, coordinator, pilot):
        r = _client(coordinator).post(
            f"{MEDICALS}/",
            {
                "pilot": pilot.id,
                "certificate_number": "MED-BAD",
                "issued_on": str(_days(30)),
                "expires_on": str(_days(10)),
            },
            format="json",
        )
        assert r.status_code == 400
        assert "issue date" in str(r.data)


# ---------------------------------------------------------------------------
# 4. Part-IS requirement mapping & coverage
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestPartISMapping:
    def _import(self, client):
        return client.post(f"{REQUIREMENTS}/import_part_is/", {}, format="json")

    def test_import_is_idempotent_and_audited(self, coordinator):
        from communications.models import AuditEvent

        c = _client(coordinator)
        first = self._import(c)
        assert first.status_code == 201
        assert first.data["created"] >= 10
        second = self._import(c)
        assert second.data["created"] == 0
        assert second.data["updated"] == first.data["total"]
        assert AuditEvent.objects.filter(action="aviation.part_is_catalogue_imported").exists()

    def test_coverage_starts_empty_and_reaches_met(self, coordinator):
        c = _client(coordinator)
        self._import(c)
        coverage = c.get(f"{COVERAGE}/?authority=part_is").data
        assert coverage["total"] >= 10
        assert coverage["met"] == 0
        assert coverage["mandatory_gaps"] == coverage["total"]

        requirement_id = c.get(f"{REQUIREMENTS}/?authority=part_is").data["results"][0]["id"]
        created = c.post(
            f"{EVIDENCE}/",
            {
                "requirement": requirement_id,
                "source_type": "audit",
                "source_id": "QMS-2026-014",
                "note": "Covered by the annual audit.",
            },
            format="json",
        )
        assert created.status_code == 201, created.content

        after = c.get(f"{COVERAGE}/?authority=part_is").data
        assert after["partial"] == 1
        assert after["mandatory_gaps"] == after["total"] - 1

        c.patch(
            f"{EVIDENCE}/{created.data['id']}/",
            {
                "verified_by": coordinator.id,
                "verified_on": str(timezone.localdate()),
            },
            format="json",
        )
        met = c.get(f"{COVERAGE}/?authority=part_is").data
        assert met["met"] == 1
        assert met["coverage_percent"] > 0
        assert met["mandatory_gaps"] == met["total"] - 1

    def test_students_can_read_requirements_but_not_write(self, pilot, coordinator):
        self._import(_client(coordinator))
        assert _client(pilot).get(f"{REQUIREMENTS}/").status_code == 200
        assert (
            _client(pilot).post(f"{REQUIREMENTS}/import_part_is/", {}, format="json").status_code
            == 403
        )

    def test_requirement_codes_are_unique_per_authority(self, coordinator):
        from aviation.models import ComplianceRequirement

        self._import(_client(coordinator))
        code = ComplianceRequirement.objects.filter(authority="part_is").first().code
        from django.db import IntegrityError

        with pytest.raises(IntegrityError):
            ComplianceRequirement.objects.create(authority="part_is", code=code, title="Duplicate")
