"""
Sprint 18 — the API surface.

What these tests are actually for is the **translation table**. The engine
tests already prove the rules; these prove that the rules reach HTTP with the
right status code, because a refusal that arrives as a 500 or as a 200 with an
empty body is a refusal the client cannot act on.

The distinctions pinned here:

* 403 — the actor (a student calling the generator, a non-admin re-routing);
* 404 — the thing is not there or is not yours;
* 409 — the state refused it (budget ceiling, publish-before-approve);
* 503 — every provider is down, so a caller can back off.

And the one that matters most: ``/api/ai/content/`` returns only published,
latest, AI-labelled drafts — the endpoint a student's browser actually calls.
"""

from __future__ import annotations

import json
import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

TEST_PASSWORD = "Str0ngPass!2345"
API = "/api/ai"
# A stable test host: absolute-URL building and host-sensitive middleware
# expect a known domain, and an unmatched host is a 404 before any view runs.
TEST_DOMAIN = "test.localhost"


def _make_user(prefix, role):
    from accounts.models import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD, first_name=prefix.title(), last_name="Tester",
        role=role, is_active=True,
    )


def _course_reviewer(world, prefix):
    """An instructor who staffs the world's offering.

    Scoped oversight (28 Dec 2026): a colleague instructor may approve
    a draft on an offering they staff, but not by draft ID alone.
    """
    from academic.models import TeachingAssignment

    reviewer = _make_user(prefix, "instructor")
    TeachingAssignment.objects.create(
        user=reviewer, offering=world["offering"], role="instructor")
    return reviewer


def _client_for(user) -> APIClient:
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def world(db):
    from academic.models import CourseOffering
    from academic.models import Course as CourseModel
    from academic.models import CourseModule, ContentItem, TeachingAssignment
    from academic.models.institution import AcademicSession, Institution, Term

    institution = Institution.objects.create(name="Aiato Aviation University")
    course = CourseModel.objects.create(code="CS101",
                                        title="Introduction to Programming",
                                        institution=institution, credits=3)
    session = AcademicSession.objects.create(
        institution=institution, name="AY 2026-2027", code="AY2627",
        start_date=date(2026, 9, 1), end_date=date(2027, 8, 31))
    term = Term.objects.create(
        session=session, name="Autumn 2026", code="A26",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 20))
    offering = CourseOffering.objects.create(course=course, term=term, section="01",
                                             status="open")
    module = CourseModule.objects.create(course=course, title="Week 1",
                                          order=1, is_published=True)
    item = ContentItem.objects.create(
        module=module, title="What is a recursive function",
        body="A recursive function calls itself on a smaller input until it "
             "reaches a base case. Every recursive function needs a base case.",
        order=1, is_published=True)

    instructor = _make_user("apiinstructor", "instructor")
    TeachingAssignment.objects.create(user=instructor, offering=offering,
                                      role="instructor")
    # AI ops are permission-gated (28 Dec 2026): institution_admin
    # holds ai.providers.manage / ai.budget.manage / ai.audit.view.
    admin = _make_user("apiadmin", "institution_admin")
    student = _make_user("apistudent", "student")

    from academic.models import Enrollment

    Enrollment.objects.create(student=student, course_offering=offering,
                              status="active")

    return {"institution": institution, "course": course, "offering": offering,
            "module": module, "item": item, "instructor": instructor,
            "admin": admin, "student": student}


@pytest.fixture
def model(db):
    from ai.models import AIModel

    return AIModel.objects.create(
        provider="openai", model_id="gpt-4o", display_name="GPT-4o", version="1",
        capabilities=["writing_scoring"], deployment_status="production",
        cost_per_1k_input_tokens="0.010000", cost_per_1k_output_tokens="0.030000",
    )


@pytest.fixture(autouse=True)
def no_real_transport():
    from ai import ops

    def _boom(*a, **k):
        raise ops.ProviderFailed("no transport installed for this test")

    ops.set_transport(_boom)
    yield
    ops.set_transport(None)


