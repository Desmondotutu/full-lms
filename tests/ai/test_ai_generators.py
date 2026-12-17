"""
Sprint 18 — the instructor-side generators (I9, I10) and the model selector (I11).

The interesting assertions here are the **refusals**. A generator that returns
whatever the model said is not a generator; these tests pin the cases where the
right answer is to save nothing:

* prose instead of JSON, JSON with the wrong keys, the wrong number of
  modules, a Bloom level that is not a Bloom level, a rubric whose weights do
  not sum to 1, a question aligned to an outcome nobody stated;
* and the case that matters most for the sprint's own acceptance criterion —
  a perfectly good draft that still **cannot reach a student** until a second
  person approves it.
"""

from __future__ import annotations

import json
import uuid
from datetime import date

import pytest

pytestmark = pytest.mark.django_db

TEST_PASSWORD = "Str0ngPass!2345"


def _user(prefix, role="instructor"):
    from accounts.models import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(name="Aiato Aviation University")


@pytest.fixture
def course(institution):
    from academic.models.course import Course

    return Course.objects.create(
        code="CS101", title="Introduction to Programming", institution=institution, credits=3
    )


@pytest.fixture
def term(institution):
    from academic.models.institution import AcademicSession, Term

    session = AcademicSession.objects.create(
        institution=institution,
        name="AY 2026-2027",
        code="AY2627",
        start_date=date(2026, 9, 1),
        end_date=date(2027, 8, 31),
    )
    return Term.objects.create(
        session=session,
        name="Autumn 2026",
        code="A26",
        start_date=date(2026, 9, 1),
        end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1),
        registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22),
        drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 20),
    )


@pytest.fixture
def offering(course, term):
    from academic.models.course import CourseOffering

    return CourseOffering.objects.create(course=course, term=term, section="01", status="open")


@pytest.fixture
def instructor(db):
    return _user("geninstructor", "instructor")


@pytest.fixture
def teaching(instructor, offering):
    from academic.models import TeachingAssignment

    return TeachingAssignment.objects.create(user=instructor, offering=offering, role="instructor")


@pytest.fixture
def student(db):
    return _user("genstudent", "student")


@pytest.fixture
def model():
    from ai.models import AIModel

    return AIModel.objects.create(
        provider="openai",
        model_id="gpt-4o",
        display_name="GPT-4o",
        version="1",
        capabilities=["writing_scoring"],
        deployment_status="production",
        cost_per_1k_input_tokens="0.010000",
        cost_per_1k_output_tokens="0.030000",
    )


@pytest.fixture(autouse=True)
def no_real_transport():
    from ai import ops

    def _boom(*a, **k):
        raise ops.ProviderFailed("no transport installed for this test")

    ops.set_transport(_boom)
    yield
    ops.set_transport(None)


def _returning(payload, *, as_json=True):
    from ai.ops import AICompletion

    def _call(model, prompt, input_content, context):
        text = json.dumps(payload) if as_json else str(payload)
        return AICompletion(text=text, input_tokens=1000, output_tokens=500)

    return _call


def _serving(payload):
    from ai import ops

    ops.assign_provider(feature="course_design", model=MODEL[0], priority=1)
    ops.assign_provider(feature="assessment_generation", model=MODEL[0], priority=1)
    ops.set_transport(_returning(payload))


# `MODEL` is populated by the `routed` fixture, which every test that
# generates needs.
MODEL: list = []


@pytest.fixture
def routed(model):
    from ai import ops

    MODEL[:] = [model]
    ops.assign_provider(feature="course_design", model=model, priority=1)
    ops.assign_provider(feature="assessment_generation", model=model, priority=1)
    return model


# ── Fixtures for well-formed replies ─────────────────────────────────────────


def _course_structure(weeks=3):
    return {
        "title": "Introduction to Programming",
        "summary": "A first course in programming.",
        "outcomes": [
            {"text": "Write a recursive function", "bloom": "create"},
            {"text": "Trace a recursive call stack", "bloom": "analyse"},
        ],
        "modules": [
            {
                "title": f"Week {n}",
                "week": n,
                "summary": "Material.",
                "outcomes": ["Write a recursive function"],
            }
            for n in range(1, weeks + 1)
        ],
    }


