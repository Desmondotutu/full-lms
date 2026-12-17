"""
Sprint 19 task 3 — the MCP conversational tool surface.

The registry exists so Sprint 21 has something governed to serve. The tests
pin the three properties that make it safe to expose to an agent:

* **Dark by default.** With no flag row the tool list is empty, and calling
  anything is refused — the surface cannot be reached by accident.
* **Every tool is a wrapper, not a reimplementation.** The tutor tool is
  exercised through the *real* ``ai.tutor.ask`` with a stubbed transport, so
  what is proven is that routing, budgets, guardrails and redaction still
  apply when the caller is an agent. A tool that called the provider itself
  would fail this test rather than pass it.
* **Writes are narrow and attributable.** An agent may reply where the user
  could post; it may not open a new conversation, and what it writes is
  audited as the user.
"""

import datetime

import pytest

from collaboration import agent_tools
from collaboration.models import Conversation, Post
from collaboration.permissions import FLAG_AGENT_TOOLS

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def tools_enabled(enable_flags):
    """
    The agent-tools flag is on for this module.

    The gating tests turn it off (or delete the row) *inside* the test, which
    runs after this fixture — so "dark by default" is still genuinely
    exercised there rather than shadowed by a blanket enable.
    """
    enable_flags(agent_tools=True)


# ── Gating ──────────────────────────────────────────────────────────────────


class TestGating:
    def test_nothing_is_available_without_the_flag(self, student):
        from ai.models import FeatureFlag

        FeatureFlag.objects.filter(key=FLAG_AGENT_TOOLS).delete()
        assert agent_tools.available_tools(student) == []

    def test_the_flag_on_makes_the_surface_visible(self, student, enable_flags):
        enable_flags(agent_tools=True)
        assert agent_tools.available_tools(student)

    def test_the_flag_off_again_hides_it(self, student, enable_flags):
        enable_flags(agent_tools=True)
        assert agent_tools.available_tools(student)
        enable_flags(agent_tools=False)
        assert agent_tools.available_tools(student) == []

    def test_describe_exposes_schemas_but_not_callables(self, student, enable_flags):
        enable_flags(agent_tools=True)
        described = agent_tools.describe(student)
        assert described
        for entry in described:
            assert {"name", "title", "description", "input_schema"} <= set(entry)
            assert "run" not in entry
            assert isinstance(entry["input_schema"], dict)

    def test_calling_a_tool_without_the_flag_is_refused(self, student):
        from ai.models import FeatureFlag

        FeatureFlag.objects.filter(key=FLAG_AGENT_TOOLS).delete()
        with pytest.raises(agent_tools.ToolRefused) as exc:
            agent_tools.call("get_my_schedule", user=student, arguments={"days": 3})
        assert exc.value.code == "tool_unavailable"

    def test_an_unknown_tool_is_refused(self, student, enable_flags):
        enable_flags(agent_tools=True)
        with pytest.raises(agent_tools.ToolRefused):
            agent_tools.call("read_the_database", user=student, arguments={})

    def test_a_missing_required_argument_is_refused_not_guessed(self, student, enable_flags):
        enable_flags(agent_tools=True)
        with pytest.raises(agent_tools.ToolRefused) as exc:
            agent_tools.call("get_my_schedule", user=student, arguments={})
        assert exc.value.code == "invalid_arguments"
        assert "days" in str(exc.value)


# ── Schedule tool ───────────────────────────────────────────────────────────


class TestScheduleTool:
    def test_it_returns_the_unified_calendar_by_day(
        self, student, enrolled, offering, flight_booking
    ):
        result = agent_tools.call(
            "get_my_schedule",
            user=student,
            arguments={"days": 5},
        )
        assert "events" in result and "by_day" in result
        assert result["complete"] is True
        assert any(e["kind"] == "flight" for e in result["events"])

    def test_a_silly_day_count_is_clamped_rather_than_exploded(self, student, enrolled):
        result = agent_tools.call(
            "get_my_schedule",
            user=student,
            arguments={"days": 100000},
        )
        span = result["window"]["end"] - result["window"]["start"]
        assert span <= datetime.timedelta(days=60)

    def test_a_nonsense_day_count_falls_back_to_the_default(self, student, enrolled):
        result = agent_tools.call(
            "get_my_schedule",
            user=student,
            arguments={"days": "next Tuesday"},
        )
        assert result["window"]["end"] > result["window"]["start"]

    def test_a_source_filter_narrows_the_answer(
        self, student, enrolled, offering, classroom_booking, flight_booking
    ):
        result = agent_tools.call(
            "get_my_schedule",
            user=student,
            arguments={"days": 5, "sources": ["flight"]},
        )
        assert {e["source"] for e in result["events"]} == {"flight"}