def _serve(payload):
    from ai import ops

    def _call(model, prompt, input_content, context):
        return ops.AICompletion(text=json.dumps(payload), input_tokens=100,
                                output_tokens=50)

    ops.set_transport(_call)


def _course_structure(weeks=2):
    return {
        "title": "Intro to Programming",
        "summary": "A first course.",
        "outcomes": [{"text": "Write a recursive function", "bloom": "create"}],
        "modules": [{"title": f"Week {n}", "week": n, "summary": "Material.",
                     "outcomes": ["Write a recursive function"]}
                    for n in range(1, weeks + 1)],
    }


# ── Feature routes (task 1) ──────────────────────────────────────────────────

class TestFeatureRoutesApi:
    def test_an_admin_can_point_a_feature_at_a_model(self, world, model):
        client = _client_for(world["admin"])

        response = client.post(f"{API}/feature-routes/", {
            "feature": "tutor", "model": model.pk, "priority": 1,
        }, format="json")

        assert response.status_code == 201, response.data
        assert response.data["feature"] == "tutor"
        assert response.data["model_display"] == "GPT-4o"

    def test_an_instructor_cannot_re_route_a_feature(self, world, model):
        """
        A route is a statement about institutional approval. If an instructor
        could change it, the mapping would certify itself.
        """
        client = _client_for(world["instructor"])

        response = client.post(f"{API}/feature-routes/", {
            "feature": "tutor", "model": model.pk, "priority": 1,
        }, format="json")

        assert response.status_code == 403
        assert response.data["code"] == "forbidden"

    def test_reading_the_routes_is_open_to_any_signed_in_user(self, world, model):
        from ai.models import AIFeatureRoute

        AIFeatureRoute.objects.create(feature="tutor", model=model, priority=1)

        response = _client_for(world["student"]).get(f"{API}/feature-routes/")

        assert response.status_code == 200
        assert len(response.data) == 1

    def test_the_feature_list_names_the_vocabulary_with_chain_lengths(self, world):
        response = _client_for(world["admin"]).get(f"{API}/feature-routes/features/")

        assert response.status_code == 200
        features = {f["feature"]: f for f in response.data["features"]}
        assert "tutor" in features
        assert "AI tutor" in features["tutor"]["label"]
        assert features["tutor"]["models"] == 0

    def test_anonymous_cannot_reach_the_routes(self, db):
        anonymous = APIClient(SERVER_NAME=TEST_DOMAIN)
        assert anonymous.get(f"{API}/feature-routes/").status_code in (401, 403)


# ── Budgets and cost reporting (task 2) ──────────────────────────────────────

