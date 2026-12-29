"""
Remove the fabricated AI operations/governance rows the old demo seed wrote.

``seed_demo_data`` used to seed a production-looking AI estate — three
``AIModel`` registry entries marked ``production``, feature routes, budgets
with spend and alerts, incidents, tutor threads, content drafts and a
six-row invocation history — none of which ever happened. The seed no
longer creates any of it; this command cleans databases that were seeded
before that change.

Report-first: with no flag it only lists what matches and deletes
nothing. Pass ``--apply`` to delete.

    python manage.py purge_seeded_ai_demo_data           # dry run (default)
    python manage.py purge_seeded_ai_demo_data --apply   # delete

Every deletion is scoped to a seed fingerprint (exact names, titles,
error strings, request ids and spend tuples from the old seed code), so
rows an admin created through the UI/API are left alone even when they
point at the same models. The three seeded ``AIModel`` rows are deleted
only when nothing outside the purge set still references them.

Two scoping rules learned the hard way (28 Dec 2026, live FreeLLM
setup): operator-configured providers are never touched — in
particular ``custom_openai`` models and their routes (created by
``configure_ai_provider``) are explicitly excluded from every purge
set — and the seeded fallback routes are matched at *any* priority,
not just the seeded slot. Inserting an operator model at priority 1
replaces that slot, and re-ordering a chain moves the seeded
Claude/Llama fallbacks to other priorities, where an exact
(feature, priority) fingerprint would miss them and leave dead
fallback routes standing. Those two seeded models
(``anthropic/claude-sonnet-4``, ``local/llama-3.1-70b``) are not in
the provider registry, so no operator route to them could ever serve
a call — any route pointing at them on a seeded feature is seed
residue. ``openai/gpt-4o`` *is* a real registry model an operator may
legitimately route to, so its routes keep the exact
(feature, priority) fingerprint.

One honest caveat: ``AIInvocationLog`` is hash-chained. Deleting the
seeded ``seed-*`` rows breaks the chain link of the next real row, so
``ai.audit.verify_chain()`` will report that seam afterwards. That is
preferable to keeping fabricated audit history, but run this knowing it.
"""
import json
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from ai.models import AIModel, AIInvocationLog, AIUsageLog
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

# ── Seed fingerprints (from the removed _seed_ai_operations /
#    _seed_ai_governance code in seed_demo_data) ─────────────────────────

SEEDED_MODELS = (
    ("openai", "gpt-4o", "1"),
    ("anthropic", "claude-sonnet-4", "1"),
    ("local", "llama-3.1-70b", "1"),
)

# (feature, priority, provider, model_id, version)
SEEDED_ROUTES = (
    ("tutor", 1, "openai", "gpt-4o", "1"),
    ("tutor", 2, "anthropic", "claude-sonnet-4", "1"),
    ("tutor", 3, "local", "llama-3.1-70b", "1"),
    ("course_design", 1, "openai", "gpt-4o", "1"),
    ("course_design", 2, "anthropic", "claude-sonnet-4", "1"),
    ("assessment_generation", 1, "openai", "gpt-4o", "1"),
    ("assessment_generation", 2, "anthropic", "claude-sonnet-4", "1"),
    ("grading_feedback", 1, "openai", "gpt-4o", "1"),
)

# Seeded fallback models that are NOT in the provider registry
# (ai.provider_config.MODEL_REGISTRY): create_backend() can never
# serve them, so a route pointing at one on a seeded feature is seed
# residue at whatever priority it now sits. Matched at any priority —
# inserting an operator model at priority 1 / re-ordering the chain
# moves these fallbacks off their seeded slots.
SEEDED_FALLBACK_MODELS = (
    ("anthropic", "claude-sonnet-4", "1"),
    ("local", "llama-3.1-70b", "1"),
)
SEEDED_FEATURES = tuple({feature for feature, *_ in SEEDED_ROUTES})

# Operator-configured providers the purge must never touch, whatever
# else matches. configure_ai_provider creates custom_openai models
# (e.g. a local FreeLLM gateway) and routes features to them; those
# are real configuration, not seed residue.
PROTECTED_PROVIDERS = ("custom_openai",)

# (scope, name)
SEEDED_BUDGETS = (
    ("institution", "Monthly AI allowance"),
    ("course", "CS101 AI allowance"),
    ("provider", "GPT-4o ceiling"),
)

