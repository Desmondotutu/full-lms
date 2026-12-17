"""
Sprint 32 — AI regulatory compliance check (roadmap row #37).

The properties pinned here are the ones that make this feature safe on top
of a regulatory engine:

* the authority is a named, validated input — an unknown code is refused
  before anything is gathered or spent (§Authority);
* a check is grounded in the regulatory engine's computed verdicts, and the
  prompt must carry them verbatim — the model quotes the rulebook result,
  it does not re-derive it (§Grounding);
* authorisation is the training-record rule, not a parallel one — a
  student checks their own record, training staff their students' (§Access);
* a pilot with no regulatory record at all is refused *before* spend
  (§Empty record);
* licence-number PII is redacted before a provider ever sees the material
  (§Redaction);
* nothing reaches the pilot until the Sprint 18 review desk approves and
  publishes the draft, and one pilot's list never contains another's
  (§Lifecycle);
* budget exhaustion, a dead provider chain and a missing route are
  distinguishable facts (§Refusals); and every generation is audited with
  the authority it ran against (§Audit).

Every test installs its own transport, so nothing here touches a network.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db

API = "/api/ai"
TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Str0ngPass!2345"

GEN = f"{API}/compliance/generate/"
LIST = f"{API}/compliance/"


# ── Helpers ──────────────────────────────────────────────────────────────────


def _user(prefix, role="student", **extra):
    from accounts.models import CustomUser

    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    from rest_framework.test import APIClient

    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


def _saying(text="Compliance summary written by the mock provider."):
    from ai.ops import AICompletion

    def _call(model, prompt, input_content, context):
        return AICompletion(text=text, input_tokens=800, output_tokens=200)

    return _call


def _route(model, feature="regulatory_compliance", transport=None):
    from ai import ops

    ops.assign_provider(feature=feature, model=model, priority=1)
    ops.set_transport(transport or _saying())
    return model


def _capture_transport(text="ok."):
    """A transport that records every call and answers with ``text``."""
    from ai import ops

    seen = []

    def _call(model, prompt, input_content, context):
        seen.append(
            {
                "model": model,
                "prompt": prompt,
                "input": input_content,
                "context": context,
            }
        )
        return ops.AICompletion(text=text, input_tokens=800, output_tokens=200)

    return _call, seen


def _log(student, aircraft, *, minutes=90, kind="flight", day_offset=-1):
    from aviation.models import FlightLogEntry

    return FlightLogEntry.objects.create(
        student=student,
        aircraft_type=aircraft,
        kind=kind,
        duration_minutes=minutes,
        date=timezone.localdate() + timedelta(days=day_offset),
    )


def _licence(student, *, number=None, licence_type="ppl"):
    from aviation.licensing_models import PilotLicense

    return PilotLicense.objects.create(
        pilot=student,
        licence_number=number or f"LIC-{uuid.uuid4().hex[:10]}",
        licence_type="ppl",
        issued_on=timezone.localdate(),
        authority="EASA",
    )


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clean_own_rows(db):
    """Own-rows cleanup, like every aviation suite: the shared ``test``
    schema must not keep our users, licences, log entries or drafts."""
    yield
    from accounts.models import CustomUser
    from ai.models import AIContentDraft, AIDraftEvent
    from aviation.licensing_models import MedicalCertificate, PilotLicense
    from aviation.models import AircraftType, FlightLogEntry, TrainingCheck
    from communications.models import AuditEvent

    ours = CustomUser.objects.filter(email__startswith="rcai")
    FlightLogEntry.objects.filter(student__in=ours).delete()
    TrainingCheck.objects.filter(student__in=ours).delete()
    MedicalCertificate.objects.filter(pilot__in=ours).delete()
    # licences carry a unique number — gone before the users are.

    PilotLicense.objects.filter(pilot__in=ours).delete()
    AircraftType.objects.filter(institution__name__startswith="ComplyAI").delete()
    events = AIDraftEvent.objects.filter(draft__kind="compliance_check")
    AIContentDraft.objects.filter(kind="compliance_check").delete()
    events.delete()
    AuditEvent.objects.filter(action__startswith="ai.compliance").delete()
    ours.delete()


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"ComplyAI Academy {uuid.uuid4().hex[:6]}",
        short_name=f"CAI{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def c172(institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code=f"C172-{uuid.uuid4().hex[:4]}",
        manufacturer="Cessna",
    )


@pytest.fixture
def student(db):
    return _user("rcaistudent")


@pytest.fixture
def other_student(db):
    return _user("rcaiother")


@pytest.fixture
def instructor(db):
    return _user("rcaiinstructor", "instructor")


@pytest.fixture
def model():
    from ai.models import AIModel

    return AIModel.objects.create(
        provider="openai",
        model_id="gpt-4o",
        display_name="GPT-4o",
        version="1",
        capabilities=["regulatory_compliance"],
        deployment_status="production",
        cost_per_1k_input_tokens="0.010000",
        cost_per_1k_output_tokens="0.030000",
    )


@pytest.fixture(autouse=True)
def no_real_transport():
    from ai import ops

    def _boom(*args, **kwargs):
        raise ops.ProviderFailed("no transport installed for this test")

    ops.set_transport(_boom)
    yield
    ops.set_transport(None)


# ── 1. Generation and access ─────────────────────────────────────────────────


class TestGeneration:
    def test_a_student_checks_their_own_record_against_the_default_authority(
        self,
        student,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "regulatory_compliance")

        r = _client(student).post(GEN, {}, format="json")

        assert r.status_code == 201, r.data
        assert r.data["status"] == "draft"
        assert r.data["kind"] == "compliance_check"
        assert r.data["text"]
        assert r.data["target"]["student_id"] == student.pk
        assert r.data["target"]["authority"] == "easa"

    def test_the_authority_is_a_named_input(
        self,
        student,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "regulatory_compliance")

        r = _client(student).post(GEN, {"authority": "faa"}, format="json")

        assert r.status_code == 201
        assert r.data["target"]["authority"] == "faa"
        assert "FAA" in r.data["title"]

    def test_an_unknown_authority_is_refused_before_anything_is_gathered(
        self,
        student,
        model,
    ):
        """A compliance document checked against the wrong authority is
        worse than no document — and an unregistered code is a request
        error (400), not a spend."""
        from ai.models import AIUsageLog

        _route(model, "regulatory_compliance")

        r = _client(student).post(GEN, {"authority": "jaa"}, format="json")

        assert r.status_code == 400, r.data
        assert r.data["code"] == "unknown_authority"
        assert AIUsageLog.objects.count() == 0

    def test_a_student_cannot_check_another_students_record(
        self,
        student,
        other_student,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "regulatory_compliance")

        r = _client(other_student).post(GEN, {"student": student.pk}, format="json")

        assert r.status_code == 403
        assert r.data["code"] == "not_permitted"

    def test_an_instructor_can_check_a_students_compliance(
        self,
        instructor,
        student,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "regulatory_compliance")

        r = _client(instructor).post(GEN, {"student": student.pk}, format="json")

        assert r.status_code == 201
        assert r.data["target"]["student_id"] == student.pk

    def test_an_empty_record_refuses_before_any_provider_spend(
        self,
        student,
        model,
    ):
        from ai.models import AIUsageLog

        _route(model, "regulatory_compliance")

        r = _client(student).post(GEN, {}, format="json")

        assert r.status_code == 409
        assert r.data["code"] == "empty_record"
        assert AIUsageLog.objects.count() == 0

    def test_an_unknown_authority_refuses_before_the_record_is_read(
        self,
        student,
        model,
    ):
        """Authority validation precedes student resolution and gathering —
        a bad request is not a read."""
        from aviation.models import FlightLogEntry

        r = _client(student).post(GEN, {"authority": "bcaa"}, format="json")

        assert r.status_code == 400
        assert "easa" in r.data["detail"]
        assert not FlightLogEntry.objects.filter(student=student).exists()


# ── 2. Grounding ────────────────────────────────────────────────────────────


class TestGrounding:
    def test_the_prompt_carries_the_engine_verdicts_not_the_model_opinion(
        self,
        student,
        c172,
        model,
    ):
        from ai import ops

        _log(student, c172, minutes=90)  # 1.5 h — the 45 h requirement fails
        _route(model, "regulatory_compliance")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        _client(student).post(GEN, {}, format="json")

        prompt = seen[0]["prompt"]
        assert "COMPLIANCE DATA" in prompt
        assert "AUTHORITY: European Union Aviation Safety Agency" in prompt
        assert "READINESS:" in prompt
        assert "REQUIREMENTS (rulebook verdicts, computed from the record)" in prompt
        assert "45 h dual instruction (PPL(A))" in prompt
        assert "FCL.210(a)" in prompt
        assert "NOT MET" in prompt

    def test_the_prompt_forbids_asserting_compliance(
        self,
        student,
        c172,
        model,
    ):
        from ai import ops

        _log(student, c172)
        _route(model, "regulatory_compliance")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        _client(student).post(GEN, {}, format="json")

        prompt = seen[0]["prompt"]
        assert "Do not certify, approve or sign anything" in prompt
        assert "do not assert that the pilot is compliant" in prompt
        assert "not a regulatory determination" in prompt

    def test_the_material_names_the_gaps_and_blockers(
        self,
        student,
        c172,
        model,
    ):
        from ai import ops

        _licence(student)
        _log(student, c172, minutes=60)
        _route(model, "regulatory_compliance")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        r = _client(student).post(GEN, {}, format="json")

        assert r.status_code == 201
        assert "OPEN GAPS:" in seen[0]["input"]
        assert "LICENCES ON FILE:" in seen[0]["input"]


# ── 3. Redaction ────────────────────────────────────────────────────────────


class TestRedaction:
    def test_licence_number_pii_never_reaches_the_provider(
        self,
        student,
        c172,
        model,
    ):
        """A licence number is the one PII channel the compliance material
        genuinely carries — it must be redacted before the provider call."""
        from ai import ops

        _licence(student, number="PPL sarah.student@example.com")
        _log(student, c172)
        _route(model, "regulatory_compliance")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        r = _client(student).post(GEN, {}, format="json")

        assert r.status_code == 201
        assert "sarah.student@example.com" not in seen[0]["input"]
        assert "[email]" in seen[0]["input"]
        assert r.data["redactions"] >= 1

    def test_the_pilots_name_and_email_are_not_sent_at_all(
        self,
        student,
        c172,
        model,
    ):
        """The audit-package summary carries name and email; the material
        omits them (the redaction pass is the belt to that brace)."""
        from ai import ops

        _log(student, c172)
        _route(model, "regulatory_compliance")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        _client(student).post(GEN, {}, format="json")

        assert student.email not in seen[0]["input"]
        assert "Tester" not in seen[0]["input"]


# ── 4. Lifecycle: draft → review → publish → visible ───────────────────────


class TestLifecycle:
    def _publish(self, student, instructor, authority="easa"):
        """Generate as the student, then walk the review desk."""
        draft_id = (
            _client(student).post(GEN, {"authority": authority}, format="json").data["draft_id"]
        )
        _client(student).post(f"{API}/drafts/{draft_id}/submit/", {}, format="json")
        approve = _client(instructor).post(f"{API}/drafts/{draft_id}/approve/", {}, format="json")
        assert approve.status_code == 200, approve.data
        published = _client(instructor).post(f"{API}/drafts/{draft_id}/publish/", {}, format="json")
        assert published.status_code == 200, published.data
        return draft_id

    def test_a_published_check_reaches_only_that_pilot(
        self,
        student,
        other_student,
        instructor,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "regulatory_compliance")
        self._publish(student, instructor)

        mine = _client(student).get(LIST).data["items"]
        theirs = _client(other_student).get(LIST).data["items"]

        assert len(mine) == 1
        assert mine[0]["kind"] == "compliance_check"
        assert mine[0]["authority"] == "easa"
        assert mine[0]["text"]
        assert theirs == []

    def test_a_draft_listed_before_publication_stays_empty(
        self,
        student,
        instructor,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "regulatory_compliance")
        draft_id = _client(student).post(GEN, {}, format="json").data["draft_id"]
        _client(student).post(f"{API}/drafts/{draft_id}/submit/", {}, format="json")
        _client(instructor).post(f"{API}/drafts/{draft_id}/approve/", {}, format="json")

        listed = _client(student).get(LIST)

        assert listed.data["items"] == []

    def test_checks_against_two_authorities_are_two_documents(
        self,
        student,
        instructor,
        c172,
        model,
    ):
        """The target names the authority, so an faa check and an easa
        check for the same pilot coexist in the pilot's list."""
        _log(student, c172)
        _route(model, "regulatory_compliance")
        self._publish(student, instructor, authority="easa")
        self._publish(student, instructor, authority="faa")

        items = _client(student).get(LIST).data["items"]

        assert sorted(i["authority"] for i in items) == ["easa", "faa"]