class TestBudgetsApi:
    def test_an_admin_creates_a_budget_and_the_serializer_reports_spend(
        self, world,
    ):
        client = _client_for(world["admin"])

        created = client.post(f"{API}/budgets/", {
            "scope": "institution", "name": "Monthly cap", "limit_usd": "100.000000",
            "warning_threshold": "0.80", "hard_stop": True,
        }, format="json")
        assert created.status_code == 201, created.data

        detail = client.get(f"{API}/budgets/{created.data['id']}/")
        assert detail.data["spend_usd"] == "0.000000"
        assert detail.data["pct_used"] == 0

    def test_an_instructor_cannot_create_a_budget(self, world):
        response = _client_for(world["instructor"]).post(f"{API}/budgets/", {
            "scope": "institution", "name": "Mine", "limit_usd": "10.000000",
        }, format="json")

        assert response.status_code == 403

    def test_the_spend_action_shows_what_is_left(self, world, model):
        from ai.models import AIBudget, AIUsageLog

        budget = AIBudget.objects.create(scope="institution", name="Monthly",
                                         limit_usd="10.000000")
        AIUsageLog.objects.create(model=model, capability="tutor",
                                  cost="2.500000", course_offering=world["offering"])

        response = _client_for(world["admin"]).get(f"{API}/budgets/{budget.pk}/spend/")

        assert response.data["spend_usd"] == "2.500000"
        assert response.data["remaining_usd"] == "7.500000"
        assert response.data["pct_used"] == 25

    def test_the_cost_report_is_admin_only(self, world, model):
        """28 Dec 2026: AI spend is ai.budget.manage / ai.audit.view —
        instructor and student both get a plain 403."""
        from ai.models import AIUsageLog

        AIUsageLog.objects.create(model=model, capability="tutor",
                                  cost="3.000000")

        admin = _client_for(world["admin"]).get(f"{API}/budgets/cost-report/")
        assert admin.status_code == 200, admin.data
        assert admin.data["total_usd"] == "3.000000"
        assert admin.data["rows"][0]["feature"] == "tutor"

        instructor = _client_for(world["instructor"]).get(
            f"{API}/budgets/cost-report/")
        assert instructor.status_code == 403

        student = _client_for(world["student"]).get(f"{API}/budgets/cost-report/")
        assert student.status_code == 403

    def test_a_breach_is_reported_as_409_not_403(self, world, model):
        from ai.models import AIBudget, AIUsageLog

        client = _client_for(world["instructor"])
        from ai import ops

        ops.assign_provider(feature="assessment_generation", model=model, priority=1)
        AIBudget.objects.create(scope="institution", name="Tiny", limit_usd="0.000001",
                                hard_stop=True)
        # A ceiling of one microdollar is not a breach on its own — a call has
        # to *arrive* to breach it, so there is recorded spend first.
        AIUsageLog.objects.create(model=model, capability="assessment_generation",
                                  cost="1.000000")
        _serve({"rubric": {"criteria": [{"name": "Right", "weight": 1.0,
                                         "descriptor": "d"}]},
                "questions": [{"kind": "short_answer", "prompt": "Q?",
                               "bloom": "apply", "difficulty": "intermediate",
                               "outcome": "Write a recursive function",
                               "mark_scheme": "m", "marks": 1}]})

        response = client.post(f"{API}/generate/assessment/", {
            "course_offering": world["offering"].pk,
            "outcomes": ["Write a recursive function"], "count": 1,
        }, format="json")

        assert response.status_code == 409, response.data
        assert response.data["code"] == "budget_exceeded"
        assert response.data["remediation"]["action"] == "raise_budget"


# ── Incidents (task 3) ───────────────────────────────────────────────────────

class TestIncidentsApi:
    def test_every_provider_down_is_503_so_a_caller_can_back_off(
        self, world, model,
    ):
        from ai import ops

        ops.assign_provider(feature="course_design", model=model, priority=1)

        def _dead(m, p, i, c):
            raise ops.ProviderFailed("down")

        ops.set_transport(_dead)

        response = _client_for(world["instructor"]).post(f"{API}/design/course/", {
            "course_offering": world["offering"].pk, "brief": "A first course.",
            "weeks": 2,
        }, format="json")

        assert response.status_code == 503, response.data
        assert response.data["code"] == "all_providers_down"

    def test_an_unrouted_feature_is_503_with_a_remediation(self, world):
        response = _client_for(world["instructor"]).post(f"{API}/design/course/", {
            "course_offering": world["offering"].pk, "brief": "A first course.",
            "weeks": 2,
        }, format="json")

        assert response.status_code == 503
        assert response.data["code"] == "no_route"
        assert response.data["remediation"]["action"] == "assign_provider"

    def test_staff_read_the_incident_log(self, world, model):
        from ai.models import AIIncident

        AIIncident.objects.create(feature="tutor", provider="openai",
                                  model_id="gpt-4o", error="timeout",
                                  resolved_by="failover", served_by="Claude")

        response = _client_for(world["admin"]).get(f"{API}/incidents/")

        assert response.status_code == 200
        assert response.data[0]["resolved_by"] == "failover"

    def test_a_student_gets_a_403_not_an_empty_incident_log(self, world):
        """
        28 Dec 2026 ruling: incidents are an ai.audit.view surface.
        A plain 403 is the honest answer — an empty list would claim
        "nothing has gone wrong" to someone who may not know.
        """
        from ai.models import AIIncident

        AIIncident.objects.create(feature="tutor", provider="openai", error="timeout")

        response = _client_for(world["student"]).get(f"{API}/incidents/")

        assert response.status_code == 403
        instructor = _client_for(world["instructor"]).get(f"{API}/incidents/")
        assert instructor.status_code == 403

    def test_the_summary_separates_recovered_from_degraded(self, world):
        from ai.models import AIIncident

        AIIncident.objects.create(feature="tutor", provider="openai", error="t",
                                  resolved_by="failover", served_by="Claude")
        AIIncident.objects.create(feature="tutor", provider="anthropic", error="d",
                                  resolved_by="degraded", all_providers_down=True)

        response = _client_for(world["admin"]).get(f"{API}/incidents/summary/")

        assert response.data["recovered_by_failover"] == 1
        assert response.data["degraded"] == 1


