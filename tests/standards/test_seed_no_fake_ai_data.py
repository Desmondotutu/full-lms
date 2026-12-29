"""
The demo seed must not fabricate AI operations/governance activity.

``seed_demo_data`` used to write a production-looking AI estate (models
marked ``production``, routes, budgets with spend, incidents, tutor
threads, drafts, a six-row invocation history) that the AI Operations
page then presented as real. The seed now creates no AI rows at all
except the tenant-wide ``AIDataPolicy`` functional default (region /
redaction / zero-retention configuration, ``get_or_create`` so an
admin's own policy is never overwritten).

Counts are asserted as deltas, not absolutes: the shared test schema
may already carry rows from an earlier seed, and this contract is
about what *this* seed run adds.

``purge_seeded_ai_demo_data`` is the cleanup for databases seeded
before the change: report-first by default, fingerprint-scoped
deletions only with ``--apply``.
"""
import io
from decimal import Decimal

import pytest
from django.core.management import call_command

AI_MODELS = (
    "AIModel", "AIFeatureRoute", "AIBudget", "AIContentDraft",
    "AIIncident", "AIUsageLog", "AIInvocationLog",
    "TutorConversation",
)


def _counts():
    from ai import models as ai_models
    from ai import ops_models

    counts = {}
    for name in AI_MODELS:
        model = getattr(ai_models, name, None) or getattr(ops_models, name)
        counts[name] = model.objects.count()
    return counts


@pytest.mark.django_db
def test_seed_creates_no_fake_ai_operations_data():
    before = _counts()

    call_command("seed_demo_data", allow_demo_data=True, verbosity=0)

    after = _counts()
    added = {name: after[name] - before[name] for name in AI_MODELS}
    assert added == {name: 0 for name in AI_MODELS}, (
        f"seed_demo_data fabricated AI operations rows: {added}. "
        "The AI Operations page must only show activity that happened."
    )

    # The one AI row the seed may create: the functional data-policy
    # default. Configuration, not usage — and never an overwrite.
    from ai.models import AIDataPolicy

    policy = AIDataPolicy.objects.filter(institution__isnull=True).first()
    assert policy is not None
    assert policy.regions == ["local", "eu"]
    assert policy.redact_pii is True
    assert policy.zero_retention is True


@pytest.mark.django_db
def test_purge_seeded_ai_demo_data_is_report_first_and_scoped():
    from accounts.models import CustomUser
    from academic.models.course import CourseOffering
    from ai.models import AIModel, AIInvocationLog, AIUsageLog
    from ai.ops_models import (
        AIBudget,
        AIContentDraft,
        AIIncident,
        AIFeatureRoute,
        TutorConversation,
    )

    call_command("seed_demo_data", allow_demo_data=True, verbosity=0)
    student = CustomUser.objects.get(email="student1@aviato.test")
    offering = CourseOffering.objects.get(course__code="CS101", section="01")

    # Plant the old seed's fingerprints…
    gpt = AIModel.objects.create(
        provider="openai", model_id="gpt-4o", version="1",
        display_name="GPT-4o", deployment_status="production",
    )
    llama = AIModel.objects.create(
        provider="local", model_id="llama-3.1-70b", version="1",
        display_name="Llama 3.1 70B (on-premises)",
        deployment_status="production",
    )
    AIFeatureRoute.objects.create(feature="tutor", priority=1, model=gpt)
    AIBudget.objects.create(
        scope="institution", name="Monthly AI allowance",
        limit_usd=Decimal("12.000000"),
    )
    AIIncident.objects.create(
        feature="tutor", provider="openai", model_id="gpt-4o",
        error="upstream timeout after 30s",
    )
    AIContentDraft.objects.create(
        kind="course_design", title="Introduction to Programming",
        course_offering=offering,
        body={"summary": "A first course in programming for aviation "
                         "students."},
    )
    TutorConversation.objects.create(
        student=student, course_offering=offering,
        title="What is a recursive function?",
    )
    AIUsageLog.objects.create(
        model=gpt, capability="tutor", cost=Decimal("4.100000"),
        actor=student, course_offering=offering,
    )
    AIInvocationLog.objects.create(
        provider="ollama", model="llama3.1", region="local",
        prompt_hash="0" * 64, provider_request_id="seed-0",
        status="completed",
    )

    # …and real rows that must survive: an admin budget, a real draft
    # with a colliding title but no seed body marker, a real route
    # pointing at the seeded model (which also keeps that model row),
    # and a real invocation.
    real_budget = AIBudget.objects.create(
        scope="institution", name="Our real allowance",
        limit_usd=Decimal("100.000000"),
    )
    real_draft = AIContentDraft.objects.create(
        kind="course_design", title="Introduction to Programming",
        course_offering=offering, body={"summary": "Written by staff."},
    )
    real_route = AIFeatureRoute.objects.create(
        feature="tutor", priority=9, model=gpt,
    )
    real_invocation = AIInvocationLog.objects.create(
        provider="ollama", model="llama3.1", region="local",
        prompt_hash="1" * 64, provider_request_id="req-real-1",
        status="completed",
    )

    # Dry run: reports, deletes nothing.
    out = io.StringIO()
    call_command("purge_seeded_ai_demo_data", stdout=out)
    assert "DRY RUN" in out.getvalue()
    assert AIModel.objects.filter(pk__in=[gpt.pk, llama.pk]).count() == 2
    assert AIBudget.objects.filter(name="Monthly AI allowance").exists()

    # Apply: seeded fingerprints go, real rows stay.
    out = io.StringIO()
    call_command("purge_seeded_ai_demo_data", apply=True, stdout=out)

    assert not AIBudget.objects.filter(name="Monthly AI allowance").exists()
    assert not AIIncident.objects.filter(
        error="upstream timeout after 30s").exists()
    assert not TutorConversation.objects.filter(
        title="What is a recursive function?").exists()
    assert not AIUsageLog.objects.filter(
        capability="tutor", cost=Decimal("4.100000")).exists()
    assert not AIInvocationLog.objects.filter(
        provider_request_id="seed-0").exists()
    assert AIContentDraft.objects.filter(pk=real_draft.pk).exists()
    assert AIBudget.objects.filter(pk=real_budget.pk).exists()
    assert AIFeatureRoute.objects.filter(pk=real_route.pk).exists()
    assert AIInvocationLog.objects.filter(pk=real_invocation.pk).exists()
    # llama was unreferenced once its seeded rows went; gpt is kept
    # because the admin's real route still points at it.
    assert not AIModel.objects.filter(pk=llama.pk).exists()
    assert AIModel.objects.filter(pk=gpt.pk).exists()
    assert "KEPT" in out.getvalue()


