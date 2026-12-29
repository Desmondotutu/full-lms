"""
Sprint 18 — AI operations: routing, budgets, failover.

The three acceptance criteria from the sprint are pinned here in the form the
brief states them:

* kill the primary provider mid-generation → failover serves the request and
  logs the incident (:class:`TestFailover`);
* a budget breach alerts before overspend (:class:`TestBudgets`);
* no AI content reaches a student without human approval
  (:class:`TestHumanInTheLoop`).

No test in this module touches a network. ``set_transport`` is the seam — the
same shape as Sprint 17's ``lti.adapters.set_transport`` — and the fixtures
replace it per test, which is also how "kill the primary provider" is expressed.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db


API = "/api/ai"


# ── Fixtures ─────────────────────────────────────────────────────────────────

TEST_PASSWORD = "Str0ngPass!2345"


def _user(prefix, role="student"):
    from accounts.models import CustomUser

    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(), last_name="Tester",
        role=role, is_active=True,
    )


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(name="Aiato Aviation University")


@pytest.fixture
def course(institution):
    from academic.models.course import Course

    return Course.objects.create(code="CS101", title="Introduction to Programming",
                                 institution=institution, credits=3)


@pytest.fixture
def term(institution):
    from academic.models.institution import AcademicSession, Term

    session = AcademicSession.objects.create(
        institution=institution, name="AY 2026-2027", code="AY2627",
        start_date=date(2026, 9, 1), end_date=date(2027, 8, 31),
    )
    return Term.objects.create(
        session=session, name="Autumn 2026", code="A26",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22), drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 20),
    )


@pytest.fixture
def offering(course, term):
    from academic.models.course import CourseOffering

    return CourseOffering.objects.create(course=course, term=term, section="01",
                                         status="open")


@pytest.fixture
def instructor(db):
    return _user("aiopsinstructor", "instructor")


@pytest.fixture
def student(db):
    return _user("aiopsstudent")


@pytest.fixture
def admin(db):
    return _user("aiopsadmin", "admin")


def _model(name, provider="openai", *, default=False, cost_in="0.010000",
           cost_out="0.030000", status="production"):
    from ai.models import AIModel

    return AIModel.objects.create(
        provider=provider, model_id=name.lower(), display_name=name,
        version="1", capabilities=["writing_scoring"],
        deployment_status=status, is_default=default,
        cost_per_1k_input_tokens=Decimal(cost_in),
        cost_per_1k_output_tokens=Decimal(cost_out),
    )


@pytest.fixture
def primary():
    return _model("gpt-4o")


@pytest.fixture
def secondary():
    return _model("claude-sonnet", provider="anthropic")


@pytest.fixture(autouse=True)
def no_real_transport():
    """
    Every test in this module must supply its own transport.

    Without this, a test that forgets to install one reaches the real provider
    backend and fails slowly and confusingly; with it, the failure is a
    ProviderFailed naming the missing fixture.
    """
    from ai import ops

    def _boom(model, prompt, input_content, context):
        raise ops.ProviderFailed("no transport installed for this test")

    ops.set_transport(_boom)
    yield
    ops.set_transport(None)


def _transport(fn):
    from ai import ops

    ops.set_transport(fn)
    return fn


def _ok(text="generated"):
    from ai.ops import AICompletion

    def _call(model, prompt, input_content, context):
        return AICompletion(text=text, input_tokens=1000, output_tokens=500)

    return _call


# ── Feature-to-provider mapping (task 1) ─────────────────────────────────────

class TestRouting:
    def test_a_feature_with_no_route_has_no_implicit_default(self, primary):
        """
        The model registry has a default; a *feature* does not.

        If routing fell back to `AIModel.is_default`, a newly added AI feature
        would start spending money against whatever model happened to be
        flagged default, with nobody having approved it for that job.
        """
        from ai.ops import route_chain

        primary.is_default = True
        primary.save()

        assert route_chain("tutor") == []

    def test_assign_provider_replaces_the_priority_slot(self, primary, secondary):
        """Re-ordering a chain must not require deleting the displaced row."""
        from ai.models import AIFeatureRoute
        from ai.ops import assign_provider

        assign_provider(feature="tutor", model=primary, priority=1)
        assign_provider(feature="tutor", model=primary, priority=1)
        assign_provider(feature="tutor", model=secondary, priority=2)

        assert AIFeatureRoute.objects.filter(feature="tutor").count() == 2
        assert [r.priority for r in
                AIFeatureRoute.objects.filter(feature="tutor").order_by("priority")] == [1, 2]

    def test_chain_follows_priority_not_insertion_order(self, primary, secondary):
        from ai.ops import assign_provider, route_chain

        assign_provider(feature="tutor", model=secondary, priority=2)
        assign_provider(feature="tutor", model=primary, priority=1)

        assert [r.model_id for r in route_chain("tutor")] == [primary.pk, secondary.pk]

    def test_a_development_model_is_not_routed_to(self, primary):
        from ai.ops import assign_provider, route_chain

        staging = _model("gpt-lab", status="staging")
        assign_provider(feature="tutor", model=staging, priority=1)

        assert route_chain("tutor") == []
        # …but it is visible to an operator inspecting the chain deliberately.
        assert len(route_chain("tutor", only_production=False)) == 1

    def test_an_inactive_route_is_skipped(self, primary, secondary):
        from ai.models import AIFeatureRoute
        from ai.ops import assign_provider, route_chain

        assign_provider(feature="tutor", model=primary, priority=1)
        assign_provider(feature="tutor", model=secondary, priority=2)
        AIFeatureRoute.objects.filter(priority=1).update(is_active=False)

        assert [r.model_id for r in route_chain("tutor")] == [secondary.pk]


# ── Budgets and cost governance (task 2) ─────────────────────────────────────

class TestBudgets:
    def _spend(self, *, model, cost="1.000000", offering=None, user=None):
        from ai.models import AIUsageLog

        AIUsageLog.objects.create(
            model=model, capability="tutor", cost=Decimal(cost),
            course_offering=offering, actor=user, success=True,
        )

    def test_a_budget_under_its_limit_allows_the_call(self, primary, student):
        from ai.models import AIBudget
        from ai.ops import check_budget

        AIBudget.objects.create(scope="institution", name="Monthly", limit_usd="100.000000")

        verdict = check_budget(model=primary, user_id=student.pk, feature="tutor")

        assert verdict.allowed
        assert verdict.alerts == []

    def test_crossing_the_warning_threshold_alerts_exactly_once(self, primary, student):
        """80% of the budget must produce one alert, not one per request."""
        from ai.models import AIBudget, AIBudgetAlert
        from ai.ops import check_budget

        AIBudget.objects.create(scope="institution", name="Monthly", limit_usd="10.000000",
                                warning_threshold=Decimal("0.80"))
        self._spend(model=primary, cost="8.500000")

        first = check_budget(model=primary, user_id=student.pk, feature="tutor")
        second = check_budget(model=primary, user_id=student.pk, feature="tutor")

        assert first.allowed
        assert len(first.alerts) == 1
        assert second.allowed
        assert second.alerts == []          # deduplicated
        assert AIBudgetAlert.objects.count() == 1
        assert first.alerts[0].level == "warning"

    def test_a_hard_stop_refuses_before_the_money_is_spent(self, primary, student):
        """AC2: the breach is a refusal, not a report written after the fact."""
        from ai.models import AIBudget, AIBudgetAlert
        from ai.ops import AIRefused, assign_provider, generate

        AIBudget.objects.create(scope="institution", name="Monthly", limit_usd="10.000000",
                                hard_stop=True)
        # Already at the ceiling, and this call would take it over.
        self._spend(model=primary, cost="10.000000")
        assign_provider(feature="tutor", model=primary, priority=1)
        calls = []

        def _counting(model, prompt, input_content, context):
            calls.append(model)
            return _ok()(model, prompt, input_content, context)

        _transport(_counting)

        with pytest.raises(AIRefused) as exc:
            generate(feature="tutor", prompt="p", actor=student,
                     estimated_cost=Decimal("0.010000"))

        assert exc.value.code == "budget_exceeded"
        assert calls == []                       # the provider was never called
        assert AIBudgetAlert.objects.filter(level="blocked").count() == 1

    def test_a_projected_cost_tips_a_call_that_would_otherwise_fit(self, primary, student):
        """
        The projection is what makes this a *pre*-spend check.

        Spend so far is 9.50 of 10.00, so the call "fits"; a call projected at
        1.00 does not. Checking after the call could only ever report this.
        """
        from ai.models import AIBudget
        from ai.ops import AIRefused, assign_provider, generate

        AIBudget.objects.create(scope="institution", name="Monthly", limit_usd="10.000000")
        self._spend(model=primary, cost="9.500000")
        assign_provider(feature="tutor", model=primary, priority=1)
        _transport(_ok())

        with pytest.raises(AIRefused):
            generate(feature="tutor", prompt="p", actor=student,
                     estimated_cost=Decimal("1.000000"))

    def test_a_soft_budget_warns_but_does_not_block(self, primary, student):
        from ai.models import AIBudget, AIBudgetAlert
        from ai.ops import check_budget

        AIBudget.objects.create(scope="institution", name="Soft", limit_usd="1.000000",
                                hard_stop=False)
        self._spend(model=primary, cost="5.000000")

        verdict = check_budget(model=primary, user_id=student.pk, feature="tutor")

        assert verdict.allowed
        assert [a.level for a in verdict.alerts] == ["blocked", "warning"]
        assert AIBudgetAlert.objects.filter(level="blocked").count() == 1

    def test_a_course_budget_only_charges_that_course(self, primary, student, offering):
        from ai.models import AIBudget
        from ai.ops import check_budget

        AIBudget.objects.create(scope="course", name="CS101 cap",
                                course_offering=offering, limit_usd="1.000000")
        self._spend(model=primary, cost="0.500000", offering=offering)

        charged = check_budget(model=primary, course_offering_id=offering.pk,
                               user_id=student.pk, feature="tutor")
        elsewhere = check_budget(model=primary, course_offering_id=None,
                                 user_id=student.pk, feature="tutor")

        assert charged.spend == Decimal("0.500000")
        assert elsewhere.allowed and elsewhere.spend == Decimal("0")

    def test_a_user_budget_only_charges_that_user(self, primary, student):
        from ai.models import AIBudget
        from ai.ops import check_budget

        other = _user("aiopsother")
        AIBudget.objects.create(scope="user", name="Per student",
                                user=other, limit_usd="1.000000")
        self._spend(model=primary, cost="1.500000", user=other)

        # The budget is `other`'s, so `other` is blocked and `student` is not
        # — one student's overspend must not throttle the whole cohort.
        assert not check_budget(model=primary, user_id=other.pk).allowed
        assert check_budget(model=primary, user_id=student.pk).allowed

    def test_nested_budgets_must_all_pass(self, primary, student, offering):
        """
        Scopes nest as ceilings, not as shares: a course budget does not
        release the tenant budget.
        """
        from ai.models import AIBudget
        from ai.ops import check_budget

        AIBudget.objects.create(scope="institution", name="Tenant", limit_usd="100.000000")
        AIBudget.objects.create(scope="course", name="Course", course_offering=offering,
                                limit_usd="1.000000")
        self._spend(model=primary, cost="2.000000", offering=offering)

        assert not check_budget(model=primary, course_offering_id=offering.pk,
                                user_id=student.pk).allowed

    def test_an_inactive_budget_governs_nothing(self, primary, student):
        from ai.models import AIBudget
        from ai.ops import check_budget

        AIBudget.objects.create(scope="institution", name="Retired", limit_usd="0.000001",
                                is_active=False)
        self._spend(model=primary, cost="99.000000")

        assert check_budget(model=primary, user_id=student.pk).allowed

    def test_a_budget_that_names_nothing_in_its_scope_is_rejected(self, student):
        """A provider budget with no model would silently govern nothing."""
        from django.core.exceptions import ValidationError
        from ai.models import AIBudget

        with pytest.raises(ValidationError):
            AIBudget.objects.create(scope="provider", name="Broken",
                                    limit_usd="10.000000").full_clean()

    def test_a_breached_budget_does_not_suppress_another_budgets_warning(
        self, primary, student,
    ):
        """
        Blocking must short-circuit the decision, not the alerting.

        Found in the browser: the provider ceiling was spent and the tenant
        allowance sat at 97% of its limit, past its 80% warning — and the
        warning never fired, because the first (provider) budget returned
        straight away and the tenant budget was never examined. The operator
        sees "no alerts" on a budget that is about to stop everything.
        """
        from ai.models import AIBudget, AIBudgetAlert
        from ai.ops import check_budget

        AIBudget.objects.create(scope="provider", name="Spent ceiling",
                                model=primary, limit_usd="1.000000", hard_stop=True)
        AIBudget.objects.create(scope="institution", name="Tenant", limit_usd="10.000000",
                                warning_threshold=Decimal("0.80"), hard_stop=False)
        # 1.50 against the provider's 1.00 (breached) and 9.70 against the
        # tenant's 10.00 (97%, past 80%).
        self._spend(model=primary, cost="9.700000")

        verdict = check_budget(model=primary, user_id=student.pk, feature="tutor")

        assert verdict.allowed is False
        levels = set(AIBudgetAlert.objects.values_list("level", flat=True))
        assert levels == {"blocked", "warning"}

    def test_every_applicable_budget_is_still_reported_when_one_blocks(
        self, primary, student, offering,
    ):
        from ai.models import AIBudget
        from ai.ops import check_budget

        AIBudget.objects.create(scope="provider", name="Spent ceiling",
                                model=primary, limit_usd="1.000000", hard_stop=True)
        course_budget = AIBudget.objects.create(
            scope="course", name="Course", course_offering=offering,
            limit_usd="100.000000")
        self._spend(model=primary, cost="2.000000", offering=offering)

        verdict = check_budget(model=primary, course_offering_id=offering.pk,
                               user_id=student.pk, feature="tutor")

        assert verdict.allowed is False
        assert verdict.budget is not course_budget   # the blocker, not the widest

    def test_cost_report_groups_by_model_and_feature(self, primary, secondary, offering):
        from ai.ops import cost_report

        from ai.models import AIUsageLog

        AIUsageLog.objects.create(model=primary, capability="tutor",
                                  cost=Decimal("2.000000"), course_offering=offering)
        AIUsageLog.objects.create(model=primary, capability="tutor",
                                  cost=Decimal("1.000000"), course_offering=offering)
        AIUsageLog.objects.create(model=secondary, capability="grading_feedback",
                                  cost=Decimal("4.000000"))

        report = cost_report(course_offering_id=offering.pk)

        assert report["total_usd"] == Decimal("3.000000")
        assert report["call_count"] == 2
        assert set(report["by_feature"]) == {"tutor"}

        everything = cost_report()
        assert everything["total_usd"] == Decimal("7.000000")
        assert set(everything["by_feature"]) == {"tutor", "grading_feedback"}


# ── Failover (task 3) ────────────────────────────────────────────────────────

class TestFailover:
    def test_a_dead_primary_is_stepped_over_and_the_incident_is_logged(
        self, primary, secondary, student,
    ):
        """AC1: kill the primary mid-generation → failover serves, and logs."""
        from ai import ops
        from ai.models import AIIncident

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        ops.assign_provider(feature="tutor", model=secondary, priority=2)

        def _primary_dead(model, prompt, input_content, context):
            if model.provider == "openai":
                raise ops.ProviderFailed("upstream timeout", code="timeout")
            return ops.AICompletion(text="served by the fallback", input_tokens=10,
                                    output_tokens=5)

        _transport(_primary_dead)

        result = ops.generate(feature="tutor", prompt="p", actor=student)

        assert result.text == "served by the fallback"
        assert result.provider == "anthropic"
        assert result.attempts == 2
        assert result.degraded is True
        assert result.served_by_fallback is True

        incident = AIIncident.objects.get(resolved_by="failover")
        assert incident.provider == "openai"
        assert incident.model_id == "gpt-4o"
        assert "timeout" in incident.error
        assert incident.served_by == "claude-sonnet"
        assert incident.all_providers_down is False
        assert incident.attempted_chain == ["gpt-4o (priority 1) — timeout"]

    def test_every_attempt_is_logged_so_the_chain_is_reconstructable(
        self, primary, secondary, student,
    ):
        from ai import ops
        from ai.models import AIIncident

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        ops.assign_provider(feature="tutor", model=secondary, priority=2)

        def _all_dead(model, prompt, input_content, context):
            raise ops.ProviderFailed(f"{model.provider} down")

        _transport(_all_dead)

        with pytest.raises(ops.AIUnavailable):
            ops.generate(feature="tutor", prompt="p", actor=student)

        # One row per failed attempt, plus the terminal "nothing served" row.
        assert AIIncident.objects.filter(resolved_by="none").count() == 2
        degraded = AIIncident.objects.get(all_providers_down=True)
        assert degraded.resolved_by == "degraded"
        assert len(degraded.attempted_chain) == 2

    def test_when_every_provider_is_down_the_request_is_refused_not_faked(
        self, primary, student,
    ):
        """
        Graceful degradation means saying so.

        Answering from a cache or a cheaper model the operator did not route to
        would hide the outage and hand a student output nobody approved.
        """
        from ai import ops

        ops.assign_provider(feature="tutor", model=primary, priority=1)

        def _dead(model, prompt, input_content, context):
            raise ops.ProviderFailed("down")

        _transport(_dead)

        with pytest.raises(ops.AIUnavailable) as exc:
            ops.generate(feature="tutor", prompt="p", actor=student)

        assert exc.value.code == "all_providers_down"
        assert exc.value.remediation["action"] == "check_ai_incidents"

    def test_a_feature_with_no_route_is_unavailable_not_broken(self, primary, student):
        from ai import ops
        from ai.models import AIIncident

        with pytest.raises(ops.AIUnavailable) as exc:
            ops.generate(feature="tutor", prompt="p", actor=student)

        assert exc.value.code == "no_route"
        assert exc.value.remediation == {"action": "assign_provider", "feature": "tutor"}
        assert AIIncident.objects.filter(all_providers_down=True).count() == 1

    def test_failover_survives_a_three_deep_chain(self, primary, student):
        from ai import ops

        second = _model("gemini-pro", provider="google")
        third = _model("llama-local", provider="local")

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        ops.assign_provider(feature="tutor", model=second, priority=2)
        ops.assign_provider(feature="tutor", model=third, priority=3)

        def _third_wins(model, prompt, input_content, context):
            if model.provider != "local":
                raise ops.ProviderFailed(f"{model.provider} down")
            return ops.AICompletion(text="local served")

        _transport(_third_wins)

        result = ops.generate(feature="tutor", prompt="p", actor=student)

        assert result.attempts == 3
        assert result.text == "local served"

    def test_a_pinned_model_keeps_the_rest_of_the_chain_behind_it(
        self, primary, secondary, student,
    ):
        """
        The model selector pins a model; it must not remove the safety net.

        An instructor who picked gpt-4o should not be the reason a student's
        generation dies, so the pinned model goes first and failover still
        stands behind it.
        """
        from ai import ops

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        ops.assign_provider(feature="tutor", model=secondary, priority=2)

        def _pinned_dead(model, prompt, input_content, context):
            if model.pk == primary.pk:
                raise ops.ProviderFailed("overloaded")
            return ops.AICompletion(text="fallback")

        _transport(_pinned_dead)

        result = ops.generate(feature="tutor", prompt="p", actor=student, model=primary)

        assert result.text == "fallback"
        assert result.attempts == 2

    def test_the_caller_cannot_name_its_own_unrouted_model(
        self, primary, secondary, student,
    ):
        """
        Passing a model pins a route; it does not create one.

        Without this, any feature could reach any approved model by naming it,
        which is exactly what the feature-to-provider mapping exists to prevent.
        """
        from ai import ops

        ops.assign_provider(feature="tutor", model=primary, priority=1)

        with pytest.raises(ops.AIUnavailable):
            ops.generate(feature="tutor", prompt="p", actor=student, model=secondary)

    def test_a_success_writes_the_cost_ledger_with_its_attribution(
        self, primary, student, offering,
    ):
        """
        Course and user budgets can only work if every cost row says who it was
        for. This is the row that makes them enforceable.
        """
        from ai import ops
        from ai.models import AIUsageLog

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        _transport(_ok())

        result = ops.generate(feature="tutor", prompt="p", actor=student,
                              course_offering=offering)

        row = AIUsageLog.objects.get()
        assert row.model_id == primary.pk
        assert row.capability == "tutor"
        assert row.course_offering_id == offering.pk
        assert row.actor_id == student.pk
        assert row.cost == result.cost
        # 1000 in @ $0.01/1k + 500 out @ $0.03/1k
        assert row.cost == Decimal("0.025000")

    def test_incident_summary_separates_degraded_from_recovered(
        self, primary, secondary, student,
    ):
        from ai import ops

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        ops.assign_provider(feature="tutor", model=secondary, priority=2)

        def _primary_dead(model, prompt, input_content, context):
            if model.provider == "openai":
                raise ops.ProviderFailed("timeout")
            return ops.AICompletion(text="ok")

        _transport(_primary_dead)
        ops.generate(feature="tutor", prompt="p", actor=student)

        def _everything_dead(model, prompt, input_content, context):
            raise ops.ProviderFailed("down")

        _transport(_everything_dead)
        with pytest.raises(ops.AIUnavailable):
            ops.generate(feature="tutor", prompt="p", actor=student)

        summary = ops.incident_summary()
        assert summary["recovered_by_failover"] == 1
        assert summary["degraded"] >= 1
        assert summary["last_degraded_at"] is not None


# ── Human in the loop (task 8) ───────────────────────────────────────────────

class TestTheRealTransport:
    """
    The one path no test installs over.

    Every other test in this file calls :func:`set_transport`, which means
    :func:`ai.ops._default_transport` is executed by nothing — which is how it
    shipped calling ``create_backend(capability=...)`` when the parameter is
    ``feature``, and answered every live tutor question with a 500. These tests
    exercise it directly.
    """

    def test_an_unconfigured_provider_fails_the_call_rather_than_crashing(
        self, primary,
    ):
        from ai import ops

        ops.set_transport(None)
        try:
            ops._default_transport(primary, "prompt", "input",
                                   {"actor": None, "feature": "tutor"})
        except ops.ProviderFailed as exc:
            # The message names both halves, because "no backend" without them
            # sends an operator hunting through the wrong configuration.
            assert primary.provider in exc.detail
            assert primary.model_id in exc.detail
            assert exc.code == "no_backend"
        else:
            # No credentials in a test environment, so this *should* fail; if a
            # future environment gains them the test should say so rather than
            # quietly assert nothing.
            pytest.skip("this environment has a real provider configured")

    def test_generate_supplies_the_actor_and_feature_to_the_transport(
        self, primary, student,
    ):
        """The invocation log needs both, so `generate` merges them centrally."""
        from ai import ops

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        seen = {}

        def _capture(model, prompt, input_content, context):
            seen.update(context)
            return ops.AICompletion(text="ok")

        ops.set_transport(_capture)
        ops.generate(feature="tutor", prompt="p", input_content="i", actor=student)

        assert seen["actor"] is student
        assert seen["feature"] == "tutor"

    def test_a_caller_context_survives_the_merge(self, primary, student):
        from ai import ops

        ops.assign_provider(feature="tutor", model=primary, priority=1)
        seen = {}

        def _capture(model, prompt, input_content, context):
            seen.update(context)
            return ops.AICompletion(text="ok")

        ops.set_transport(_capture)
        ops.generate(feature="tutor", prompt="p", input_content="i", actor=student,
                     context={"citations": [{"content_item": 7}]})

        assert seen["citations"] == [{"content_item": 7}]
        assert seen["feature"] == "tutor"


class TestHumanInTheLoop:
    """AC3: no AI content reaches a student without human approval."""

    def _draft(self, **kwargs):
        from ai.ops_models import AIContentDraft

        return AIContentDraft.objects.create(**{
            "kind": "grading_feedback", "title": "Feedback on essay 1",
            "body": {"text": "Strong structure; the second paragraph needs a topic "
                             "sentence."},
            **kwargs,
        })

    def test_nothing_is_visible_to_a_student_before_approval(self):
        draft = self._draft()

        assert draft.visible_to_student() is False

    def test_reviewing_is_not_approving(self):
        from ai.drafts import submit_for_review

        reviewer = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=reviewer)
        submit_for_review(actor=reviewer, draft=draft)

        assert draft.status == "in_review"
        assert draft.visible_to_student() is False

    def test_approval_alone_does_not_publish(self):
        from ai.drafts import approve, submit_for_review

        reviewer = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=reviewer)
        submit_for_review(actor=reviewer, draft=draft)
        approve(actor=reviewer, draft=draft)

        assert draft.status == "approved"
        assert draft.published_at is None
        assert draft.visible_to_student() is False

    def test_publication_is_what_makes_it_visible(self):
        from ai.drafts import approve, publish, submit_for_review

        reviewer = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=reviewer)
        submit_for_review(actor=reviewer, draft=draft)
        approve(actor=reviewer, draft=draft)
        publish(actor=reviewer, draft=draft)

        assert draft.status == "published"
        assert draft.published_at is not None
        assert draft.visible_to_student() is True

    def test_the_requester_may_approve_their_own_draft(self):
        """
        Desmondo's ruling, 27 Dec 2026: self-approval is allowed so a solo
        instructor is not blocked waiting for a colleague. The lifecycle
        stages and audit trail remain.
        """
        from ai.drafts import approve, submit_for_review

        author = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=author)
        submit_for_review(actor=author, draft=draft)

        approve(actor=author, draft=draft)

        draft.refresh_from_db()
        assert draft.status == "approved"
        assert draft.approved_by_id == author.pk

    def test_only_an_approved_draft_may_be_published(self):
        from ai.drafts import AIDraftRefused, publish

        reviewer = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=reviewer)

        with pytest.raises(AIDraftRefused) as exc:
            publish(actor=reviewer, draft=draft)

        assert exc.value.status == 409
        assert exc.value.remediation == {"action": "approve"}

    def test_a_published_draft_cannot_be_approved_again(self):
        from ai.drafts import AIDraftRefused, approve, publish, submit_for_review

        reviewer = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=reviewer)
        submit_for_review(actor=reviewer, draft=draft)
        approve(actor=reviewer, draft=draft)
        publish(actor=reviewer, draft=draft)

        with pytest.raises(AIDraftRefused) as exc:
            approve(actor=reviewer, draft=draft)

        assert exc.value.code == "not_in_review"

    def test_revising_creates_a_new_version_and_supersedes_the_old(self):
        """
        Version history is a real chain, not a mutable field.

        An approval attached to version 2 must not silently bless version 1.
        """
        from ai.drafts import revise, submit_for_review

        author = _user("aireviewer", "instructor")
        first = self._draft(requested_by=author)
        submit_for_review(actor=author, draft=first)

        second = revise(actor=author, draft=first,
                        body={"text": "Rewritten after the review."})

        first.refresh_from_db()
        assert second.pk != first.pk
        assert second.version == 2
        assert second.parent_id == first.pk
        assert first.latest is False
        assert second.latest is True
        assert first.visible_to_student() is False

    def test_an_approved_version_cannot_be_published_after_a_revision(self):
        """
        The sharp edge of version history.

        v1 was approved. v2 is then written. Publishing the *approval* that was
        given to v1 would ship the stale text, so the superseded row is refused
        even though its own status still says approved.
        """
        from ai.drafts import AIDraftRefused, approve, publish, revise, submit_for_review

        author = _user("aireviewer", "instructor")
        # Whole-desk reviewer: a second instructor with no course
        # staffing on the draft may no longer approve it (28 Dec 2026).
        reviewer = _user("aisecond", "institution_admin")
        first = self._draft(requested_by=author)
        submit_for_review(actor=author, draft=first)
        approve(actor=reviewer, draft=first)
        revise(actor=reviewer, draft=first, body={"text": "v2"})

        with pytest.raises(AIDraftRefused) as exc:
            publish(actor=reviewer, draft=first)

        assert exc.value.code == "superseded_version"

    def test_rejecting_keeps_it_from_reaching_a_student(self):
        from ai.drafts import reject, submit_for_review

        reviewer = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=reviewer)
        submit_for_review(actor=reviewer, draft=draft)
        reject(actor=reviewer, draft=draft,
               reason="The model misread the marking scheme.")

        assert draft.status == "rejected"
        assert draft.visible_to_student() is False

    def test_the_ai_label_survives_human_edits(self):
        """
        A human-approved AI draft is still an AI draft.

        `save()` re-asserts the flag, so no code path — including a bulk edit or
        a future "clean up drafts" utility — can launder generated text into
        something that reads as human-written.
        """
        draft = self._draft()
        draft.is_ai_generated = False
        draft.body = {"text": "Edited by a human."}
        draft.save()

        draft.refresh_from_db()
        assert draft.is_ai_generated is True

    def test_a_refused_transition_still_leaves_an_audit_row(self):
        """
        "Reviewer tried to approve a draft that is not in review" is a fact
        worth keeping.

        So the refusal must be written *outside* the transaction that it aborts.
        """
        from ai.drafts import AIDraftRefused, approve
        from ai.models import AIDraftEvent

        author = _user("aireviewer", "instructor")
        draft = self._draft(requested_by=author, status="draft")

        with pytest.raises(AIDraftRefused):
            approve(actor=author, draft=draft)

        event = AIDraftEvent.objects.filter(draft=draft, action="refused").latest("pk")
        assert event.code == "not_in_review"

    def test_the_requester_may_approve_their_own_draft(self):
        """
        Desmondo's ruling, 27 Dec 2026: a solo instructor is not blocked
        waiting for a colleague. Self-approval succeeds, and the audit
        trail labels it as self-approved rather than hiding it.
        """
        from ai.drafts import approve, publish, submit_for_review
        from ai.models import AIDraftEvent

        author = _user("aiselfapprover", "instructor")
        draft = self._draft(requested_by=author)

        submit_for_review(actor=author, draft=draft)
        approve(actor=author, draft=draft)
        publish(actor=author, draft=draft)

        draft.refresh_from_db()
        assert draft.status == "published"
        assert draft.approved_by_id == author.pk
        events = list(AIDraftEvent.objects.filter(draft=draft))
        assert [e.action for e in events] == [
            "submitted", "approved", "published"]
        approved = [e for e in events if e.action == "approved"]
        assert len(approved) == 1
        assert approved[0].actor_id == author.pk
        assert approved[0].detail == "self-approved"

    def test_the_lifecycle_is_walked_and_audited(self):
        from ai.drafts import approve, create_draft, publish, submit_for_review
        from ai.models import AIDraftEvent

        author = _user("airequester", "instructor")
        # Whole-desk reviewer (see superseded-version test above).
        reviewer = _user("aireviewer", "institution_admin")
        draft = create_draft(kind="grading_feedback", body={"text": "Nice work."},
                             title="Feedback on essay 1", actor=author)
        submit_for_review(actor=author, draft=draft)
        approve(actor=reviewer, draft=draft)
        publish(actor=reviewer, draft=draft)

        trail = [e.action for e in AIDraftEvent.objects.filter(draft=draft)]
        assert trail == ["created", "submitted", "approved", "published"]

    def test_a_diff_between_two_versions_is_available_to_the_reviewer(self):
        from ai.drafts import diff_versions

        author = _user("aireviewer", "instructor")
        first = self._draft(requested_by=author)
        second = _revise_with_change(author, first)

        diff = diff_versions(first=first, second=second)

        assert diff["changed"] is True
        assert diff["fields_changed"] == ["body"]
        assert diff["versions"] == [1, 2]


def _revise_with_change(actor, draft):
    from ai.drafts import revise

    return revise(actor=actor, draft=draft,
                  body={"text": "A completely different piece of feedback."})