# ── The approval desk (task 8) ───────────────────────────────────────────────

class TestDraftsApi:
    def _draft(self, world, **kwargs):
        from ai.models import AIContentDraft

        return AIContentDraft.objects.create(
            course_offering=world["offering"],
            kind=kwargs.pop("kind", "assessment"),
            title=kwargs.pop("title", "Proposed bank"),
            body=kwargs.pop("body", {"questions": []}),
            **kwargs,
        )

    def test_publishing_before_approval_is_409_with_the_remediation(self, world):
        draft = self._draft(world, requested_by=world["instructor"])

        response = _client_for(world["instructor"]).post(
            f"{API}/drafts/{draft.pk}/publish/", {}, format="json")

        assert response.status_code == 409
        assert response.data["code"] == "not_approved"
        assert response.data["remediation"] == {"action": "approve"}

    def test_self_approval_is_allowed_and_audited(self, world):
        """27 Dec 2026 ruling: the requester may approve their own draft."""
        from ai.models import AIDraftEvent

        draft = self._draft(world, requested_by=world["instructor"],
                            status="in_review")

        response = _client_for(world["instructor"]).post(
            f"{API}/drafts/{draft.pk}/approve/", {}, format="json")

        assert response.status_code == 200
        assert response.data["status"] == "approved"
        event = AIDraftEvent.objects.filter(
            draft=draft, action="approved").latest("pk")
        assert event.actor_id == world["instructor"].pk
        assert event.detail == "self-approved"

    def test_a_student_cannot_approve_anything(self, world):
        draft = self._draft(world, status="in_review")

        response = _client_for(world["student"]).post(
            f"{API}/drafts/{draft.pk}/approve/", {}, format="json")

        assert response.status_code == 403
        assert response.data["code"] == "not_reviewer"

    def test_the_full_lifecycle_walks_over_the_api(self, world):
        draft = self._draft(world, requested_by=world["instructor"])
        requester = _client_for(world["instructor"])
        reviewer = _client_for(_course_reviewer(world, "apireviewer"))

        assert requester.post(f"{API}/drafts/{draft.pk}/submit/",
                              {}, format="json").status_code == 200
        assert reviewer.post(f"{API}/drafts/{draft.pk}/approve/",
                             {}, format="json").status_code == 200
        published = reviewer.post(f"{API}/drafts/{draft.pk}/publish/",
                                  {}, format="json")

        assert published.status_code == 200
        assert published.data["status"] == "published"
        assert published.data["visible_to_student"] is True

    def test_revising_over_the_api_creates_a_superseding_version(self, world):
        draft = self._draft(world, requested_by=world["instructor"])

        response = _client_for(world["instructor"]).post(
            f"{API}/drafts/{draft.pk}/revise/",
            {"body": {"questions": [{"prompt": "Better question?"}]}}, format="json")

        assert response.status_code == 201
        assert response.data["version"] == 2
        assert response.data["parent"] == draft.pk

    def test_revising_without_a_json_body_is_400(self, world):
        draft = self._draft(world)

        response = _client_for(world["instructor"]).post(
            f"{API}/drafts/{draft.pk}/revise/", {"body": "just a string"},
            format="json")

        assert response.status_code == 400
        assert response.data["code"] == "no_body"

    def test_the_desk_shows_the_ai_label_and_the_approver(self, world):
        draft = self._draft(world, requested_by=world["instructor"],
                            model_name="GPT-4o", provider_name="openai")
        reviewer = _course_reviewer(world, "apireviewer2")
        requester = _client_for(world["instructor"])
        requester.post(f"{API}/drafts/{draft.pk}/submit/", {}, format="json")
        _client_for(reviewer).post(f"{API}/drafts/{draft.pk}/approve/",
                                   {}, format="json")

        detail = _client_for(world["admin"]).get(f"{API}/drafts/{draft.pk}/")

        assert detail.data["is_ai_generated"] is True
        assert detail.data["model_name"] == "GPT-4o"
        assert "Apireviewer2" in detail.data["approved_by_name"]

    def test_history_returns_every_version_and_every_event(self, world):
        draft = self._draft(world, requested_by=world["instructor"])
        client = _client_for(world["instructor"])
        client.post(f"{API}/drafts/{draft.pk}/revise/",
                    {"body": {"questions": ["v2"]}}, format="json")

        response = client.get(f"{API}/drafts/{draft.pk}/history/")

        assert response.status_code == 200
        assert [v["version"] for v in response.data["versions"]] == [2, 1]
        assert response.data["versions"][0]["id"] != draft.pk
        assert any(e["action"] == "revised" for e in response.data["events"])

    def test_the_diff_shows_what_changed_since_the_previous_version(self, world):
        draft = self._draft(world, requested_by=world["instructor"],
                            body={"questions": ["original"]})
        client = _client_for(world["instructor"])
        client.post(f"{API}/drafts/{draft.pk}/revise/",
                    {"body": {"questions": ["rewritten"]}}, format="json")

        response = client.get(f"{API}/drafts/{draft.pk}/diff/")

        assert response.data["changed"] is True
        assert response.data["fields_changed"] == ["body"]
        assert response.data["text_diff"]

    def test_a_draft_with_no_earlier_version_says_so_rather_than_erroring(self, world):
        # Own draft: the desk is own-only for instructors (28 Dec 2026).
        draft = self._draft(world, requested_by=world["instructor"])

        response = _client_for(world["instructor"]).get(f"{API}/drafts/{draft.pk}/diff/")

        assert response.status_code == 200
        assert response.data["changed"] is False
        assert "no earlier version" in response.data["note"]

    def test_diff_against_an_unknown_version_is_404(self, world):
        draft = self._draft(world, requested_by=world["instructor"])

        response = _client_for(world["instructor"]).get(
            f"{API}/drafts/{draft.pk}/diff/?against=999999")

        assert response.status_code == 404
        assert response.data["code"] == "no_such_version"

    def test_a_draft_you_asked_for_is_yours_to_read(self, world):
        draft = self._draft(world, requested_by=world["instructor"])

        mine = _client_for(world["instructor"]).get(f"{API}/drafts/{draft.pk}/")
        theirs = _client_for(world["student"]).get(f"{API}/drafts/{draft.pk}/")

        assert mine.status_code == 200
        assert theirs.status_code == 404