# (feature, provider, model_id, error)
SEEDED_INCIDENTS = (
    ("tutor", "openai", "gpt-4o", "upstream timeout after 30s"),
    ("assessment_generation", "anthropic", "claude-sonnet-4",
     "rate limited; both routes unavailable"),
)

SEEDED_TUTOR_TITLES = (
    "What is a recursive function?",
    "Write my essay for me",
    "How do I file a VOR complaint?",
)

# Draft titles alone could collide with a real draft, so a body marker
# from the seed's deterministic transport must also be present.
SEEDED_DRAFT_TITLES = (
    "Introduction to Programming",
    "Assessment — 2 outcome(s)",
    "Assessment — 1 outcome(s)",
)
SEEDED_DRAFT_BODY_MARKERS = (
    "A first course in programming for aviation students",
    "explain the idea in your own words",
)

# Spend written directly by the seed: (capability, cost), actor student1,
# model gpt-4o, zero tokens.
SEEDED_SPEND = (
    ("tutor", Decimal("4.100000")),
    ("assessment_generation", Decimal("4.250000")),
    ("grading_feedback", Decimal("2.850000")),
    ("tutor", Decimal("0.400000")),
)
# Spend the seed's fake transport produced through the engine:
# (capability, input_tokens, output_tokens, actor email), model gpt-4o.
SEEDED_ENGINE_USAGE = (
    ("tutor", 900, 180, "student1@aviato.test"),
    ("course_design", 1500, 900, "instructor@aviato.test"),
    ("assessment_generation", 1200, 800, "instructor@aviato.test"),
)


def _seeded_model_qs():
    query = Q()
    for provider, model_id, version in SEEDED_MODELS:
        query |= Q(provider=provider, model_id=model_id, version=version)
    # Belt and braces: operator-configured providers are never seeded
    # models, whatever the fingerprint list grows to contain.
    return AIModel.objects.filter(query).exclude(
        provider__in=PROTECTED_PROVIDERS)


