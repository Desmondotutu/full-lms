"""
Sprint 18 — the routing, budget and failover engine.

One entry point matters: :func:`generate`. Everything in §3.8 goes through it,
so the three operational guarantees are enforced in one place rather than
re-implemented per feature:

* **a budget breach stops the call before it spends**, and warns before the
  ceiling is reached;
* **a dead provider is stepped over**, down a priority-ordered chain, and every
  failed attempt is logged as an :class:`~ai.ops_models.AIIncident`;
* **when the whole chain is gone the request is refused**, not faked — and that
  refusal is logged too, because "AI is down" and "AI silently answered from a
  cache" must be distinguishable after the fact.

Design notes worth keeping:

*Validation happens outside the transaction.* A refused call still writes its
incident row, because "we refused to spend" is exactly the event an operator
wants to see.

*The caller cannot supply a provider.* :func:`generate` takes a **feature**, and
the route decides which model serves it. Letting a feature name its own model is
how a deployment ends up with an unapproved model quietly serving the tutor.

*The transport is pluggable.* :func:`set_transport` swaps the thing that
actually talks to a provider, mirroring ``lti.adapters.set_transport`` from
Sprint 17, so the failover tests are deterministic and no test needs a network.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Iterable, Optional

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import (
    AIIncident,
    AIBudget,
    AIBudgetAlert,
    AIFeatureRoute,
)

logger = logging.getLogger(__name__)


# ── Refusals ─────────────────────────────────────────────────────────────────

class AIRefused(Exception):
    """409 — the request is well-formed but the platform will not serve it."""

    def __init__(self, detail: str, *, code: str = "refused", remediation=None):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.remediation = remediation or {}


class AIUnavailable(AIRefused):
    """503 — every route for the feature failed, or none is configured."""


# ── Pluggable transport ──────────────────────────────────────────────────────

@dataclass
class AICompletion:
    """What a transport gives back for one attempt."""

    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    request_id: str = ""
    raw: dict = field(default_factory=dict)


class ProviderFailed(Exception):
    """A single attempt failed. The engine decides whether to step over it."""

    def __init__(self, detail: str, *, code: str = "provider_error"):
        super().__init__(detail)
        self.detail = detail
        self.code = code


_TRANSPORT: Optional[Callable[[Any, str, str, dict], AICompletion]] = None


def set_transport(fn) -> None:
    """
    Install the callable that performs a provider call.

    Signature: ``(model, prompt, input_content, context) -> AICompletion``.
    Raises :class:`ProviderFailed` to signal a provider outage — that is how a
    test kills the primary provider mid-flight.
    """
    global _TRANSPORT
    _TRANSPORT = fn


def get_transport():
    return _TRANSPORT


def _default_transport(model, prompt, input_content, context) -> AICompletion:
    """
    The real path goes through the Sprint-12 backend registry so cost, redaction
    and the invocation log are not bypassed.

    Every test in this sprint installs its own transport, so this function is
    the one path nothing executes — which is exactly how it shipped with a
    wrong keyword to :func:`create_backend` and answered every live tutor
    question with a 500. If the signature below changes, this is the line that
    has to change with it.
    """
    from .services import create_backend

    try:
        backend = create_backend(
            model.provider,
            model.model_id,
            actor=context.get("actor"),
            feature=context.get("feature", ""),
        )
    except TypeError as exc:  # a signature drift, not a provider outage
        raise ProviderFailed(f"provider backend misconfigured: {exc}",
                             code="backend_misconfigured") from exc

    if backend is None:
        # `create_backend` answers None for an unknown provider rather than
        # raising. Calling `.evaluate` on None is the 500 this guard exists to
        # prevent, and a misconfiguration must look like an incident, not a
        # crash.
        raise ProviderFailed(
            f"no backend configured for provider '{model.provider}' "
            f"and model '{model.model_id}'",
            code="no_backend",
        )

    response = backend.evaluate(prompt, input_content, **context.get("kwargs", {}))
    # AIResponse has no ``output_text`` field — the model's content text
    # is ``raw_response`` (every backend's _call_api returns the content
    # string, which evaluate() stores there verbatim), with the parsed
    # ``feedback_text`` as fallback for scoring-shaped replies. Reading
    # a non-existent attribute here made every live generation return
    # empty text while output_tokens were real (FreeLLM empty_reply,
    # 27-28 Dec 2026); tests never caught it because they all install
    # their own transport. tests/ai/test_default_transport.py now
    # exercises this function directly.
    text = (
        getattr(response, "raw_response", "")
        or getattr(response, "feedback_text", "")
        or ""
    )
    return AICompletion(
        text=text if isinstance(text, str) else str(text),
        input_tokens=getattr(response, "input_tokens", 0) or 0,
        output_tokens=getattr(response, "output_tokens", 0) or 0,
        request_id=getattr(response, "request_id", "") or "",
        raw={"status": getattr(response, "status", "")},
    )


def _transport():
    return _TRANSPORT or _default_transport


# ── Result ───────────────────────────────────────────────────────────────────

@dataclass
class AIGeneration:
    """The outcome of :func:`generate`, however many attempts it took."""

    text: str
    model: Any = None
    provider: str = ""
    attempts: int = 1
    #: Human-readable description of what was tried, e.g.
    #: ``["gpt-4o (priority 1) failed: timeout", "claude-3 served"]``.
    trail: list = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal("0")
    degraded: bool = False
    from_cache: bool = False

    @property
    def model_name(self) -> str:
        return getattr(self.model, "display_name", "") if self.model else ""

    @property
    def served_by_fallback(self) -> bool:
        return self.attempts > 1


# ── Routing (task 1) ──────────────────────────────────────────────────────────

def route_chain(feature: str, *, only_production: bool = True) -> list[AIFeatureRoute]:
    """
    The ordered chain for ``feature``.

    A route whose model is not ``production`` is skipped by default: pointing a
    student-facing feature at a development model is a mistake, and the safe
    reading of it is "not configured" rather than "try it anyway".
    """
    qs = (
        AIFeatureRoute.objects
        .filter(feature=feature, is_active=True)
        .select_related("model")
        .order_by("priority")
    )
    if only_production:
        qs = qs.filter(model__deployment_status="production")
    return list(qs)


def assign_provider(*, feature: str, model, priority: int) -> AIFeatureRoute:
    """
    Point a feature at a model. Re-using a priority **replaces** that slot
    rather than failing: an operator re-ordering a chain should not have to
    remember to delete the row they are displacing.
    """
    route, _created = AIFeatureRoute.objects.update_or_create(
        feature=feature, priority=priority,
        defaults={"model": model, "is_active": True},
    )
    return route


# ── Budgets (task 2) ─────────────────────────────────────────────────────────

def _period_spend(budget: AIBudget) -> Decimal:
    """
    Spend attributed to this budget since the period began.

    One ledger for every scope: :class:`~ai.models.AIUsageLog` is the cost
    ledger and, as of Sprint 18, carries a course and an actor on every row.
    Summing two different tables would mean two places where a cost can be
    missing from one and present in the other, and a budget that disagrees
    with its own report.
    """
    from .models import AIUsageLog

    qs = AIUsageLog.objects.filter(created_at__gte=budget.month_start)
    if budget.scope == "provider":
        qs = qs.filter(model_id=budget.model_id)
    elif budget.scope == "course":
        qs = qs.filter(course_offering_id=budget.course_offering_id)
    elif budget.scope == "user":
        qs = qs.filter(actor_id=budget.user_id)
    total = qs.aggregate(total=Sum("cost"))["total"]
    # Quantised to the column's own precision so a budget with no spend reads
    # "$0.000000" like every other money string in the API, rather than "$0"
    # from `Decimal(0)` and forcing each client to special-case it.
    return Decimal(total or 0).quantize(Decimal("0.000001"))


# ``applies_to`` filters in Python because which budgets govern a request
# depends on all three dimensions at once; the row count is small and bounded
# by the number of budgets an administrator has created.
_SCOPE_SPECIFICITY = {"provider": 0, "user": 1, "course": 2, "tenant": 3}


def applicable_budgets(*, model=None, course_offering_id=None,
                       user_id=None) -> list[AIBudget]:
    """Every active budget that governs this request, most specific first."""
    return sorted(
        (b for b in AIBudget.objects.filter(is_active=True)
         if b.applies_to(model=model, course_offering_id=course_offering_id,
                         user_id=user_id)),
        key=_budget_specificity,
    )


def _budget_specificity(budget: AIBudget) -> int:
    return _SCOPE_SPECIFICITY.get(budget.scope, 9)


def _alert_once(*, budget: AIBudget, level: str, spend: Decimal,
                feature: str, actor=None) -> Optional[AIBudgetAlert]:
    """Raise the alert for this budget/period/level, at most once."""
    alert, created = AIBudgetAlert.objects.get_or_create(
        budget=budget, period_start=budget.month_start, level=level,
        defaults={
            "spend_usd": spend,
            "limit_usd": budget.limit_usd,
            "feature": feature or "",
            "actor": actor if getattr(actor, "pk", None) else None,
            "message": f"{budget.name}: {level} at ${spend} of ${budget.limit_usd}",
        },
    )
    return alert if created else None


@dataclass
class BudgetVerdict:
    """The answer to "may this call proceed, and should anyone be told?"."""

    allowed: bool
    reason: str = ""
    budget: Optional[AIBudget] = None
    spend: Decimal = Decimal("0")
    limit: Decimal = Decimal("0")
    alerts: list = field(default_factory=list)

    @property
    def pct_used(self) -> int:
        if not self.limit:
            return 0
        return int((self.spend / self.limit) * 100)


def check_budget(*, model=None, course_offering_id=None, user_id=None,
                 feature: str = "", actor=None,
                 projected_cost: Decimal = Decimal("0")) -> BudgetVerdict:
    """
    Decide whether a call may proceed.

    The budget is checked **before** the call, against spend so far plus what
    this call is projected to cost. Checking after the fact can only ever
    report an overspend; this refuses one. A projection of 0 still catches the
    "already at the ceiling" case, which is the common one.
    """
    verdict = BudgetVerdict(allowed=True)
    blocker: Optional[BudgetVerdict] = None

    # Every applicable budget is examined, even after one has already refused
    # the call. Blocking has to short-circuit the *decision*, not the
    # *alerting*: a spent provider ceiling used to return here on the first
    # iteration, so the tenant allowance sitting at 97% of its limit — well
    # past its 80% warning — never raised the warning it exists to raise.
    for budget in applicable_budgets(
        model=model, course_offering_id=course_offering_id, user_id=user_id,
    ):
        spend = _period_spend(budget)
        projected = spend + Decimal(projected_cost or 0)

        if projected > budget.limit_usd:
            if budget.hard_stop:
                _alert_once(budget=budget, level="blocked", spend=projected,
                            feature=feature, actor=actor)
                if blocker is None:
                    blocker = BudgetVerdict(
                        allowed=False, reason=_breach_message(budget, projected),
                        budget=budget, spend=projected, limit=budget.limit_usd,
                    )
            else:
                # Soft budget: overspend is permitted, so it does not block —
                # but it is still a breach worth alerting on.
                alert = _alert_once(budget=budget, level="blocked", spend=projected,
                                    feature=feature, actor=actor)
                if alert:
                    verdict.alerts.append(alert)

        if spend >= budget.limit_usd * budget.warning_threshold:
            alert = _alert_once(budget=budget, level="warning", spend=spend,
                                feature=feature, actor=actor)
            if alert:
                verdict.alerts.append(alert)

        verdict.budget = verdict.budget or budget
        verdict.spend = max(verdict.spend, projected)
        verdict.limit = max(verdict.limit, budget.limit_usd)

    return blocker or verdict


def _breach_message(budget: AIBudget, spend: Decimal) -> str:
    return (
        f"The {budget.get_scope_display()} budget '{budget.name}' is spent "
        f"(${spend} of ${budget.limit_usd}). Raise the limit or wait for next month."
    )


def cost_report(*, period_start=None, course_offering_id=None, user_id=None,
                model_id=None) -> dict:
    """
    Spend grouped for a cost report (task 2's reporting half).

    Grouped by provider and model, because "where did the money go" is asked
    about models; the caller filters by course, user or model to answer the
    narrower questions. ``by_feature`` is included because a single expensive
    feature is usually the answer.
    """
    from django.db.models import Count

    from .models import AIUsageLog

    period_start = period_start or timezone.now().date().replace(day=1)
    qs = AIUsageLog.objects.filter(created_at__gte=period_start)
    if model_id:
        qs = qs.filter(model_id=model_id)
    if course_offering_id:
        qs = qs.filter(course_offering_id=course_offering_id)
    if user_id:
        qs = qs.filter(actor_id=user_id)

    rows = list(
        qs.values("model__provider", "model__display_name", "capability")
        .annotate(
            cost=Sum("cost"),
            calls=Count("pk"),
            tokens=Sum("input_tokens") + Sum("output_tokens"),
        )
        .order_by("-cost")
    )

    total = sum((Decimal(r["cost"] or 0) for r in rows), Decimal("0"))
    by_feature: dict = {}
    for row in rows:
        key = row["capability"] or "uncategorised"
        bucket = by_feature.setdefault(key, {"cost": Decimal("0"), "calls": 0})
        bucket["cost"] += Decimal(row["cost"] or 0)
        bucket["calls"] += row["calls"] or 0

    return {
        "period_start": period_start,
        "total_usd": total,
        "call_count": sum(r["calls"] or 0 for r in rows),
        "rows": rows,
        "by_feature": {k: dict(v) for k, v in sorted(by_feature.items())},
    }


# ── Failover (task 3) ────────────────────────────────────────────────────────

def generate(*, feature: str, prompt: str, input_content: str = "",
             context: dict | None = None, actor=None,
             course_offering=None, course_offering_id=None, user_id=None,
             model=None, estimated_cost: Decimal = Decimal("0")) -> AIGeneration:
    """
    Run ``feature`` through its route chain, stepping over providers that fail.

    ``model`` may be passed to *pin* a specific route (the model selector
    feature). When pinned, the pinned model goes first but the rest of the
    chain still stands behind it — an instructor who picked a model should not
    be the reason a student's generation dies.

    Raises :class:`AIUnavailable` when nothing can serve the request, after
    logging an incident with ``all_providers_down=True``.
    """
    context = context or {}
    # The actor and feature are always passed down to the transport: the real
    # one needs them for the invocation log and the provider registry, and a
    # caller that forgot them should not silently produce an unattributed
    # call. Merged rather than overwritten so a feature's own context survives.
    context = {**context, "actor": actor, "feature": feature}
    if course_offering is not None and course_offering_id is None:
        course_offering_id = getattr(course_offering, "pk", course_offering)

    chain = route_chain(feature)
    if model is not None:
        pinned = [r for r in chain if r.model_id == model.pk]
        if not pinned:
            chain = [r for r in chain if r.model_id == model.pk] + chain
        else:
            head = pinned[0]
            chain = [head] + [r for r in chain if r.pk != head.pk]

    if not chain:
        _log_incident(
            feature=feature, provider="", model_id="", error="no route configured",
            attempted_chain=[], served_by="", resolved_by="degraded",
            all_providers_down=True, actor=actor, course_offering_id=course_offering_id,
        )
        raise AIUnavailable(
            f"No AI model is configured for '{feature}'. An administrator must "
            f"assign one before this feature can run.",
            code="no_route",
            remediation={"action": "assign_provider", "feature": feature},
        )

    # Budget first: refuse before the first attempt, not after the chain is
    # exhausted and the money is already spent.
    verdict = check_budget(
        model=chain[0].model, course_offering_id=course_offering_id,
        user_id=user_id or getattr(actor, "pk", None), feature=feature,
        actor=actor, projected_cost=estimated_cost,
    )
    if not verdict.allowed:
        raise AIRefused(verdict.reason, code="budget_exceeded",
                        remediation={"action": "raise_budget",
                                     "budget": verdict.budget.name})

    transport = _transport()
    attempted: list = []
    errors: list = []
    failed: list = []

    for route in chain:
        label = f"{route.model.display_name} (priority {route.priority})"
        started = time.monotonic()
        try:
            completion = transport(route.model, prompt, input_content, context)
        except ProviderFailed as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            errors.append(f"{label} failed: {exc.detail}")
            attempted.append(f"{label} — {exc.code}")
            failed.append(route)
            _log_incident(
                feature=feature, provider=route.model.provider, model_id=route.model.model_id,
                error=exc.detail, latency_ms=latency_ms, attempted_chain=list(attempted),
                served_by="", resolved_by="none",
                all_providers_down=False, actor=actor,
                course_offering_id=course_offering_id,
            )
            continue

        latency_ms = int((time.monotonic() - started) * 1000)
        cost = _cost_for(route.model, completion)
        trail = attempted + [f"{label} served"]
        if failed:
            # The incident is *about the route that died*, not the one that
            # served — naming the survivor here would tell an operator the
            # healthy provider had an outage.
            primary_failure = failed[0]
            _log_incident(
                feature=feature, provider=primary_failure.model.provider,
                model_id=primary_failure.model.model_id,
                error="; ".join(errors), latency_ms=latency_ms,
                attempted_chain=list(attempted), served_by=route.model.display_name,
                resolved_by="failover", all_providers_down=False, actor=actor,
                course_offering_id=course_offering_id,
            )
        _record_success(
            actor=actor, feature=feature, route=route, completion=completion,
            cost=cost, latency_ms=latency_ms, course_offering_id=course_offering_id,
        )
        return AIGeneration(
            text=completion.text, model=route.model, provider=route.model.provider,
            attempts=len(attempted) + 1, trail=trail,
            input_tokens=completion.input_tokens, output_tokens=completion.output_tokens,
            cost=cost, degraded=bool(attempted),
        )

    _log_incident(
        feature=feature, provider="", model_id="",
        error="; ".join(errors) or "every route failed",
        attempted_chain=attempted, served_by="", resolved_by="degraded",
        all_providers_down=True, actor=actor, course_offering_id=course_offering_id,
    )
    raise AIUnavailable(
        f"Every AI provider for '{feature}' is unavailable. The request was not "
        f"served rather than answered from somewhere cheaper.",
        code="all_providers_down",
        remediation={"action": "check_ai_incidents", "feature": feature},
    )


def _cost_for(model, completion: AICompletion) -> Decimal:
    return (
        (Decimal(model.cost_per_1k_input_tokens or 0) * completion.input_tokens / 1000)
        + (Decimal(model.cost_per_1k_output_tokens or 0) * completion.output_tokens / 1000)
    ).quantize(Decimal("0.000001"))


def _log_incident(**kwargs) -> AIIncident:
    """Every incident is written outside any caller's transaction.

    The caller may roll back on refusal; the incident is the reason we know to
    roll back, so it must not be part of that rollback.
    """
    with transaction.atomic():
        return AIIncident.objects.create(**{
            "feature": kwargs.get("feature", ""),
            "provider": kwargs.get("provider", "") or "",
            "model_id": kwargs.get("model_id", "") or "",
            "error": kwargs.get("error", "") or "",
            "latency_ms": kwargs.get("latency_ms", 0) or 0,
            "attempted_chain": kwargs.get("attempted_chain") or [],
            "served_by": kwargs.get("served_by", "") or "",
            "resolved_by": kwargs.get("resolved_by", "none"),
            "all_providers_down": bool(kwargs.get("all_providers_down")),
            "actor": kwargs.get("actor") if getattr(kwargs.get("actor"), "pk", None) else None,
            "course_offering_id": kwargs.get("course_offering_id") or None,
        })


def log_unusable_reply(*, feature: str, provider: str = "", model_id: str = "",
                       code: str, detail: str, attempted_chain=None,
                       actor=None, course_offering_id=None) -> AIIncident:
    """
    Record a served reply that the caller had to refuse as unusable.

    ``generate`` only logs incidents for transport failures, so a gateway
    that answers HTTP 200 with empty or non-JSON content left no trace on
    AI Operations — "Nothing has failed" while every generation was being
    refused (27 Dec 2026 FreeLLM retest). The provider did fail the
    request; it just failed it politely. Log it as one.
    """
    # The success trail ends "{label} served" — true at transport level,
    # misleading on the incident list, where it reads as though the
    # request succeeded. Say what actually happened to the reply.
    chain = [
        f"{step[:-len(' served')]} replied — unusable"
        if isinstance(step, str) and step.endswith(" served") else step
        for step in (attempted_chain or [])
    ]
    return _log_incident(
        feature=feature, provider=provider, model_id=model_id,
        error=f"{code}: {detail}",
        attempted_chain=chain,
        served_by="", resolved_by="none", all_providers_down=False,
        actor=actor, course_offering_id=course_offering_id,
    )


def _record_success(*, actor, feature: str, route: AIFeatureRoute,
                    completion: AICompletion, cost: Decimal,
                    latency_ms: int, course_offering_id=None) -> None:
    """
    Write the success to the cost ledger.

    The row carries the course and the actor as well as the cost, because a
    budget is scoped to a course or a user and unattributed spend cannot be
    charged to either. ``AIInvocationLog`` is written separately by the
    Sprint 12 provider layer — this function must not double-count, so it does
    not touch the hash chain.
    """
    from .models import AIUsageLog

    with transaction.atomic():
        AIUsageLog.objects.create(
            model=route.model,
            tenant_schema="",
            capability=feature,
            course_offering_id=course_offering_id or None,
            actor=actor if getattr(actor, "pk", None) else None,
            input_tokens=completion.input_tokens, output_tokens=completion.output_tokens,
            latency_ms=latency_ms, cost=cost, success=True,
        )


def incident_summary(*, since=None) -> dict:
    """What an operator looks at when AI is misbehaving."""
    qs = AIIncident.objects.all()
    if since:
        qs = qs.filter(created_at__gte=since)
    down = qs.filter(all_providers_down=True)
    return {
        "total": qs.count(),
        "degraded": down.count(),
        "recovered_by_failover": qs.filter(resolved_by="failover").count(),
        "last_degraded_at": down.order_by("-created_at")
                                  .values_list("created_at", flat=True).first(),
    }