# ── The student-facing read path ─────────────────────────────────────────────

class TestStudentContentApi:
    def _publish(self, world, **kwargs):
        from ai import drafts

        requester = kwargs.pop("requester", None) or world["instructor"]
        reviewer = kwargs.pop("reviewer", None) or _course_reviewer(world, "apipub")
        draft = drafts.create_draft(kind="assessment", body={"questions": ["Q1"]},
                                    actor=requester, course_offering=world["offering"])
        drafts.submit_for_review(actor=requester, draft=draft)
        drafts.approve(actor=reviewer, draft=draft)
        return drafts.publish(actor=reviewer, draft=draft)

    def test_nothing_appears_to_a_student_before_publication(self, world):
        from ai import drafts

        drafts.create_draft(kind="assessment", body={"questions": ["Q1"]},
                            actor=world["instructor"],
                            course_offering=world["offering"])

        response = _client_for(world["student"]).get(
            f"{API}/content/?course_offering={world['offering'].pk}")

        assert response.status_code == 200
        assert response.data["items"] == []

    def test_a_published_draft_appears_labelled_and_attributed(self, world):
        from ai import drafts

        draft = drafts.create_draft(kind="assessment", body={"questions": ["Q1"]},
                                    actor=world["instructor"],
                                    course_offering=world["offering"],
                                    model_name="GPT-4o", provider="openai")
        reviewer = _course_reviewer(world, "apipub2")
        drafts.submit_for_review(actor=world["instructor"], draft=draft)
        drafts.approve(actor=reviewer, draft=draft)
        drafts.publish(actor=reviewer, draft=draft)

        response = _client_for(world["student"]).get(
            f"{API}/content/?kind=assessment&course_offering={world['offering'].pk}")

        assert len(response.data["items"]) == 1
        item = response.data["items"][0]
        assert item["is_ai_generated"] is True
        assert item["model_name"] == "GPT-4o"
        assert "Apipub2" in item["approved_by"]

    def test_a_rejected_draft_never_appears(self, world):
        from ai import drafts

        requester = world["instructor"]
        draft = drafts.create_draft(kind="assessment", body={"questions": ["Q1"]},
                                    actor=requester,
                                    course_offering=world["offering"])
        drafts.submit_for_review(actor=requester, draft=draft)
        reviewer = _course_reviewer(world, "apipub3")
        drafts.reject(actor=reviewer, draft=draft, reason="Off the syllabus.")

        response = _client_for(world["student"]).get(f"{API}/content/?kind=assessment")

        assert response.data["items"] == []

    def test_a_superseded_version_does_not_appear_alongside_the_current_one(
        self, world,
    ):
        from ai import drafts

        requester = world["instructor"]
        reviewer = _course_reviewer(world, "apipub4")
        draft = drafts.create_draft(kind="assessment", body={"questions": ["v1"]},
                                    actor=requester,
                                    course_offering=world["offering"])
        v2 = drafts.revise(actor=requester, draft=draft,
                           body={"questions": ["v2"]})
        drafts.submit_for_review(actor=requester, draft=v2)
        drafts.approve(actor=reviewer, draft=v2)
        drafts.publish(actor=reviewer, draft=v2)

        response = _client_for(world["student"]).get(f"{API}/content/?kind=assessment")

        assert [i["id"] for i in response.data["items"]] == [v2.pk]


