"""
Shared fixtures for the Sprint 18 AI tests.

``clean_ai_operations`` exists because the demo seed *used to* write real
rows into the ``test`` schema — models, routes, budgets, tutor threads,
drafts (removed; see ``tests/standards/test_seed_no_fake_ai_data.py``) —
and a shared schema may still carry those rows, or rows a browser
verification run created. A test that creates ``gpt-4o`` then collides
with the existing one on the model's own ``unique_together``, and a test
that counts drafts then counts somebody else's.

That is the same trap Sprint 17 hit with live sessions, and the same fix: a
fixture that deletes the rows these tests own, in an order that respects the
foreign keys. It runs **before** the per-module fixtures create anything, so a
test always starts from a known state regardless of whether the demo has been
seeded since the last run.

It is scoped to this directory on purpose — it does not touch the rest of the
suite, and the seeded demo data is still there for browser verification.
"""

import pytest


@pytest.fixture(autouse=True)
def clean_ai_operations():
    """
    Remove the Sprint 18 operational rows before each test.

    Deletion order is the reverse of creation: messages hang off conversations,
    draft events off drafts, and budgets/alerts and routes hang off the model —
    so the model goes last.
    """
    from ai.models import AIModel, AIUsageLog
    from ai.ops_models import (
        AIBudget,
        AIBudgetAlert,
        AIContentDraft,
        AIDraftEvent,
        AIIncident,
        AIFeatureRoute,
        TutorConversation,
        TutorMessage,
    )

    for model in (
        TutorMessage,
        TutorConversation,
        AIDraftEvent,
        AIContentDraft,
        AIBudgetAlert,
        AIIncident,
        AIBudget,
        AIFeatureRoute,
        AIUsageLog,
        # `AIModel` last: `AIUsageLog.model` is `on_delete=PROTECT`, so the
        # ledger has to be gone before the registry can be. The demo seed
        # writes real GPT-4o/Claude rows into this schema, and a test that
        # creates its own would otherwise collide on the model's
        # (provider, model_id, version) unique constraint.
        AIModel,
    ):
        model.objects.all().delete()
    yield