@pytest.mark.django_db
def test_purge_keeps_configured_custom_provider_and_removes_shifted_fallbacks():
    """28 Dec 2026 live setup: an operator configured a local FreeLLM
    gateway (custom_openai) at priority 1, which replaced the seeded
    GPT-4o slots and left the seeded Claude/Llama fallbacks standing
    at shifted priorities. The purge must keep the configured model
    and its routes, and must still remove the seeded fallbacks."""
    from ai.models import AIModel
    from ai.ops_models import AIFeatureRoute

    # Operator-configured provider (configure_ai_provider output).
    freellm = AIModel.objects.create(
        provider="custom_openai", model_id="custom/default", version="1",
        display_name="FreeLLM", deployment_status="production",
    )
    freellm_routes = [
        AIFeatureRoute.objects.create(
            feature=feature, priority=1, model=freellm)
        for feature in ("course_design", "assessment_generation",
                        "announcement_generation", "tutor")
    ]

    # Seeded fallbacks, now at shifted priorities after the operator
    # insertion / chain re-ordering.
    claude = AIModel.objects.create(
        provider="anthropic", model_id="claude-sonnet-4", version="1",
        display_name="Claude Sonnet 4", deployment_status="production",
    )
    llama = AIModel.objects.create(
        provider="local", model_id="llama-3.1-70b", version="1",
        display_name="Llama 3.1 70B (on-premises)",
        deployment_status="production",
    )
    AIFeatureRoute.objects.create(
        feature="course_design", priority=5, model=claude)
    AIFeatureRoute.objects.create(
        feature="assessment_generation", priority=3, model=claude)
    AIFeatureRoute.objects.create(
        feature="tutor", priority=7, model=llama)

    out = io.StringIO()
    call_command("purge_seeded_ai_demo_data", apply=True, stdout=out)

    # Configured provider and its routes survive untouched.
    assert AIModel.objects.filter(pk=freellm.pk).exists()
    assert AIFeatureRoute.objects.filter(
        pk__in=[r.pk for r in freellm_routes]).count() == 4

    # Seeded fallbacks are gone, routes and registry rows alike.
    assert not AIFeatureRoute.objects.filter(model=claude).exists()
    assert not AIFeatureRoute.objects.filter(model=llama).exists()
    assert not AIModel.objects.filter(pk__in=[claude.pk, llama.pk]).exists()