def _assessment(count=3):
    return {
        "rubric": {
            "criteria": [
                {"name": "Correctness", "weight": 0.6, "descriptor": "Right answer."},
                {"name": "Clarity", "weight": 0.4, "descriptor": "Readable work."},
            ]
        },
        "questions": [
            {
                "kind": "short_answer",
                "prompt": f"Question {n}?",
                "bloom": "apply",
                "difficulty": "intermediate",
                "outcome": "Write a recursive function",
                "mark_scheme": "Award one mark per correct step.",
                "marks": 5,
            }
            for n in range(1, count + 1)
        ],
    }


# ── I9: the design assistant ─────────────────────────────────────────────────


class TestDesignAssistant:
    def test_a_valid_proposal_lands_as_an_editable_draft(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        _serving(_course_structure(weeks=3))
        result = design.design_course(
            actor=instructor,
            course_offering=offering,
            brief="A first course in programming.",
            weeks=3,
        )

        assert result.draft.kind == "course_design"
        assert result.draft.status == "draft"
        assert result.draft.body["title"] == "Introduction to Programming"
        assert len(result.draft.body["modules"]) == 3
        assert result.model_name == "GPT-4o"

    def test_the_draft_is_not_published_merely_by_being_generated(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design
        from ai.models import AIContentDraft

        _serving(_course_structure(weeks=3))
        result = design.design_course(
            actor=instructor, course_offering=offering, brief="A first course.", weeks=3
        )

        assert result.draft.visible_to_student() is False
        assert AIContentDraft.objects.filter(status="published").count() == 0

    def test_prose_instead_of_json_is_refused_and_nothing_is_saved(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design, ops
        from ai.models import AIContentDraft

        ops.set_transport(_returning("Sure! Here is a lovely course outline.", as_json=False))

        with pytest.raises(design.GenerationRefused) as exc:
            design.design_course(
                actor=instructor, course_offering=offering, brief="A first course.", weeks=3
            )

        assert exc.value.code == "not_json"
        assert exc.value.raw == "Sure! Here is a lovely course outline."
        assert AIContentDraft.objects.count() == 0

    def test_the_wrong_number_of_modules_is_refused(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        """
        A model that returns three modules when twelve were asked for does not
        get to decide the course has three modules.
        """
        from ai import design
        from ai.models import AIContentDraft

        _serving(_course_structure(weeks=2))
        with pytest.raises(design.GenerationRefused) as exc:
            design.design_course(
                actor=instructor, course_offering=offering, brief="A first course.", weeks=6
            )

        assert exc.value.code == "wrong_count"
        assert "Asked for 6 modules, the model returned 2" in exc.value.detail
        assert AIContentDraft.objects.count() == 0

    def test_a_module_citing_an_outcome_that_does_not_exist_is_refused(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        payload = _course_structure(weeks=2)
        payload["modules"][1]["outcomes"] = ["Something we never asked for"]
        _serving(payload)

        with pytest.raises(design.GenerationRefused) as exc:
            design.design_course(
                actor=instructor, course_offering=offering, brief="A first course.", weeks=2
            )

        assert exc.value.code == "invalid_structure"
        assert "not in the course list" in exc.value.detail

    def test_a_bloom_level_outside_the_vocabulary_is_refused(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        payload = _course_structure(weeks=2)
        payload["outcomes"][0]["bloom"] = "remember-ish"
        _serving(payload)

        with pytest.raises(design.GenerationRefused) as exc:
            design.design_course(
                actor=instructor, course_offering=offering, brief="A first course.", weeks=2
            )

        assert exc.value.code == "invalid_structure"

    def test_a_student_cannot_design_a_course(self, student, offering, routed):
        from ai import design

        _serving(_course_structure(weeks=2))
        with pytest.raises(design.GenerationRefused) as exc:
            design.design_course(
                actor=student, course_offering=offering, brief="A first course.", weeks=2
            )

        assert exc.value.status == 403
        assert exc.value.code == "not_a_designer"

    def test_a_staff_member_from_another_course_cannot_design_this_one(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        stranger = _user("genstranger", "instructor")
        _serving(_course_structure(weeks=2))

        with pytest.raises(design.GenerationRefused) as exc:
            design.design_course(
                actor=stranger, course_offering=offering, brief="A first course.", weeks=2
            )

        assert exc.value.status == 403

    def test_an_empty_brief_is_refused_before_spending(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design, ops
        from ai.models import AIUsageLog

        calls = []
        ops.set_transport(lambda *a: calls.append(a))

        with pytest.raises(design.GenerationRefused):
            design.design_course(actor=instructor, course_offering=offering, brief="   ", weeks=3)

        assert calls == []
        assert AIUsageLog.objects.count() == 0

    def test_the_brief_and_the_week_count_reach_the_model(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design, ops

        seen = {}

        def _capture(model, prompt, input_content, context):
            seen["prompt"] = prompt
            return ops.AICompletion(text=json.dumps(_course_structure(weeks=4)))

        _serving(_course_structure(weeks=4))
        ops.set_transport(_capture)
        design.design_course(
            actor=instructor,
            course_offering=offering,
            brief="Navigation for commercial pilots",
            weeks=4,
        )

        assert "Navigation for commercial pilots" in seen["prompt"]
        assert "exactly 4 modules" in seen["prompt"]


# ── I10: the assessment generator ────────────────────────────────────────────

OUTCOMES = ["Write a recursive function", "Trace a recursive call stack"]


class TestAssessmentGenerator:
    def test_a_valid_assessment_lands_as_a_draft(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        _serving(_assessment(count=3))
        result = design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=OUTCOMES,
            count=3,
        )

        assert result.draft.kind == "assessment"
        assert len(result.draft.body["questions"]) == 3
        assert result.draft.visible_to_student() is False

    def test_every_question_records_the_outcome_it_assesses(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        """Alignment is the thing that makes the bank reportable later."""
        from ai import design

        _serving(_assessment(count=2))
        result = design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=OUTCOMES,
            count=2,
        )

        for question in result.body["questions"]:
            assert question["outcome"] in OUTCOMES

    def test_a_question_aligned_to_an_unstated_outcome_is_refused(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design
        from ai.models import AIContentDraft

        payload = _assessment(count=2)
        payload["questions"][0]["outcome"] = "Invented outcome"
        _serving(payload)

        with pytest.raises(design.GenerationRefused) as exc:
            design.generate_assessment(
                actor=instructor, course_offering=offering, outcomes=OUTCOMES, count=2
            )

        assert exc.value.code == "invalid_assessment"
        assert AIContentDraft.objects.count() == 0

    def test_a_rubric_whose_weights_do_not_sum_to_one_is_refused(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        payload = _assessment(count=2)
        payload["rubric"]["criteria"][0]["weight"] = 0.9
        payload["rubric"]["criteria"][1]["weight"] = 0.9
        _serving(payload)

        with pytest.raises(design.GenerationRefused) as exc:
            design.generate_assessment(
                actor=instructor, course_offering=offering, outcomes=OUTCOMES, count=2
            )

        assert "rubric weights sum to 1.80" in exc.value.detail

    def test_a_difficulty_outside_the_vocabulary_is_refused(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        payload = _assessment(count=2)
        payload["questions"][0]["difficulty"] = "tricky"
        _serving(payload)

        with pytest.raises(design.GenerationRefused) as exc:
            design.generate_assessment(
                actor=instructor, course_offering=offering, outcomes=OUTCOMES, count=2
            )

        assert "difficulty='tricky'" in exc.value.detail

    def test_the_requested_bloom_levels_reach_the_model(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design, ops

        seen = {}

        def _capture(model, prompt, input_content, context):
            seen["prompt"] = prompt
            return ops.AICompletion(text=json.dumps(_assessment(count=2)))

        _serving(_assessment(count=2))
        ops.set_transport(_capture)
        design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=OUTCOMES,
            count=2,
            difficulty="advanced",
            bloom_levels=["analyse", "evaluate"],
        )

        assert "advanced" in seen["prompt"]
        assert "analyse, evaluate" in seen["prompt"]

    def test_an_unknown_bloom_level_is_refused_before_calling_anything(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design, ops

        calls = []
        ops.set_transport(lambda *a: calls.append(a))

        with pytest.raises(design.GenerationRefused) as exc:
            design.generate_assessment(
                actor=instructor,
                course_offering=offering,
                outcomes=OUTCOMES,
                count=2,
                bloom_levels=["vibes"],
            )

        assert exc.value.code == "bad_bloom_level"
        assert calls == []

    def test_generating_with_no_outcomes_is_refused(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import design

        with pytest.raises(design.GenerationRefused) as exc:
            design.generate_assessment(
                actor=instructor, course_offering=offering, outcomes=[], count=2
            )

        assert exc.value.code == "no_outcomes"

    def test_a_failed_over_generation_still_names_the_model_that_answered(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        """The student-facing label must be true about which model wrote it."""
        from ai import design, ops
        from ai.models import AIModel

        backup = AIModel.objects.create(
            provider="anthropic",
            model_id="claude",
            display_name="Claude Sonnet",
            version="1",
            capabilities=["writing_scoring"],
            deployment_status="production",
            cost_per_1k_input_tokens="0.003000",
            cost_per_1k_output_tokens="0.015000",
        )
        ops.assign_provider(feature="assessment_generation", model=routed, priority=1)
        ops.assign_provider(feature="assessment_generation", model=backup, priority=2)

        def _primary_dead(model, prompt, input_content, context):
            if model.provider == "openai":
                raise ops.ProviderFailed("overloaded")
            return ops.AICompletion(text=json.dumps(_assessment(count=2)))

        ops.set_transport(_primary_dead)
        result = design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=OUTCOMES,
            count=2,
        )

        assert result.degraded is True
        assert result.draft.model_name == "Claude Sonnet"
        assert result.draft.provider_name == "anthropic"


# ── Generated content still needs a second pair of eyes ──────────────────────


class TestGeneratorsStillNeedApproval:
    def test_generated_feedback_reaches_no_student_before_approval(
        self,
        teaching,
        instructor,
        offering,
        routed,
    ):
        from ai import drafts

        _serving(_assessment(count=2))
        from ai import design

        result = design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=OUTCOMES,
            count=2,
        )

        assert drafts.student_visible("assessment") == []

        drafts.submit_for_review(actor=instructor, draft=result.draft)
        assert drafts.student_visible("assessment") == []

        reviewer = _user("genreviewer", "instructor")
        drafts.approve(actor=reviewer, draft=result.draft)
        assert drafts.student_visible("assessment") == []

        drafts.publish(actor=reviewer, draft=result.draft)
        assert [d.pk for d in drafts.student_visible("assessment")] == [result.draft_id]

    def test_the_draft_records_which_model_wrote_it(self, teaching, instructor, offering, routed):
        from ai import design

        _serving(_assessment(count=2))
        result = design.generate_assessment(
            actor=instructor,
            course_offering=offering,
            outcomes=OUTCOMES,
            count=2,
        )

        assert result.draft.model_name == "GPT-4o"
        assert result.draft.provider_name == "openai"
        assert result.draft.is_ai_generated is True


# ── I11: the model selector ──────────────────────────────────────────────────


class TestModelSelector:
    def test_the_selector_offers_exactly_the_routed_models(
        self,
        offering,
        routed,
        model,
        teaching,
        instructor,
    ):
        from ai import design, ops
        from ai.models import AIModel

        backup = AIModel.objects.create(
            provider="anthropic",
            model_id="claude",
            display_name="Claude Sonnet",
            version="1",
            capabilities=["writing_scoring"],
            deployment_status="production",
            cost_per_1k_input_tokens="0.003000",
            cost_per_1k_output_tokens="0.015000",
        )
        ops.assign_provider(feature="course_design", model=model, priority=1)
        ops.assign_provider(feature="course_design", model=backup, priority=2)

        options = design.available_models(feature="course_design")

        assert [o.pk for o in options] == [model.pk, backup.pk]

    def test_the_selector_never_offers_an_unrouted_model(
        self,
        offering,
        routed,
        teaching,
        instructor,
    ):
        """
        One source of truth for "may this model serve this feature".

        If the selector offered a model the engine would refuse, an instructor
        would pick it and get a 403 at generate time; if the engine used one the
        selector hid, the instructor's choice would be a lie.
        """
        from ai import design
        from ai.models import AIModel

        unrouted = AIModel.objects.create(
            provider="openai",
            model_id="gpt-mystery",
            display_name="Mystery",
            version="1",
            capabilities=["writing_scoring"],
            deployment_status="production",
        )

        options = design.available_models(feature="course_design")

        assert unrouted.pk not in [o.pk for o in options]

    def test_the_first_route_is_recommended_and_the_rest_are_fallbacks(
        self,
        offering,
        routed,
        model,
        teaching,
        instructor,
    ):
        from ai import design, ops
        from ai.models import AIModel

        backup = AIModel.objects.create(
            provider="anthropic",
            model_id="claude",
            display_name="Claude Sonnet",
            version="1",
            capabilities=["writing_scoring"],
            deployment_status="production",
        )
        ops.assign_provider(feature="course_design", model=model, priority=1)
        ops.assign_provider(feature="course_design", model=backup, priority=2)

        options = design.available_models(feature="course_design")

        assert options[0].recommended is True
        assert "Recommended" in options[0].reason
        assert options[1].recommended is False
        assert "Fallback 1" in options[1].reason

    def test_the_cost_preview_is_shown_per_option(self, offering, routed, teaching, instructor):
        from decimal import Decimal

        from ai import design

        options = design.available_models(feature="course_design", estimate_tokens=2000)

        # 1500 in @ $0.01/1k + 500 out @ $0.03/1k
        assert options[0].estimated_cost == Decimal("0.030000")

    def test_the_cost_preview_scales_with_the_estimate(
        self, offering, routed, teaching, instructor
    ):
        from ai import design

        small = design.available_models(feature="course_design", estimate_tokens=1000)[
            0
        ].estimated_cost
        large = design.available_models(feature="course_design", estimate_tokens=8000)[
            0
        ].estimated_cost

        # Cost is linear in tokens, so eight times the tokens is eight times
        # the money — a preview that did not scale would be hiding something.
        assert large == small * 8

    def test_a_cheaper_model_is_cheaper_in_the_preview(
        self,
        offering,
        routed,
        model,
        teaching,
        instructor,
    ):
        from ai import design, ops
        from ai.models import AIModel

        cheap = AIModel.objects.create(
            provider="local",
            model_id="llama",
            display_name="Local Llama",
            version="1",
            capabilities=["writing_scoring"],
            deployment_status="production",
            cost_per_1k_input_tokens="0.000000",
            cost_per_1k_output_tokens="0.000000",
        )
        ops.assign_provider(feature="course_design", model=model, priority=1)
        ops.assign_provider(feature="course_design", model=cheap, priority=2)

        options = design.available_models(feature="course_design")

        assert options[1].estimated_cost == 0
        assert options[0].estimated_cost > 0

    def test_a_pinned_choice_is_still_backed_by_failover(
        self,
        offering,
        routed,
        model,
        teaching,
        instructor,
    ):
        """Picking a model must not remove the safety net behind it."""
        from ai import design, ops
        from ai.models import AIModel

        backup = AIModel.objects.create(
            provider="anthropic",
            model_id="claude",
            display_name="Claude Sonnet",
            version="1",
            capabilities=["writing_scoring"],
            deployment_status="production",
        )
        ops.assign_provider(feature="course_design", model=model, priority=1)
        ops.assign_provider(feature="course_design", model=backup, priority=2)

        def _pinned_dead(model_arg, prompt, input_content, context):
            if model_arg.pk == model.pk:
                raise ops.ProviderFailed("overloaded")
            return ops.AICompletion(text=json.dumps(_course_structure(weeks=2)))

        ops.set_transport(_pinned_dead)
        result = design.design_course(
            actor=instructor,
            course_offering=offering,
            brief="A first course.",
            weeks=2,
            model=model,
        )

        assert result.degraded is True
        assert result.model_name == "Claude Sonnet"