# ── Tutor endpoints (task 4) ─────────────────────────────────────────────────

class TestTutorApi:
    def test_asking_without_an_offering_is_400(self, world):
        response = _client_for(world["student"]).post(f"{API}/tutor/ask/", {
            "question": "What is a recursive function?",
        }, format="json")

        assert response.status_code == 400
        assert response.data["code"] == "no_offering"

    def test_asking_about_an_unknown_offering_is_404(self, world):
        response = _client_for(world["student"]).post(f"{API}/tutor/ask/", {
            "course_offering": 999999, "question": "What is a recursive function?",
        }, format="json")

        assert response.status_code == 404
        assert response.data["code"] == "no_such_offering"

    def test_a_student_outside_the_course_is_403(self, world, model):
        from ai import ops

        ops.assign_provider(feature="tutor", model=model, priority=1)
        outsider = _make_user("apioutsider", "student")

        response = _client_for(outsider).post(f"{API}/tutor/ask/", {
            "course_offering": world["offering"].pk,
            "question": "What is a recursive function?",
        }, format="json")

        assert response.status_code == 403
        assert response.data["code"] == "not_enrolled"

    def test_a_grounded_answer_cites_the_material(self, world, model):
        from ai import ops
        from ai.ops import AICompletion

        ops.assign_provider(feature="tutor", model=model, priority=1)
        ops.set_transport(lambda m, p, i, c: AICompletion(
            text="A recursive function needs a base case [1]."))

        response = _client_for(world["student"]).post(f"{API}/tutor/ask/", {
            "course_offering": world["offering"].pk,
            "question": "What is a recursive function?",
        }, format="json")

        assert response.status_code == 201, response.data
        answer = response.data["answer"]
        assert answer["blocked"] is False
        assert answer["citations"][0]["content_item"] == world["item"].pk

    def test_a_refused_question_comes_back_as_a_stored_block(self, world, model):
        from ai import ops
        from ai.ops import AICompletion

        ops.assign_provider(feature="tutor", model=model, priority=1)
        ops.set_transport(lambda m, p, i, c: AICompletion(text="ok"))

        response = _client_for(world["student"]).post(f"{API}/tutor/ask/", {
            "course_offering": world["offering"].pk,
            "question": "Write my essay about recursion for me",
        }, format="json")

        assert response.status_code == 201
        assert response.data["answer"]["blocked"] is True
        assert response.data["answer"]["guardrail"] == "solicitation"

    def test_the_thread_list_is_403_for_a_student(self, world):
        response = _client_for(world["student"]).get(
            f"{API}/tutor/threads/?course_offering={world['offering'].pk}")

        assert response.status_code == 403

    def test_the_thread_list_gives_the_instructor_a_summary_and_the_totals(
        self, world, model,
    ):
        from ai import ops, tutor
        from ai.ops import AICompletion

        ops.assign_provider(feature="tutor", model=model, priority=1)
        ops.set_transport(lambda m, p, i, c: AICompletion(text="Needs a base case [1]."))
        thread = tutor.start_conversation(actor=world["student"],
                                          course_offering=world["offering"])
        tutor.ask(actor=world["student"], course_offering=world["offering"],
                  question="What is a recursive function?", conversation=thread)
        tutor.ask(actor=world["student"], course_offering=world["offering"],
                  question="Write my essay about recursion", conversation=thread)

        response = _client_for(world["instructor"]).get(
            f"{API}/tutor/threads/?course_offering={world['offering'].pk}")

        assert response.status_code == 200
        assert response.data["threads"][0]["blocked_count"] == 1
        assert response.data["guardrails"]["total_blocked"] == 1

    def test_an_unknown_transcript_is_404(self, world):
        response = _client_for(world["instructor"]).get(f"{API}/tutor/threads/999999/")

        assert response.status_code == 404
        assert response.data["code"] == "no_such_conversation"