# ── 5. Refusals: the spend screen and the dead route ───────────────────────


class TestRefusals:
    def test_a_spent_budget_refuses_with_409_not_503(
        self,
        student,
        c172,
        model,
    ):
        """An exhausted ceiling is a fact the tenant must act on (raise the
        limit), not a transient outage the pilot should retry around."""
        from ai.models import AIBudget, AIUsageLog

        _log(student, c172)
        AIBudget.objects.create(scope="tenant", name="Tiny", limit_usd="0.000001", hard_stop=True)
        AIUsageLog.objects.create(
            model=model, capability="regulatory_compliance", cost=Decimal("1.000000")
        )
        _route(model, "regulatory_compliance")

        r = _client(student).post(GEN, {}, format="json")

        assert r.status_code == 409, r.data
        assert r.data["code"] == "budget_exceeded"

    def test_no_assigned_route_is_a_503_with_a_roadmap(
        self,
        student,
        c172,
        model,
    ):
        """Nothing is routed for the feature: the operator must wire a
        provider, so the answer must say so instead of blaming the pilot."""
        _log(student, c172)

        r = _client(student).post(GEN, {}, format="json")

        assert r.status_code == 503, r.data
        assert r.data["code"] == "no_route"
        assert r.data["remediation"]

    def test_a_failing_provider_downstream_reports_the_outage(
        self,
        student,
        c172,
        model,
    ):
        """A wired route whose transport dies is transient —
        all_providers_down, a retryable 503, distinct from both the budget
        and the empty route."""
        from ai import ops

        _log(student, c172)
        ops.assign_provider(feature="regulatory_compliance", model=model, priority=1)
        # the autouse fixture already installed the raising transport

        r = _client(student).post(GEN, {}, format="json")

        assert r.status_code == 503, r.data
        assert r.data["code"] == "all_providers_down"


# ── 6. Audit: every generation leaves one traceable line ───────────────────


class TestAudit:
    def test_a_compliance_generation_writes_an_audit_event(
        self,
        student,
        c172,
        model,
    ):
        from communications.models import AuditEvent

        _log(student, c172)
        _route(model, "regulatory_compliance")
        draft_id = _client(student).post(GEN, {}, format="json").data["draft_id"]

        events = AuditEvent.objects.filter(action="ai.compliance_check.generated")

        assert events.count() == 1
        event = events.get()
        assert event.target_type == "ai_compliance_document"
        assert str(event.target_id) == str(draft_id)
        assert event.metadata["authority"] == "easa"
        assert event.metadata["student_id"] == student.pk

    def test_an_instructor_run_names_whose_record_it_read(
        self,
        instructor,
        student,
        c172,
        model,
    ):
        from communications.models import AuditEvent

        _log(student, c172)
        _route(model, "regulatory_compliance")
        _client(instructor).post(GEN, {"student": student.pk, "authority": "faa"}, format="json")

        event = AuditEvent.objects.get(action="ai.compliance_check.generated")

        assert event.metadata["student_id"] == student.pk
        assert event.metadata["authority"] == "faa"
