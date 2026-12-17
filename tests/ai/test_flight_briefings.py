"""
Sprint 30 — AI-generated flight briefings and AI-powered flight debriefs
(Mapping doc rows #35–36).

The properties pinned here are the ones that make these features safe on
top of a regulated training record:

* a briefing is grounded in the pilot's own record, and refused *before*
  spend when there is nothing to ground on (§Grounding);
* authorisation is the training-record rule, not a parallel one — a
  student reads their own record, training staff their students' (§Access);
* a debrief is grounded in one named log entry, which must belong to the
  named pilot (§Debrief);
* remark PII is redacted before a provider ever sees the material
  (§Redaction);
* nothing reaches the pilot until the Sprint 18 review desk approves and
  publishes the draft, and one pilot's published list never contains
  another's (§Lifecycle);
* budget exhaustion, a dead provider chain and a missing route are
  distinguishable facts (§Refusals); and every generation is audited
  (§Audit).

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

BRIEF_GEN = f"{API}/flight/briefings/generate/"
BRIEF_LIST = f"{API}/flight/briefings/"
DEBRIEF_GEN = f"{API}/flight/debriefs/generate/"
DEBRIEF_LIST = f"{API}/flight/debriefs/"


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


def _saying(text="Briefing text written by the mock provider."):
    from ai.ops import AICompletion

    def _call(model, prompt, input_content, context):
        return AICompletion(text=text, input_tokens=800, output_tokens=200)

    return _call


def _route(model, feature="flight_briefing", transport=None):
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


def _log(
    student,
    aircraft,
    *,
    minutes=90,
    kind="flight",
    day_offset=-1,
    scenario="",
    remarks="",
    instructor=None,
    stage=None,
):
    from aviation.models import FlightLogEntry

    return FlightLogEntry.objects.create(
        student=student,
        aircraft_type=aircraft,
        kind=kind,
        duration_minutes=minutes,
        date=timezone.localdate() + timedelta(days=day_offset),
        scenario=scenario,
        remarks=remarks,
        instructor=instructor,
        stage=stage,
    )


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clean_own_rows(db):
    """Own-rows cleanup, like every aviation suite: the shared ``test``
    schema must not keep our log entries, checks, users or drafts."""
    yield
    from academic.models.institution import Institution
    from accounts.models import CustomUser
    from ai.models import AIContentDraft, AIDraftEvent
    from aviation.models import AircraftType, FlightLogEntry, TrainingCheck
    from communications.models import AuditEvent

    ours = Institution.objects.filter(name__startswith="FlightAI Academy")
    FlightLogEntry.objects.filter(aircraft_type__institution__in=ours).delete()
    TrainingCheck.objects.filter(student__email__startswith="flai").delete()
    AircraftType.objects.filter(institution__in=ours).delete()
    ours.delete()
    events = AIDraftEvent.objects.filter(draft__kind__in=("flight_briefing", "flight_debrief"))
    AIContentDraft.objects.filter(kind__in=("flight_briefing", "flight_debrief")).delete()
    events.delete()
    AuditEvent.objects.filter(action__startswith="ai.flight_").delete()
    CustomUser.objects.filter(email__startswith="flai").delete()


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"FlightAI Academy {uuid.uuid4().hex[:6]}",
        short_name=f"FAI{uuid.uuid4().hex[:4]}",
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
    return _user("flaistudent")


@pytest.fixture
def other_student(db):
    return _user("flaiother")


@pytest.fixture
def instructor(db):
    return _user("flaiinstructor", "instructor")


@pytest.fixture
def second_instructor(db):
    return _user("flaireviewer", "instructor")


@pytest.fixture
def model():
    from ai.models import AIModel

    return AIModel.objects.create(
        provider="openai",
        model_id="gpt-4o",
        display_name="GPT-4o",
        version="1",
        capabilities=["flight_briefing"],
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


# ── 1. Briefings: generation and access ────────────────────────────────────


class TestBriefingGeneration:
    def test_a_student_drafts_a_briefing_from_their_own_record(
        self,
        student,
        c172,
        model,
    ):
        _log(student, c172, scenario="Pattern work, two touch-and-gos")
        _route(model, "flight_briefing")

        r = _client(student).post(BRIEF_GEN, {}, format="json")

        assert r.status_code == 201
        assert r.data["status"] == "draft"
        assert r.data["kind"] == "flight_briefing"
        assert r.data["text"]
        assert r.data["target"]["student_id"] == student.pk
        assert r.data["model_name"] == "GPT-4o"

    def test_the_draft_exists_in_the_review_desk_not_the_pilots_list(
        self,
        student,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "flight_briefing")
        _client(student).post(BRIEF_GEN, {}, format="json")

        listed = _client(student).get(BRIEF_LIST)

        assert listed.status_code == 200
        assert listed.data["items"] == []

    def test_a_student_cannot_brief_another_students_record(
        self,
        student,
        other_student,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "flight_briefing")

        r = _client(other_student).post(BRIEF_GEN, {"student": student.pk}, format="json")

        assert r.status_code == 403
        assert r.data["code"] == "not_permitted"

    def test_an_instructor_can_draft_a_briefing_for_a_student(
        self,
        instructor,
        student,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "flight_briefing")

        r = _client(instructor).post(BRIEF_GEN, {"student": student.pk}, format="json")

        assert r.status_code == 201
        assert r.data["target"]["student_id"] == student.pk

    def test_an_empty_record_refuses_before_any_provider_spend(
        self,
        student,
        model,
    ):
        from ai.models import AIUsageLog

        _route(model, "flight_briefing")

        r = _client(student).post(BRIEF_GEN, {}, format="json")

        assert r.status_code == 409
        assert r.data["code"] == "empty_record"
        assert AIUsageLog.objects.count() == 0


# ── 2. Grounding ────────────────────────────────────────────────────────────


class TestGrounding:
    def test_the_briefing_prompt_carries_the_record_not_general_knowledge(
        self,
        student,
        c172,
        model,
    ):
        from ai import ops

        _log(
            student,
            c172,
            minutes=75,
            scenario="Crosswind circuits",
            remarks="Smooth landings today",
        )
        _route(model, "flight_briefing")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        _client(student).post(BRIEF_GEN, {}, format="json")

        prompt = seen[0]["prompt"]
        assert "TRAINING DATA" in prompt
        assert "RECENT FLIGHT LOG ENTRIES" in prompt
        assert "Crosswind" in prompt
        assert "Do not certify or sign anything" in prompt

    def test_the_debrief_is_grounded_in_one_named_session(
        self,
        student,
        c172,
        model,
    ):
        from ai import ops

        _route(model, "flight_debrief")
        _call, seen = _capture_transport()
        ops.set_transport(_call)
        entry = _log(student, c172, minutes=55, scenario="Night circuit, full-stop landings")

        r = _client(student).post(DEBRIEF_GEN, {"flight_log": entry.pk}, format="json")

        assert r.status_code == 201
        assert "SESSION DATA" in seen[0]["prompt"]
        assert "Night circuit" in seen[0]["input"]
        assert r.data["target"]["flight_log_id"] == entry.pk

    def test_the_debrief_prompt_forbids_invented_facts(
        self,
        student,
        c172,
        model,
    ):
        from ai import ops

        entry = _log(student, c172)
        _route(model, "flight_debrief")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        _client(student).post(DEBRIEF_GEN, {"flight_log": entry.pk}, format="json")

        assert "do not invent weather" in seen[0]["prompt"]
        assert "Do not certify" in seen[0]["prompt"]


# ── 3. Debrief ownership ────────────────────────────────────────────────────


class TestDebriefOwnership:
    def test_a_debrief_needs_a_flight_log_to_name(self, student, model):
        _route(model, "flight_debrief")

        r = _client(student).post(DEBRIEF_GEN, {}, format="json")

        assert r.status_code == 400
        assert r.data["code"] == "no_flight_log"

    def test_another_students_entry_is_404_even_for_the_pilot_themselves(
        self,
        student,
        other_student,
        c172,
        model,
    ):
        """A debrief grounded in a flight the student never flew is a
        wrong-record bug — it must read as 404, not leak the entry."""
        foreign = _log(other_student, c172)
        _route(model, "flight_debrief")

        r = _client(student).post(DEBRIEF_GEN, {"flight_log": foreign.pk}, format="json")

        assert r.status_code == 404
        assert r.data["code"] == "no_flight_log"

    def test_an_instructor_can_debrief_a_students_flight(
        self,
        instructor,
        student,
        c172,
        model,
    ):
        entry = _log(student, c172)
        _route(model, "flight_debrief")

        r = _client(instructor).post(
            DEBRIEF_GEN, {"student": student.pk, "flight_log": entry.pk}, format="json"
        )

        assert r.status_code == 201
        assert r.data["target"]["flight_log_id"] == entry.pk


# ── 4. Redaction ────────────────────────────────────────────────────────────


class TestRedaction:
    def test_remark_pii_never_reaches_the_provider(
        self,
        student,
        c172,
        model,
    ):
        from ai import ops

        _log(student, c172, remarks="Call sarah.student@example.com")
        _route(model, "flight_briefing")
        _call, seen = _capture_transport()
        ops.set_transport(_call)

        r = _client(student).post(BRIEF_GEN, {}, format="json")

        assert r.status_code == 201
        assert "sarah.student@example.com" not in seen[0]["input"]
        assert "[email]" in seen[0]["input"]
        assert r.data["redactions"] >= 1


# ── 5. Lifecycle: draft → review → publish → visible ───────────────────────


class TestLifecycle:
    def _publish(self, student, instructor, client=None):
        """Generate as the student, then walk the review desk."""
        client = _client(student)
        draft_id = client.post(BRIEF_GEN, {}, format="json").data["draft_id"]
        _client(student).post(f"{API}/drafts/{draft_id}/submit/", {}, format="json")
        approve = _client(instructor).post(f"{API}/drafts/{draft_id}/approve/", {}, format="json")
        assert approve.status_code == 200, approve.data
        published = _client(instructor).post(f"{API}/drafts/{draft_id}/publish/", {}, format="json")
        assert published.status_code == 200, published.data
        return draft_id

    def test_a_published_briefing_reaches_only_that_pilot(
        self,
        student,
        other_student,
        instructor,
        c172,
        model,
    ):
        _log(student, c172)
        _route(model, "flight_briefing")
        self._publish(student, instructor)

        mine = _client(student).get(BRIEF_LIST).data["items"]
        theirs = _client(other_student).get(BRIEF_LIST).data["items"]

        assert len(mine) == 1
        assert mine[0]["kind"] == "flight_briefing"
        assert mine[0]["text"]
        assert other_student not in [item.get("id") for item in mine]
        assert theirs == []

    def test_the_requester_cannot_approve_their_own_briefing(
        self,
        instructor,
        student,
        c172,
        model,
    ):
        """The second-pair-of-eyes rule does not stop at students."""
        _log(student, c172)
        _route(model, "flight_briefing")
        draft_id = (
            _client(instructor)
            .post(BRIEF_GEN, {"student": student.pk}, format="json")
            .data["draft_id"]
        )
        _client(instructor).post(f"{API}/drafts/{draft_id}/submit/", {}, format="json")

        r = _client(instructor).post(f"{API}/drafts/{draft_id}/approve/", {}, format="json")

        assert r.status_code == 403

    def test_a_draft_listed_before_publication_stays_empty(
        self,
        student,
        instructor,
        c172,
        model,
    ):
        """Only publication moves a document into the pilot's list — an
        approval alone is still not the student's to read."""
        _log(student, c172)
        _route(model, "flight_briefing")
        draft_id = _client(student).post(BRIEF_GEN, {}, format="json").data["draft_id"]
        _client(student).post(f"{API}/drafts/{draft_id}/submit/", {}, format="json")
        _client(instructor).post(f"{API}/drafts/{draft_id}/approve/", {}, format="json")

        listed = _client(student).get(BRIEF_LIST)

        assert listed.data["items"] == []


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
            model=model, capability="flight_briefing", cost=Decimal("1.000000")
        )
        _route(model, "flight_briefing")

        r = _client(student).post(BRIEF_GEN, {}, format="json")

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

        r = _client(student).post(BRIEF_GEN, {}, format="json")

        assert r.status_code == 503, r.data
        assert r.data["code"] == "no_route"
        assert r.data["remediation"]

    def test_a_failing_provider_downstream_reports_the_outage(
        self,
        student,
        c172,
        model,
    ):
        """A wired route whose transport dies is transient — all_providers_down,
        a retryable 503, distinct from both the budget and the empty route."""
        from ai import ops

        _log(student, c172)
        ops.assign_provider(feature="flight_briefing", model=model, priority=1)
        # the autouse fixture already installed the raising transport

        r = _client(student).post(BRIEF_GEN, {}, format="json")

        assert r.status_code == 503, r.data
        assert r.data["code"] == "all_providers_down"


# ── 6. Audit: every generation leaves one traceable line ───────────────────


class TestAudit:
    def test_a_briefing_generation_writes_an_audit_event(
        self,
        student,
        c172,
        model,
    ):
        from communications.models import AuditEvent

        _log(student, c172, scenario="Crosswind circuits")
        _route(model, "flight_briefing")
        draft_id = _client(student).post(BRIEF_GEN, {}, format="json").data["draft_id"]

        events = AuditEvent.objects.filter(action="ai.flight_briefing.generated")

        assert events.count() == 1
        event = events.get()
        assert event.target_type == "ai_flight_document"
        assert str(event.target_id) == str(draft_id)

    def test_a_debrief_generation_names_the_session_it_grounded_on(
        self,
        student,
        instructor,
        c172,
        model,
    ):
        from communications.models import AuditEvent

        entry = _log(student, c172, scenario="Stall series, recovered clean")
        _route(model, "flight_debrief")
        _client(student).post(DEBRIEF_GEN, {"flight_log": entry.pk}, format="json")

        event = AuditEvent.objects.get(action="ai.flight_debrief.generated")

        assert event.metadata["flight_log_id"] == entry.pk