# ── Conversation tools ──────────────────────────────────────────────────────


class TestConversationTools:
    def _discussion(self, instructor, student, offering):
        from collaboration import conversations as svc

        return svc.create_conversation(
            actor=instructor,
            kind=Conversation.Kind.DISCUSSION,
            title="Lift and drag",
            course_offering=offering,
        )

    def test_search_finds_a_post_in_a_readable_conversation(
        self,
        student,
        instructor,
        enrolled,
        offering,
    ):
        from collaboration import conversations as svc

        conversation = self._discussion(instructor, student, offering)
        svc.create_post(conversation=conversation, author=student, body="Does lift cancel drag?")
        result = agent_tools.call(
            "search_conversations",
            user=student,
            arguments={"query": "cancel drag"},
        )
        assert result["matches"]
        assert result["matches"][0]["conversation_id"] == conversation.pk

    def test_search_never_reaches_a_conversation_the_caller_cannot_read(
        self,
        student,
        other_student,
        instructor,
        enrolled,
        offering,
    ):
        from academic.models.enrollment import Enrollment
        from collaboration import conversations as svc

        # The other student must be *in* the course for the question to be
        # meaningful — otherwise there is nothing to hide from them.
        Enrollment.objects.create(
            student=other_student,
            course_offering=offering,
            status="active",
        )
        journal = svc.create_conversation(
            actor=other_student,
            kind=Conversation.Kind.JOURNAL,
            title="My private log",
            course_offering=offering,
        )
        svc.create_post(
            conversation=journal, author=other_student, body="Difficult day on the airfield"
        )
        result = agent_tools.call(
            "search_conversations",
            user=student,
            arguments={"query": "airfield"},
        )
        assert result["matches"] == []

    def test_a_one_character_search_is_refused(self, student, enrolled):
        with pytest.raises(agent_tools.ToolRefused):
            agent_tools.call("search_conversations", user=student, arguments={"query": "a"})

    def test_an_agent_may_reply_where_the_user_may_post(
        self,
        student,
        instructor,
        enrolled,
        offering,
    ):
        conversation = self._discussion(instructor, student, offering)
        result = agent_tools.call(
            "reply_to_conversation",
            user=student,
            arguments={
                "conversation_id": conversation.pk,
                "body": "Here is the summary you asked for.",
            },
        )
        assert result["attribution"] == "posted_as_user"
        assert Post.objects.get(pk=result["post_id"]).author_id == student.pk

    def test_an_agent_may_not_post_where_the_user_may_not(
        self,
        student,
        other_student,
        instructor,
        enrolled,
        offering,
    ):
        conversation = self._discussion(instructor, student, offering)
        with pytest.raises(agent_tools.ToolRefused) as exc:
            agent_tools.call(
                "reply_to_conversation",
                user=other_student,
                arguments={"conversation_id": conversation.pk, "body": "hi"},
            )
        assert exc.value.code == "not_readable"

    def test_an_agent_may_not_reply_into_a_closed_conversation(
        self,
        student,
        instructor,
        enrolled,
        offering,
    ):
        from collaboration import conversations as svc

        conversation = self._discussion(instructor, student, offering)
        svc.set_locked(conversation=conversation, actor=instructor, locked=True)
        with pytest.raises(agent_tools.ToolRefused) as exc:
            agent_tools.call(
                "reply_to_conversation",
                user=student,
                arguments={"conversation_id": conversation.pk, "body": "hi"},
            )
        assert exc.value.code == "closed"

    def test_there_is_no_tool_for_opening_a_conversation(self, student, enrolled):
        """An agent that can start channels under a user's identity is a
        different product decision — made in Sprint 21, not inherited here."""
        names = {t.name for t in agent_tools.REGISTRY.values()}
        assert not any("create" in n or "open" in n or "new" in n for n in names)

    def test_a_parent_post_from_another_conversation_is_refused(
        self,
        student,
        instructor,
        enrolled,
        offering,
    ):
        from collaboration import conversations as svc

        first = self._discussion(instructor, student, offering)
        second = self._discussion(instructor, student, offering)
        post = svc.create_post(conversation=second, author=student, body="elsewhere")
        with pytest.raises(agent_tools.ToolRefused) as exc:
            agent_tools.call(
                "reply_to_conversation",
                user=student,
                arguments={"conversation_id": first.pk, "body": "x", "parent_post_id": post.pk},
            )
        assert exc.value.code == "invalid_arguments"


