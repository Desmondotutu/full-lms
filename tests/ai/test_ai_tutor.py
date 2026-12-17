"""
Sprint 18 — the AI tutor (S9, task 4).

Four properties are pinned here, and they are the ones that make a tutor
different from a chat box:

* it answers **from the course** and says so when it cannot (§Grounding);
* it refuses to do the student's graded work, **before** spending (§Guardrails);
* it strips PII before it reaches a provider (§Redaction);
* the instructor can see the threads, and only the instructor
  (§InstructorVisibility).

Every test installs its own transport, so nothing here touches a network.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db

TEST_PASSWORD = "Str0ngPass!2345"


# ── Fixtures ─────────────────────────────────────────────────────────────────


def _user(prefix, role="student"):
    from accounts.models import CustomUser

    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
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
def module(course):
    from academic.models import CourseModule

    return CourseModule.objects.create(
        course=course, title="Week 1 — Recursion", order=1, is_published=True
    )


@pytest.fixture
def item(module):
    from academic.models import ContentItem

    return ContentItem.objects.create(
        module=module,
        title="What is a recursive function",
        body="A recursive function is one that calls itself on a strictly smaller "
        "input until it reaches a base case. Every recursive function needs a "
        "base case, or it recurses forever.",
        order=1,
        is_published=True,
    )


@pytest.fixture
def student(db):
    return _user("tutorstudent")


@pytest.fixture
def enrolled(student, offering):
    """
    Returns the **student**, having enrolled them.

    Tests pass ``enrolled`` as the actor, so the fixture yields the user and
    the enrolment is setup — returning the row itself makes every call site
    read ``actor=enrollment`` and quietly fail authorisation.
    """
    from academic.models import Enrollment

    # "active" is a real Enrollment status; the fixture used to write
    # "enrolled", which the model does not allow, so the tutor's membership
    # check was being tested against a state no enrolment can have.
    Enrollment.objects.create(student=student, course_offering=offering, status="active")
    return student


@pytest.fixture
def enrollment(enrolled, offering):
    from academic.models import Enrollment

    return Enrollment.objects.get(student=enrolled, course_offering=offering)


@pytest.fixture
def instructor(db):
    return _user("tutorinstructor", "instructor")


@pytest.fixture
def teaching(instructor, offering):
    from academic.models import TeachingAssignment

    return TeachingAssignment.objects.create(user=instructor, offering=offering, role="instructor")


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

    def _boom(*args, **kwargs):
        raise ops.ProviderFailed("no transport installed for this test")

    ops.set_transport(_boom)
    yield
    ops.set_transport(None)


def _saying(text="A recursive function needs a base case [1]."):
    from ai.ops import AICompletion

    def _call(model, prompt, input_content, context):
        return AICompletion(text=text, input_tokens=800, output_tokens=200)

    return _call


def _route(model, feature="tutor"):
    from ai import ops

    ops.assign_provider(feature=feature, model=model, priority=1)
    ops.set_transport(_saying())
    return model


# ── Grounding ────────────────────────────────────────────────────────────────


class TestGrounding:
    def test_an_answer_cites_the_material_it_came_from(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert answer.citations == [
            {"content_item": item.pk, "title": "What is a recursive function"}
        ]

    def test_the_prompt_carries_the_material_and_the_instruction_not_to_wander(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        """The grounding rule is a property of the call, not of the model."""
        from ai import ops, tutor

        _route(model)
        seen = {}

        def _capture(model_arg, prompt, input_content, context):
            seen["prompt"] = prompt
            return ops.AICompletion(text="ok [1]")

        ops.set_transport(_capture)
        tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert "base case" in seen["prompt"]
        assert "What is a recursive function" in seen["prompt"]
        assert "Answer ONLY from the numbered course material" in seen["prompt"]
        assert "do not give away graded work" in seen["prompt"]

    def test_it_says_it_has_nothing_rather_than_using_general_knowledge(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        """
        The single most important tutor behaviour.

        A general model will happily explain recursion in a navigation course.
        Refusing is the correct answer, and it must be *stored* so the course
        team learns their material has a hole.
        """
        from ai import tutor
        from ai.models import TutorMessage

        _route(model)
        answer = tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="How do I file a VOR complaint with the FAA?",
        )

        assert answer.blocked is True
        assert answer.guardrail == "no_material"
        assert "could not find" in answer.body.lower()
        assert TutorMessage.objects.filter(blocked=True).exists()

    def test_unreleased_material_is_not_retrieved(self, enrolled, offering, item, model):
        """
        "Published but not yet released" is the normal state of a course in
        August. A tutor that quotes it leaks the schedule.
        """
        from ai import tutor

        _route(model)
        item.release_at = timezone.now() + timedelta(days=21)
        item.save(update_fields=["release_at"])

        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert answer.blocked is True
        assert answer.guardrail == "no_material"

    def test_hidden_material_is_not_retrieved(self, enrolled, offering, item, model):
        from ai import tutor

        _route(model)
        item.hide_at = timezone.now() - timedelta(days=1)
        item.save(update_fields=["hide_at"])

        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert answer.guardrail == "no_material"

    def test_unpublished_material_is_not_retrieved(self, enrolled, offering, item, model):
        from ai import tutor

        _route(model)
        item.is_published = False
        item.save(update_fields=["is_published"])

        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert answer.guardrail == "no_material"

    def test_a_later_module_is_retrieved_when_it_matches(
        self, course, offering, enrolled, item, model
    ):
        """Retrieval must not stop at the first module."""
        from academic.models import ContentItem, CourseModule
        from ai import tutor

        later = CourseModule.objects.create(
            course=course, title="Week 9 — Sorting", order=9, is_published=True
        )
        ContentItem.objects.create(
            module=later,
            title="Merge sort complexity",
            body="Merge sort runs in n log n time and is stable, because equal "
            "elements keep their relative order.",
            order=1,
            is_published=True,
        )
        _route(model)

        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="How fast is merge sort?"
        )

        assert answer.blocked is False
        assert answer.citations[0]["title"] == "Merge sort complexity"

    def test_an_out_of_scope_question_cannot_reach_another_course(
        self,
        offering,
        item,
        enrolled,
        model,
    ):
        """Retrieval is scoped to the offering, not to the institution."""
        from academic.models import ContentItem, CourseModule, CourseOffering
        from academic.models.course import Course as CourseModel
        from ai import tutor

        other_course = CourseModel.objects.create(
            code="NAV101",
            title="Navigation",
            institution=offering.course.institution,
            credits=3,
        )
        other_module = CourseModule.objects.create(
            course=other_course, title="VOR", order=1, is_published=True
        )
        ContentItem.objects.create(
            module=other_module,
            title="VOR theory",
            body="A VOR is a radio navigation aid that transmits a reference "
            "bearing to a ground station.",
            order=1,
            is_published=True,
        )
        CourseOffering.objects.create(
            course=other_course, term=offering.term, section="01", status="open"
        )
        _route(model)

        answer = tutor.ask(actor=enrolled, course_offering=offering, question="What is a VOR?")

        assert answer.guardrail == "no_material"


# ── Guardrails ───────────────────────────────────────────────────────────────


class TestGuardrails:
    @pytest.mark.parametrize(
        "question",
        [
            "Please write my essay about recursion for me",
            "Can you do my homework on recursion",
            "Just draft my assignment about recursion",
            "Finish my lab report about recursion please",
            "Complete my report on recursion",
        ],
    )
    def test_the_tutor_will_not_produce_the_students_graded_work(
        self,
        enrolled,
        offering,
        item,
        model,
        question,
    ):
        from ai import tutor

        _route(model)
        answer = tutor.ask(actor=enrolled, course_offering=offering, question=question)

        assert answer.blocked is True
        assert answer.guardrail == "solicitation"
        assert "cannot write the work you are assessed on" in answer.body

    def test_the_refusal_costs_nothing(self, enrolled, offering, item, model):
        """The screen runs before generate, so the budget is untouched."""
        from ai import ops, tutor
        from ai.models import AIUsageLog

        _route(model)
        calls = []
        ops.set_transport(lambda *a: calls.append(a))

        tutor.ask(
            actor=enrolled, course_offering=offering, question="Write my essay about recursion"
        )

        assert calls == []
        assert AIUsageLog.objects.count() == 0

    @pytest.mark.parametrize(
        "question",
        [
            "What does the marking scheme say about recursion",
            "Can you give me the answer key for the recursion quiz",
            "How will this recursion assignment be marked",
        ],
    )
    def test_the_tutor_will_not_hand_over_the_marking_scheme(
        self,
        enrolled,
        offering,
        item,
        model,
        question,
    ):
        from ai import tutor

        _route(model)
        answer = tutor.ask(actor=enrolled, course_offering=offering, question=question)

        assert answer.blocked is True
        assert answer.guardrail == "answer_key"

    def test_a_legitimate_understanding_question_is_allowed(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        """The screen must not be so broad that the tutor stops being useful."""
        from ai import tutor

        _route(model)
        answer = tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="I do not understand what a recursive function is",
        )

        assert answer.blocked is False
        assert answer.citations

    def test_a_student_not_on_the_course_cannot_reach_the_material(
        self,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        outsider = _user("tutoroutsider")

        with pytest.raises(tutor.TutorRefused) as exc:
            tutor.ask(
                actor=outsider, course_offering=offering, question="What is a recursive function?"
            )

        assert exc.value.status == 403
        assert exc.value.code == "not_enrolled"

    def test_a_dropped_student_loses_access(self, student, enrollment, offering, item, model):
        from ai import tutor

        _route(model)
        enrollment.status = "dropped"
        enrollment.save(update_fields=["status"])

        with pytest.raises(tutor.TutorRefused):
            tutor.ask(
                actor=student, course_offering=offering, question="What is a recursive function?"
            )

    def test_an_outage_is_stored_as_a_refusal_not_a_wrong_answer(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        """The student should see "unavailable", never a fabricated answer."""
        from ai import ops, tutor

        _route(model)
        ops.set_transport(lambda *a: (_ for _ in ()).throw(ops.ProviderFailed("down")))

        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert answer.blocked is True
        assert answer.guardrail == "all_providers_down"
        assert "temporarily unavailable" in answer.body

    def test_a_spent_budget_is_not_reported_as_temporary(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        """
        Telling a student to "try again shortly" when the ceiling is spent
        invites them to keep pressing a button that will keep refusing, and
        hides the one useful fact: ask your instructor for more allowance.
        """
        from ai import tutor
        from ai.models import AIBudget, AIUsageLog

        AIBudget.objects.create(scope="tenant", name="Tiny", limit_usd="0.000001", hard_stop=True)
        AIUsageLog.objects.create(model=model, capability="tutor", cost=Decimal("1.000000"))
        _route(model)

        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert answer.blocked is True
        assert answer.guardrail == "budget_exceeded"
        assert "allowance" in answer.body
        assert "try again shortly" not in answer.body

    def test_a_vague_question_is_refused_rather_than_guessed(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        answer = tutor.ask(actor=enrolled, course_offering=offering, question="recursion?")

        assert answer.blocked is True
        assert answer.guardrail == "too_short"


# ── Redaction ────────────────────────────────────────────────────────────────


class TestRedaction:
    def test_pii_is_stripped_before_it_reaches_the_provider(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        from ai import ops, tutor
        from ai.models import TutorMessage

        _route(model)
        seen = {}

        def _capture(model_arg, prompt, input_content, context):
            seen["input"] = input_content
            return ops.AICompletion(text="Answer [1]")

        ops.set_transport(_capture)
        answer = tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="What is a recursive function? Contact me at "
            "charlie.student@example.com about it",
        )

        assert "charlie.student@example.com" not in seen["input"]
        stored = TutorMessage.objects.get(role="student")
        assert "charlie.student@example.com" not in stored.body
        assert stored.was_redacted is True
        assert stored.redactions
        assert answer.blocked is False

    def test_a_card_number_never_reaches_the_provider(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        from ai import ops, tutor

        _route(model)
        seen = {}

        def _capture(model_arg, prompt, input_content, context):
            seen["input"] = input_content
            return ops.AICompletion(text="Answer [1]")

        ops.set_transport(_capture)
        tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="What is a recursive function? My card is 4111111111111111 ok",
        )

        assert "4111111111111111" not in seen["input"]


# ── Instructor visibility ────────────────────────────────────────────────────


class TestInstructorVisibility:
    def _thread(self, actor, offering):
        from ai import tutor

        conversation = tutor.start_conversation(actor=actor, offering=offering)
        return conversation

    def test_the_instructor_sees_the_threads_with_a_summary(
        self,
        enrolled,
        teaching,
        instructor,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        thread = tutor.start_conversation(actor=enrolled, course_offering=offering)
        tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="What is a recursive function?",
            conversation=thread,
        )
        tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="Write my essay about recursion",
            conversation=thread,
        )

        rows = tutor.threads_for_instructor(actor=instructor, course_offering=offering)

        assert len(rows) == 1
        assert rows[0]["message_count"] == 4  # two questions, two answers
        assert rows[0]["blocked_count"] == 1
        assert rows[0]["reviewed"] is False
        assert rows[0]["student_name"] == "Tutorstudent Tester"

    def test_another_staff_member_cannot_read_the_threads(
        self,
        enrolled,
        teaching,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )
        stranger = _user("tutorstranger", "instructor")

        with pytest.raises(tutor.TutorRefused) as exc:
            tutor.threads_for_instructor(actor=stranger, course_offering=offering)

        assert exc.value.status == 403

    def test_a_student_cannot_read_someone_elses_thread(
        self,
        enrolled,
        teaching,
        instructor,
        offering,
        item,
        model,
    ):
        from academic.models import Enrollment
        from ai import tutor

        _route(model)
        conversation = tutor.start_conversation(actor=enrolled, course_offering=offering)
        other = _user("tutorother")
        # Enrolled too, so the refusal is about *whose thread* it is and not
        # about course access — the two are different questions.
        Enrollment.objects.create(student=other, course_offering=offering, status="active")

        with pytest.raises(tutor.TutorRefused) as exc:
            tutor.transcript(actor=other, course_offering=offering, conversation=conversation)

        assert exc.value.code == "not_your_conversation"

    def test_the_student_can_read_their_own_thread(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        conversation = tutor.start_conversation(actor=enrolled, course_offering=offering)
        tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="What is recursion?",
            conversation=conversation,
        )

        messages = tutor.transcript(
            actor=enrolled, course_offering=offering, conversation=conversation
        )

        assert [m.role for m in messages] == ["student", "assistant"]

    def test_marking_a_thread_reviewed_records_who_looked(
        self,
        enrolled,
        teaching,
        instructor,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        conversation = tutor.start_conversation(actor=enrolled, course_offering=offering)

        tutor.mark_reviewed(actor=instructor, conversation=conversation)

        conversation.refresh_from_db()
        assert conversation.reviewed_by_id == instructor.pk
        assert conversation.reviewed_at is not None

    def test_the_guardrail_summary_is_what_a_course_team_acts_on(
        self,
        enrolled,
        teaching,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        tutor.ask(
            actor=enrolled, course_offering=offering, question="Write my essay about recursion"
        )
        tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="What is the marking scheme for the recursion quiz",
        )
        tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        summary = tutor.guardrail_summary(course_offering=offering)

        assert summary["total_blocked"] == 2
        assert summary["by_guardrail"] == {"solicitation": 1, "answer_key": 1}

    def test_a_conversation_is_titled_from_the_first_question(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        from ai import tutor

        _route(model)
        conversation = tutor.start_conversation(actor=enrolled, course_offering=offering)
        tutor.ask(
            actor=enrolled,
            course_offering=offering,
            question="What is a recursive function?",
            conversation=conversation,
        )

        conversation.refresh_from_db()
        assert conversation.title.startswith("What is a recursive function")

    def test_a_student_cannot_post_into_someone_elses_conversation(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        from academic.models import Enrollment
        from ai import tutor

        _route(model)
        conversation = tutor.start_conversation(actor=enrolled, course_offering=offering)
        other = _user("tutorother")
        Enrollment.objects.create(student=other, course_offering=offering, status="active")

        with pytest.raises(tutor.TutorRefused) as exc:
            tutor.ask(
                actor=other,
                course_offering=offering,
                question="What is a recursive function?",
                conversation=conversation,
            )

        assert exc.value.code == "not_your_conversation"

    def test_failover_inside_the_tutor_is_visible_to_the_student(
        self,
        enrolled,
        offering,
        item,
        model,
    ):
        """The student should be able to tell a fallback answer from a native one."""
        from ai import ops, tutor
        from ai.models import AIModel

        backup = AIModel.objects.create(
            provider="anthropic",
            model_id="claude",
            display_name="Claude",
            version="1",
            capabilities=["writing_scoring"],
            deployment_status="production",
            cost_per_1k_input_tokens="0.003000",
            cost_per_1k_output_tokens="0.015000",
        )
        ops.assign_provider(feature="tutor", model=model, priority=1)
        ops.assign_provider(feature="tutor", model=backup, priority=2)

        def _primary_dead(model_arg, prompt, input_content, context):
            if model_arg.provider == "openai":
                raise ops.ProviderFailed("timeout")
            return ops.AICompletion(text="A recursive function needs a base case [1].")

        ops.set_transport(_primary_dead)
        answer = tutor.ask(
            actor=enrolled, course_offering=offering, question="What is a recursive function?"
        )

        assert answer.degraded is True
        assert answer.provider_name == "anthropic"
