"""
T-ISO-01 / T-ISO-02 acceptance tests.

ISO 9001 clause traceability:
- Every QMS entity carries an ISO 9001:2015 clause; a test enumerates the
  entities and fails if any lacks a clause.

Security-incident workflow:
- detection → containment → notification → closure, audited on every step.
- A CAPA (CorrectiveAction) may be auto-opened for the incident.
- Notification deadline/authority come from settings (config-driven).
"""

from datetime import date

import pytest

from aviation.models import (
    ComplianceAudit,
    ComplianceFinding,
    CorrectiveAction,
    SafetyRiskEntry,
)
from aviation.qms_models import ISO_9001_CLAUSES
from aviation.services.security_incidents import (
    create_incident,
    transition_incident,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def institution(db):
    from academic.models import Institution

    return Institution.objects.create(name="Test Institution", short_name="TI")


@pytest.fixture
def user(db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    return User.objects.create(
        email="qm@test.com",
        first_name="Q",
        last_name="M",
        role="institution_admin",
        is_active=True,
    )


class TestISO9001Traceability:
    def test_clause_catalogue_is_complete(self):
        # Flow B RTM clause set.
        expected = {"6.1", "6.2", "7.1.3", "8.4", "8.5", "8.7", "9.1", "9.2", "9.3", "10.1", "10.2"}
        assert set(ISO_9001_CLAUSES) == expected

    def test_every_qms_entity_carries_a_clause(self, institution, user):
        audit = ComplianceAudit.objects.create(
            institution=institution,
            title="IS audit",
            standard="part_is",
        )
        finding = ComplianceFinding.objects.create(
            audit=audit,
            title="Finding",
            severity="minor",
        )
        capa = CorrectiveAction.objects.create(
            finding=finding,
            owner=user,
            title="CAPA",
            due_on=date.today(),
        )
        risk = SafetyRiskEntry.objects.create(
            institution=institution,
            hazard="Hazard",
            identified_on=date.today(),
        )
        for obj in (audit, finding, capa, risk):
            assert obj.iso_9001_clause in ISO_9001_CLAUSES, obj

    def test_clause_is_assignable(self, institution):
        audit = ComplianceAudit.objects.create(
            institution=institution,
            title="Management review",
            standard="internal",
            iso_9001_clause="9.3",
        )
        audit.refresh_from_db()
        assert audit.iso_9001_clause == "9.3"


class TestSecurityIncident:
    def test_create_incident_opens_capa(self, user, institution):
        incident = create_incident(
            actor=user,
            title="Data breach",
            severity="high",
        )
        assert incident.reference.startswith("SEC-")
        assert incident.corrective_action_id is not None
        assert incident.stage == "detected"

    def test_transition_forward_only(self, user, institution):
        incident = create_incident(actor=user, title="Incident")
        with pytest.raises(Exception):
            # cannot move backwards
            transition_incident(incident=incident, actor=user, new_stage="detected")

    def test_full_workflow(self, user, institution):
        incident = create_incident(actor=user, title="Incident", open_capa=False)
        transition_incident(incident=incident, actor=user, new_stage="contained")
        transition_incident(
            incident=incident,
            actor=user,
            new_stage="notified",
            notify_authority=True,
        )
        transition_incident(incident=incident, actor=user, new_stage="closed")
        incident.refresh_from_db()
        assert incident.stage == "closed"
        assert incident.contained_at is not None
        assert incident.notified_at is not None
        assert incident.closed_at is not None