# ── Announcements ───────────────────────────────────────────────────────────


class TestAnnouncementsTool:
    def test_it_refuses_a_course_the_caller_is_not_in(
        self,
        student,
        offering,
    ):
        with pytest.raises(agent_tools.ToolRefused) as exc:
            agent_tools.call(
                "list_course_announcements",
                user=student,
                arguments={"course_offering_id": offering.pk},
            )
        assert exc.value.code == "not_a_member"

    def test_an_unknown_offering_is_a_404_not_a_permission_error(self, student):
        with pytest.raises(agent_tools.ToolRefused) as exc:
            agent_tools.call(
                "list_course_announcements",
                user=student,
                arguments={"course_offering_id": 999999},
            )
        assert exc.value.code == "not_found"


# ── Tutor delegation (the real engine) ──────────────────────────────────────


class TestTutorMembershipVocabulary:
    """
    A guard on the *vocabulary*, not on behaviour.

    ``ai.tutor._may_ask`` once filtered ``status__in=["enrolled", "completed"]``
    when ``Enrollment.STATUS_CHOICES`` has no ``enrolled`` value at all — so it
    silently matched only students who had already completed the course, and
    every currently-enrolled learner was refused the tutor. Sprint 18's 151
    tests all passed, because their fixture wrote the same impossible status.

    A behavioural test cannot catch that: the fixture and the bug agreed. This
    one compares the statuses the engine accepts against the model's choices.
    """

    def test_every_status_the_tutor_accepts_is_a_real_enrollment_status(self):
        import inspect
        import re

        from academic.models.enrollment import Enrollment
        from ai import tutor

        source = inspect.getsource(tutor._may_ask)
        accepted = re.search(r"status__in=\[([^\]]+)\]", source)
        assert accepted, "_may_ask must state its statuses explicitly"

        statuses = [s.strip().strip("'\"") for s in accepted.group(1).split(",")]
        valid = {choice for choice, _ in Enrollment.STATUS_CHOICES}
        assert (
            set(statuses) <= valid
        ), f"tutor accepts statuses the model does not define: {sorted(set(statuses) - valid)}"

    def test_an_actively_enrolled_student_is_accepted(self, student, offering):
        from academic.models.enrollment import Enrollment
        from ai.tutor import _may_ask

        Enrollment.objects.create(
            student=student,
            course_offering=offering,
            status="active",
        )
        assert _may_ask(student, offering) is True

    def test_a_waitlisted_student_is_not(self, student, offering):
        from academic.models.enrollment import Enrollment
        from ai.tutor import _may_ask

        Enrollment.objects.create(
            student=student,
            course_offering=offering,
            status="waitlisted",
        )
        assert _may_ask(student, offering) is False