def _collect():
    """Return [(label, model, pks)] for every fingerprint-matched row set,
    in FK-safe deletion order (children before parents)."""
    seeded_models = list(_seeded_model_qs())
    gpt_ids = [m.pk for m in seeded_models
               if (m.provider, m.model_id, m.version)
               == ("openai", "gpt-4o", "1")]

    route_query = Q()
    for feature, priority, provider, model_id, version in SEEDED_ROUTES:
        route_query |= Q(
            feature=feature, priority=priority,
            model__provider=provider, model__model_id=model_id,
            model__version=version,
        )
    # Seeded fallbacks at any priority (slots shift when an operator
    # model is inserted/re-ordered); see SEEDED_FALLBACK_MODELS.
    for provider, model_id, version in SEEDED_FALLBACK_MODELS:
        route_query |= Q(
            feature__in=SEEDED_FEATURES,
            model__provider=provider, model__model_id=model_id,
            model__version=version,
        )
    route_query &= ~Q(model__provider__in=PROTECTED_PROVIDERS)
    budget_query = Q()
    for scope, name in SEEDED_BUDGETS:
        budget_query |= Q(scope=scope, name=name)
    incident_query = Q()
    for feature, provider, model_id, error in SEEDED_INCIDENTS:
        incident_query |= Q(feature=feature, provider=provider,
                            model_id=model_id, error=error)

    draft_pks = [
        draft.pk
        for draft in AIContentDraft.objects.filter(
            title__in=SEEDED_DRAFT_TITLES,
        ).only("pk", "body")
        if any(marker in json.dumps(draft.body or {})
               for marker in SEEDED_DRAFT_BODY_MARKERS)
    ]
    tutor_pks = list(TutorConversation.objects.filter(
        title__in=SEEDED_TUTOR_TITLES,
        student__email="student1@aviato.test",
    ).values_list("pk", flat=True))
    budget_pks = list(AIBudget.objects.filter(budget_query)
                      .values_list("pk", flat=True))

    usage_query = Q()
    for capability, cost in SEEDED_SPEND:
        usage_query |= Q(
            model_id__in=gpt_ids, capability=capability, cost=cost,
            input_tokens=0, output_tokens=0,
            actor__email="student1@aviato.test",
        )
    for capability, tokens_in, tokens_out, email in SEEDED_ENGINE_USAGE:
        usage_query |= Q(
            model_id__in=gpt_ids, capability=capability,
            input_tokens=tokens_in, output_tokens=tokens_out,
            actor__email=email,
        )

    sets = [
        ("AIInvocationLog (seed-* request ids)", AIInvocationLog,
         list(AIInvocationLog.objects.filter(
             provider_request_id__startswith="seed-",
         ).values_list("pk", flat=True))),
        ("AIDraftEvent (of seeded drafts)", AIDraftEvent,
         list(AIDraftEvent.objects.filter(draft_id__in=draft_pks)
              .values_list("pk", flat=True))),
        ("TutorMessage (of seeded threads)", TutorMessage,
         list(TutorMessage.objects.filter(conversation_id__in=tutor_pks)
              .values_list("pk", flat=True))),
        ("AIContentDraft (seeded titles + body markers)", AIContentDraft,
         draft_pks),
        ("TutorConversation (seeded titles)", TutorConversation, tutor_pks),
        ("AIBudgetAlert (of seeded budgets)", AIBudgetAlert,
         list(AIBudgetAlert.objects.filter(budget_id__in=budget_pks)
              .values_list("pk", flat=True))),
        ("AIBudget (seeded allowances)", AIBudget, budget_pks),
        ("AIIncident (seeded errors)", AIIncident,
         list(AIIncident.objects.filter(incident_query)
              .values_list("pk", flat=True))),
        ("AIUsageLog (seeded spend tuples)", AIUsageLog,
         list(AIUsageLog.objects.filter(usage_query)
              .values_list("pk", flat=True))
         if gpt_ids else []),
        ("AIFeatureRoute (seeded routes)", AIFeatureRoute,
         list(AIFeatureRoute.objects.filter(route_query)
              .values_list("pk", flat=True))),
    ]

    # Seeded AIModel rows go last, and only if nothing outside the purge
    # set still references them (a real route/budget/evaluation pointing
    # at gpt-4o keeps the registry row).
    scheduled = {}
    for _label, model, pks in sets:
        scheduled.setdefault(model, set()).update(pks)
    deletable, kept = [], []
    for seeded in seeded_models:
        blockers = []
        for rel in AIModel._meta.related_objects:
            refs = rel.related_model.objects.filter(
                **{rel.field.name: seeded},
            ).exclude(pk__in=scheduled.get(rel.related_model, set()))
            count = refs.count()
            if count:
                blockers.append(
                    f"{rel.related_model.__name__} x{count}")
        if blockers:
            kept.append((seeded, blockers))
        else:
            deletable.append(seeded.pk)
    sets.append(("AIModel (seeded registry rows, unreferenced)",
                 AIModel, deletable))
    return sets, kept


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Delete the matched rows. Without this flag the command "
                 "is a dry run and deletes nothing.",
        )

    def handle(self, *args, **options):
        sets, kept_models = _collect()
        total = sum(len(pks) for _label, _model, pks in sets)

        mode = "APPLY" if options["apply"] else "DRY RUN (nothing deleted)"
        self.stdout.write(f"purge_seeded_ai_demo_data — {mode}")
        for label, _model, pks in sets:
            self.stdout.write(f"  {label}: {len(pks)}")
        for seeded, blockers in kept_models:
            self.stdout.write(self.style.WARNING(
                f"  AIModel {seeded.provider}/{seeded.model_id} "
                f"v{seeded.version} KEPT — still referenced by "
                f"{', '.join(blockers)}"
            ))
        self.stdout.write(f"  Total matched: {total}")

        if not options["apply"]:
            if total:
                self.stdout.write(
                    "Re-run with --apply to delete these rows.")
            else:
                self.stdout.write(
                    "No seeded AI demo data found — nothing to do.")
            return
        if not total:
            self.stdout.write("Nothing to delete.")
            return

        with transaction.atomic():
            for label, model, pks in sets:
                if not pks:
                    continue
                # Queryset delete on purpose for AIInvocationLog: the
                # model's instance delete() refuses (append-only audit
                # log), and removing fabricated seed rows is exactly the
                # operator action that guard must not block. The hash
                # chain seam this leaves is documented in the docstring.
                deleted, _detail = model.objects.filter(pk__in=pks).delete()
                self.stdout.write(f"  Deleted {label}: {deleted}")
        self.stdout.write(self.style.SUCCESS(
            f"Purged {total} seeded AI demo rows."))