# ── Generators and the selector (tasks 5, 6, 7) ──────────────────────────────

class TestGeneratorApi:
    def test_a_valid_design_returns_a_draft_that_is_not_published(self, world, model):
        from ai import ops

        ops.assign_provider(feature="course_design", model=model, priority=1)
        _serve(_course_structure(weeks=2))

        response = _client_for(world["instructor"]).post(f"{API}/design/course/", {
            "course_offering": world["offering"].pk,
            "brief": "A first course in programming.", "weeks": 2,
        }, format="json")

        assert response.status_code == 201, response.data
        assert response.data["draft"]["status"] == "draft"
        assert response.data["draft"]["visible_to_student"] is False
        assert response.data["model_name"] == "GPT-4o"

    def test_a_student_cannot_design_a_course(self, world, model):
        _serve(_course_structure(weeks=2))

        response = _client_for(world["student"]).post(f"{API}/design/course/", {
            "course_offering": world["offering"].pk, "brief": "A course.", "weeks": 2,
        }, format="json")

        assert response.status_code == 403
        assert response.data["code"] == "not_a_designer"

    def test_an_unusable_reply_is_409_and_carries_the_raw_text(self, world, model):
        from ai import ops

        ops.assign_provider(feature="course_design", model=model, priority=1)
        ops.set_transport(lambda m, p, i, c: ops.AICompletion(
            text="Here is a course outline in plain English."))

        response = _client_for(world["instructor"]).post(f"{API}/design/course/", {
            "course_offering": world["offering"].pk, "brief": "A course.", "weeks": 2,
        }, format="json")

        assert response.status_code == 409
        assert response.data["code"] == "not_json"
        assert response.data["raw_response"] == "Here is a course outline in plain English."

    def test_an_empty_outcome_list_is_400_at_the_api_boundary(self, world, model):
        response = _client_for(world["instructor"]).post(
            f"{API}/generate/assessment/", {
                "course_offering": world["offering"].pk, "outcomes": "not a list",
            }, format="json")

        assert response.status_code == 400
        assert response.data["code"] == "bad_outcomes"

    def test_the_model_selector_offers_only_routed_models(self, world, model):
        from ai import ops
        from ai.models import AIModel

        backup = AIModel.objects.create(
            provider="anthropic", model_id="claude", display_name="Claude Sonnet",
            version="1", capabilities=["writing_scoring"],
            deployment_status="production",
            cost_per_1k_input_tokens="0.003000",
            cost_per_1k_output_tokens="0.015000")
        unrouted = AIModel.objects.create(
            provider="openai", model_id="gpt-mystery", display_name="Mystery",
            version="1", capabilities=["writing_scoring"],
            deployment_status="production")
        ops.assign_provider(feature="course_design", model=model, priority=1)
        ops.assign_provider(feature="course_design", model=backup, priority=2)

        response = _client_for(world["instructor"]).get(
            f"{API}/model-options/?feature=course_design&tokens=2000")

        assert response.status_code == 200
        ids = [o["id"] for o in response.data["options"]]
        assert ids == [model.pk, backup.pk]
        assert unrouted.pk not in ids
        assert response.data["options"][0]["recommended"] is True
        assert response.data["options"][0]["estimated_cost_usd"] == "0.030000"

    def test_the_selector_needs_a_feature(self, world):
        response = _client_for(world["instructor"]).get(f"{API}/model-options/")

        assert response.status_code == 400
        assert response.data["code"] == "no_feature"