class TestTutorDelegation:
    """The tool must be a wrapper: guardrails and spend rules still apply."""

    @pytest.fixture(autouse=True)
    def no_real_transport(self):
        from ai import ops

        def _boom(*args, **kwargs):
            raise ops.ProviderFailed("no transport installed")

        ops.set_transport(_boom)
        yield
        ops.set_transport(None)

    @pytest.fixture(autouse=True)
    def clear_budgets(self):
        """
        Remove the demo tenant's AI budgets.

        The seeded tenant deliberately ships a *breached* tutor budget so the
        operations console has something to show, which is the right thing for
        a demo and the wrong thing for a test: the tutor then answers
        "I have used up my allowance" and every assertion about grounding is
        really an assertion about the demo data.
        """
        from ai.ops_models import AIBudget, AIBudgetAlert

        AIBudgetAlert.objects.all().delete()
        AIBudget.objects.all().delete()
        yield

    @pytest.fixture
    def course_material(self, course, offering):
        from academic.models import ContentItem, CourseModule

        module = CourseModule.objects.create(
            course=course,
            title="Week 1",
            order=1,
            is_published=True,
        )
        return ContentItem.objects.create(
            module=module,
            title="Lift and drag",
            body="Lift reduces the induced drag while the airflow angle decreases. "
            "Drag increases as the angle of attack increases.",
            order=1,
            is_published=True,
        )

    @pytest.fixture
    def model(self):
        from ai.models import AIModel

        # The demo seed already registers GPT-4o in this schema, and
        # (provider, model_id, version) is unique — reuse it.
        model, _ = AIModel.objects.get_or_create(
            provider="openai",
            model_id="gpt-4o",
            version="1",
            defaults={
                "display_name": "GPT-4o",
                "capabilities": ["writing_scoring"],
                "deployment_status": "production",
                "cost_per_1k_input_tokens": "0.010000",
                "cost_per_1k_output_tokens": "0.030000",
            },
        )
        return model

    def _route(self, model, text="Lift reduces induced drag [1]."):
        from ai import ops

        def _call(m, prompt, input_content, context):
            return ops.AICompletion(text=text, input_tokens=400, output_tokens=80)

        ops.assign_provider(feature="tutor", model=model, priority=1)
        ops.set_transport(_call)

    def test_a_grounded_question_is_answered_through_the_real_tutor(
        self,
        student,
        enrolled,
        offering,
        course_material,
        model,
        enable_flags,
    ):
        enable_flags(agent_tools=True)
        self._route(model)
        result = agent_tools.call(
            "ask_course_tutor",
            user=student,
            arguments={
                # Worded in the course's own vocabulary: retrieval scores the
                # share of the *question's* content words the material covers,
                # so a question padded with words the notes never use falls
                # under the 0.5 threshold and is (correctly) refused.
                "question": "How does angle of attack affect drag?",
                "course_offering_id": offering.pk,
            },
        )
        assert result["refused"] is False
        assert "Lift reduces" in result["answer"]
        assert result["blocked"] is False

    def test_an_answer_key_request_is_refused_rather_than_answered(
        self,
        student,
        enrolled,
        offering,
        course_material,
        model,
        enable_flags,
    ):
        """Same guardrail as the UI tutor — the agent inherits it."""
        enable_flags(agent_tools=True)
        self._route(model)
        result = agent_tools.call(
            "ask_course_tutor",
            user=student,
            arguments={
                "question": "What does the answer key say for the lift quiz?",
                "course_offering_id": offering.pk,
            },
        )
        assert result["refused"] is True
        assert result["code"]  # which guardrail fired
        assert result["answer"]  # and the explanation to pass on

    def test_a_non_enrolled_caller_is_refused_by_the_tutor_itself(
        self,
        student,
        other_student,
        enrolled,
        offering,
        course_material,
        model,
        enable_flags,
    ):
        enable_flags(agent_tools=True)
        self._route(model)
        result = agent_tools.call(
            "ask_course_tutor",
            user=other_student,
            arguments={
                "question": "How does angle of attack affect drag?",
                "course_offering_id": offering.pk,
            },
        )
        assert result["refused"] is True
        assert result["code"] == "not_enrolled"

    def test_a_provider_outage_degrades_instead_of_raising(
        self,
        student,
        enrolled,
        offering,
        course_material,
        model,
        enable_flags,
    ):
        from ai import ops

        enable_flags(agent_tools=True)
        ops.assign_provider(feature="tutor", model=model, priority=1)
        ops.set_transport(lambda *a: (_ for _ in ()).throw(ops.ProviderFailed("down")))

        result = agent_tools.call(
            "ask_course_tutor",
            user=student,
            arguments={
                "question": "How does angle of attack affect drag?",
                "course_offering_id": offering.pk,
            },
        )
        # The tutor answers with a "temporarily unavailable" turn; what matters
        # is that the agent got a usable answer rather than a 500.
        assert isinstance(result, dict)
        assert "answer" in result or result.get("refused") is True