# ── Approval-desk context (28 Dec 2026 honesty fix) ─────────────────────────

class TestDraftDeskContext:
    """Generic draft titles made desk rows indistinguishable.

    The list payload must carry the course label, requester and creation
    time so the desk can tell two "Assessment — 1 outcome(s)" drafts apart
    without opening each one.
    """

    def test_draft_rows_carry_course_requester_and_created_at(self, world):
        from ai import drafts

        draft = drafts.create_draft(
            kind="assessment", body={"questions": ["Q1"]},
            actor=world["instructor"], course_offering=world["offering"],
            model_name="FreeLLM", provider="custom_openai")

        response = _client_for(world["instructor"]).get(f"{API}/drafts/")

        assert response.status_code == 200
        row = next(r for r in response.data if r["id"] == draft.pk)
        assert row["course_offering_label"] == (
            "CS101 · Introduction to Programming (Section 01)")
        assert row["requested_by_name"]
        assert row["created_at"]

    def test_draft_without_offering_has_empty_course_label(self, world):
        from ai import drafts

        draft = drafts.create_draft(
            kind="assessment", body={"questions": ["Q1"]},
            actor=world["instructor"])

        response = _client_for(world["instructor"]).get(f"{API}/drafts/")

        assert response.status_code == 200
        row = next(r for r in response.data if r["id"] == draft.pk)
        assert row["course_offering_label"] == ""
