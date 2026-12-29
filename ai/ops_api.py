"""
Sprint 18 — the API surface for AI operations.

Deliberately thin. Every decision here was already made in ``ai.ops``,
``ai.drafts``, ``ai.tutor`` and ``ai.design``, and this module's only jobs are
to translate an HTTP request into one of those calls and to translate the
exception it raised back into a status code. Putting policy in a viewset is
how a rule ends up enforced in three places and none of them correctly.

The translation is uniform:

* **403** — the actor. ``ops.AIRefused`` with ``status == 403``, and every
  ``*Forbidden``/``TutorRefused(403)``.
* **404** — the named thing is not there, or is not yours to see. An incident,
  a budget or a draft from another tenant's schema simply does not exist.
* **409** — the request was legitimate and the *state* refused it: a budget
  ceiling, an exhausted route chain, a draft already published.
* **503** — every provider is down. Distinct from 409 on purpose: 503 is what a
  load balancer should back off from, and what the UI shows as "try again",
  while 409 means "do something different".

Every refusal body carries ``code``, ``detail`` and ``remediation`` — the same
shape Sprint 16 established, so one client helper reads all of them.
"""

from __future__ import annotations

from decimal import Decimal

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.rbac import Permission, effective_system_roles, has_permission

from . import design, drafts, ops, tutor
from .models import (
    AI_FEATURE_CHOICES,
    AIBudget,
    AIBudgetAlert,
    AIContentDraft,
    AIDraftEvent,
    AIIncident,
    AIFeatureRoute,
    TutorConversation,
    TutorMessage,
)

_FEATURE_LABELS = dict(AI_FEATURE_CHOICES)


def _has(user, *permissions: Permission) -> bool:
    """Permission check (28 Dec 2026 ruling).

    Replaces the old role-slug helpers (is_superuser / is_staff /
    role == "admin" and friends), which missed institution_admin /
    platform_admin / ai_administrator unless they also happened to be
    is_staff, and admitted any is_staff account. AI configuration is
    now permission-based: institution_admin, platform_admin and
    ai_administrator hold these by default, and an admin can grant
    them explicitly via a CustomRole.
    """
    return any(has_permission(user, perm) for perm in permissions)


def _forbidden(detail: str) -> Response:
    return Response(
        {"code": "forbidden", "detail": detail, "remediation": {}},
        status=status.HTTP_403_FORBIDDEN,
    )


# ── Refusal translation ──────────────────────────────────────────────────────

def refusal(exc, *, default_status: int = 409) -> Response:
    """One place that turns a Sprint 18 refusal into an HTTP response."""
    detail = getattr(exc, "detail", str(exc))
    code = getattr(exc, "code", "refused")
    remediation = getattr(exc, "remediation", {}) or {}
    http_status = getattr(exc, "status", None) or default_status

    if code in {"all_providers_down", "no_route"}:
        http_status = status.HTTP_503_SERVICE_UNAVAILABLE

    body = {"code": code, "detail": detail, "remediation": remediation}
    raw = getattr(exc, "raw", "")
    if raw:
        # The model's own reply, so an instructor can judge it rather than
        # trust a validator. Only ever the generated content — never student
        # data, which is redacted upstream of anything that reaches here.
        body["raw_response"] = raw[:4000]
    return Response(body, status=http_status)


def _spend_alerts(budget: AIBudget):
    return [{
        "level": a.level,
        "spend_usd": str(a.spend_usd),
        "limit_usd": str(a.limit_usd),
        "message": a.message,
        "created_at": a.created_at,
    } for a in budget.alerts.all()]


# ── Serializers ──────────────────────────────────────────────────────────────

class FeatureRouteSerializer(serializers.ModelSerializer):
    model_display = serializers.CharField(source="model.display_name", read_only=True)
    provider = serializers.CharField(source="model.provider", read_only=True)
    deployment_status = serializers.CharField(source="model.deployment_status",
                                              read_only=True)

    class Meta:
        model = AIFeatureRoute
        fields = ["id", "feature", "model", "model_display", "provider",
                  "deployment_status", "priority", "is_active", "skip_on_failure",
                  "notes"]


class BudgetSerializer(serializers.ModelSerializer):
    spend_usd = serializers.SerializerMethodField()
    pct_used = serializers.SerializerMethodField()
    scope_display = serializers.CharField(source="get_scope_display", read_only=True)
    model_display = serializers.CharField(source="model.display_name",
                                          read_only=True)
    alerts = serializers.SerializerMethodField()

    class Meta:
        model = AIBudget
        fields = ["id", "scope", "scope_display", "name", "limit_usd",
                  "warning_threshold", "hard_stop", "model", "model_display",
                  "course_offering", "user", "is_active", "spend_usd",
                  "pct_used", "alerts"]

    def get_spend_usd(self, obj) -> str:
        return str(ops._period_spend(obj))

    def get_pct_used(self, obj) -> int:
        spend = ops._period_spend(obj)
        if not obj.limit_usd:
            return 0
        return int((spend / obj.limit_usd) * 100)

    def get_alerts(self, obj):
        return _spend_alerts(obj)


class IncidentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIIncident
        fields = ["id", "feature", "provider", "model_id", "error", "latency_ms",
                  "attempted_chain", "served_by", "resolved_by",
                  "all_providers_down", "created_at"]


class DraftEventSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = AIDraftEvent
        fields = ["id", "action", "actor_name", "from_status", "to_status",
                  "code", "detail", "version", "created_at"]

    def get_actor_name(self, obj) -> str:
        if not obj.actor:
            return ""
        return f"{obj.actor.first_name} {obj.actor.last_name}".strip() or obj.actor.email


class DraftSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    visible_to_student = serializers.SerializerMethodField()
    version_count = serializers.SerializerMethodField()
    requested_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    course_offering_label = serializers.SerializerMethodField()

    class Meta:
        model = AIContentDraft
        fields = ["id", "kind", "kind_display", "feature", "status", "title", "body",
                  "target", "course_offering", "course_offering_label", "version",
                  "parent", "latest",
                  "model_name", "provider_name", "is_ai_generated",
                  "visible_to_student", "version_count", "requested_by_name",
                  "approved_by_name", "published_at", "created_at", "updated_at"]

    def get_course_offering_label(self, obj) -> str:
        """Human course context for the approval desk.

        Draft titles are often generic ("Assessment — 1 outcome(s)"), so
        without the course two drafts from different courses are
        indistinguishable rows. Empty when the draft has no offering
        (flight/compliance kinds name their subject in ``target``).
        """
        offering = obj.course_offering
        if not offering:
            return ""
        course = offering.course
        label = f"{course.code} · {course.title}" if course else ""
        if offering.section:
            label = f"{label} (Section {offering.section})" if label else ""
        return label

    def get_visible_to_student(self, obj) -> bool:
        return obj.visible_to_student()

    def get_version_count(self, obj) -> int:
        return len(drafts.version_history(obj))

    def get_requested_by_name(self, obj) -> str:
        if not obj.requested_by:
            return ""
        return (f"{obj.requested_by.first_name} {obj.requested_by.last_name}"
                ).strip() or obj.requested_by.email

    def get_approved_by_name(self, obj) -> str:
        if not obj.approved_by:
            return ""
        return (f"{obj.approved_by.first_name} {obj.approved_by.last_name}"
                ).strip() or obj.approved_by.email


class TutorMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = TutorMessage
        fields = ["id", "role", "body", "citations", "was_redacted", "redactions",
                  "blocked", "guardrail", "model_name", "provider_name",
                  "degraded", "created_at"]


class TutorThreadSummarySerializer(serializers.Serializer):
    """Deliberately a summary, not a transcript."""

    conversation_id = serializers.IntegerField()
    student_name = serializers.CharField()
    title = serializers.CharField()
    message_count = serializers.IntegerField()
    blocked_count = serializers.IntegerField()
    reviewed = serializers.BooleanField()
    reviewed_by_name = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()


class ModelOptionSerializer(serializers.Serializer):
    """I11 — the selector's options, with the hint and the cost preview."""

    id = serializers.IntegerField()
    display_name = serializers.CharField()
    provider = serializers.CharField()
    recommended = serializers.BooleanField()
    reason = serializers.CharField()
    priority = serializers.IntegerField()
    estimated_cost_usd = serializers.DecimalField(max_digits=12, decimal_places=6)


# ── Feature routes (task 1) ──────────────────────────────────────────────────

class FeatureRouteViewSet(viewsets.ModelViewSet):
    """
    Who may point which feature at which model.

    Reads stay open to any signed-in user (the generation drawer needs
    "Powered by" / model names). Writes need ``ai.providers.manage`` —
    institution_admin, platform_admin, ai_administrator, or an explicit
    CustomRole grant — because a route is a statement about what the
    institution has approved, and an instructor changing it would make the
    feature-to-provider mapping self-certifying.
    """

    serializer_class = FeatureRouteSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None
    queryset = AIFeatureRoute.objects.select_related("model").order_by(
        "feature", "priority")

    @staticmethod
    def _forbidden():
        return Response(
            {"code": "forbidden",
             "detail": "Only an administrator may change which model serves a feature.",
             "remediation": {}},
            status=status.HTTP_403_FORBIDDEN,
        )

    def list(self, request, *args, **kwargs):
        feature = request.query_params.get("feature")
        qs = self.get_queryset()
        if feature:
            qs = qs.filter(feature=feature)
        return Response(self.get_serializer(qs, many=True).data)

    def create(self, request, *args, **kwargs):
        # Checked here rather than in a `perform_*` hook: raising from a hook
        # escapes as a 500, which would tell an instructor "server error" for
        # what is a permissions question.
        if not _has(request.user, Permission.AI_PROVIDERS_MANAGE):
            return self._forbidden()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(self.get_serializer(serializer.save()).data,
                        status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        if not _has(request.user, Permission.AI_PROVIDERS_MANAGE):
            return self._forbidden()
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not _has(request.user, Permission.AI_PROVIDERS_MANAGE):
            return self._forbidden()
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=["get"], url_path="features")
    def features(self, request):
        """The feature vocabulary, with the live chain length for each."""
        rows = (AIFeatureRoute.objects.filter(is_active=True)
                .values("feature").annotate(models=Count("id")))
        counts = {r["feature"]: r["models"] for r in rows}
        known = [{"feature": value, "label": label,
                  "models": counts.get(value, 0)}
                 for value, label in AI_FEATURE_CHOICES]
        for feature, count in sorted(counts.items()):
            if not any(k["feature"] == feature for k in known):
                known.append({"feature": feature, "label": feature, "models": count})
        return Response({"features": known})


# ── Budgets (task 2) ─────────────────────────────────────────────────────────

class BudgetViewSet(viewsets.ModelViewSet):
    serializer_class = BudgetSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None
    queryset = AIBudget.objects.select_related("model").order_by("scope", "name")

    def _forbidden(self):
        return Response(
            {"code": "forbidden",
             "detail": "Only an administrator may set or change a budget.",
             "remediation": {}},
            status=status.HTTP_403_FORBIDDEN,
        )

    def _may_read(self, request) -> bool:
        return _has(request.user, Permission.AI_BUDGET_MANAGE,
                    Permission.AI_AUDIT_VIEW)

    def list(self, request, *args, **kwargs):
        if not self._may_read(request):
            return _forbidden(
                "Only AI administrators may read AI budgets.")
        return super().list(request, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        if not self._may_read(request):
            return _forbidden(
                "Only AI administrators may read AI budgets.")
        return super().retrieve(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        if not _has(request.user, Permission.AI_BUDGET_MANAGE):
            return self._forbidden()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        budget = serializer.save()
        return Response(self.get_serializer(budget).data,
                        status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        if not _has(request.user, Permission.AI_BUDGET_MANAGE):
            return self._forbidden()
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not _has(request.user, Permission.AI_BUDGET_MANAGE):
            return self._forbidden()
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["get"], url_path="spend")
    def spend(self, request, pk=None):
        """What this budget has spent this month, and how close it is."""
        if not self._may_read(request):
            return _forbidden(
                "Only AI administrators may read AI budget spend.")
        budget = self.get_object()
        spent = ops._period_spend(budget)
        return Response({
            "budget": budget.name,
            "scope": budget.scope,
            "limit_usd": str(budget.limit_usd),
            "spend_usd": str(spent),
            "remaining_usd": str(max(Decimal("0"), budget.limit_usd - spent)),
            "pct_used": int((spent / budget.limit_usd * 100)) if budget.limit_usd else 0,
            "hard_stop": budget.hard_stop,
            "alerts": _spend_alerts(budget),
        })

    @action(detail=False, methods=["get"], url_path="cost-report")
    def cost_report(self, request):
        """
        Spend by model and feature (task 2's reporting half).

        AI spend is an administrator/auditor surface (28 Dec 2026
        ruling): ``ai.budget.manage`` or ``ai.audit.view`` only — an
        instructor or student gets a plain 403, not the numbers.
        """
        if not self._may_read(request):
            return _forbidden(
                "Only AI administrators may read the cost report.")
        report = ops.cost_report()
        return Response({
            "period_start": report["period_start"],
            "total_usd": str(report["total_usd"]),
            "call_count": report["call_count"],
            "rows": [{
                "provider": r["model__provider"],
                "model": r["model__display_name"],
                "feature": r["capability"],
                "cost_usd": str(r["cost"] or 0),
                "calls": r["calls"],
                "tokens": r["tokens"],
            } for r in report["rows"]],
            "by_feature": {k: {"cost_usd": str(v["cost"]), "calls": v["calls"]}
                           for k, v in report["by_feature"].items()},
        })


class BudgetAlertViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = BudgetSerializer
    permission_classes = [IsAuthenticated]
    queryset = AIBudgetAlert.objects.select_related("budget")
    pagination_class = None

    def get_serializer_class(self):
        return _BudgetAlertSerializer

    def get_queryset(self):
        # Unsliced so retrieve() works; list() caps at 200 below.
        return AIBudgetAlert.objects.select_related("budget").order_by("-created_at")

    def list(self, request, *args, **kwargs):
        if not _has(request.user, Permission.AI_BUDGET_MANAGE,
                    Permission.AI_AUDIT_VIEW):
            return _forbidden(
                "Only AI administrators may read AI budget alerts.")
        return Response(
            self.get_serializer(self.get_queryset()[:200], many=True).data)

    def retrieve(self, request, *args, **kwargs):
        if not _has(request.user, Permission.AI_BUDGET_MANAGE,
                    Permission.AI_AUDIT_VIEW):
            return _forbidden(
                "Only AI administrators may read AI budget alerts.")
        return super().retrieve(request, *args, **kwargs)


class _BudgetAlertSerializer(serializers.ModelSerializer):
    budget_name = serializers.CharField(source="budget.name", read_only=True)

    class Meta:
        model = AIBudgetAlert
        fields = ["id", "budget", "budget_name", "period_start", "level",
                  "spend_usd", "limit_usd", "feature", "message", "created_at"]


# ── Incidents (task 3) ───────────────────────────────────────────────────────

class IncidentViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = IncidentSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None
    queryset = AIIncident.objects.order_by("-created_at")

    def _may_read(self, request) -> bool:
        return _has(request.user, Permission.AI_AUDIT_VIEW)

    def list(self, request, *args, **kwargs):
        # A plain 403, not an empty list: "nothing has gone wrong" and
        # "you may not know" are different answers, and the ruling is
        # that incidents are an AI-audit surface.
        if not self._may_read(request):
            return _forbidden(
                "Only AI administrators may read AI incidents.")
        return Response(
            self.get_serializer(self.get_queryset()[:200], many=True).data)

    def retrieve(self, request, *args, **kwargs):
        if not self._may_read(request):
            return _forbidden(
                "Only AI administrators may read AI incidents.")
        return super().retrieve(request, *args, **kwargs)

    def get_queryset(self):
        qs = AIIncident.objects.order_by("-created_at")
        feature = self.request.query_params.get("feature")
        if feature:
            qs = qs.filter(feature=feature)
        if self.request.query_params.get("degraded") == "true":
            qs = qs.filter(all_providers_down=True)
        # Unsliced so retrieve() works; list() caps at 200.
        return qs

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        if not self._may_read(request):
            return _forbidden(
                "Only AI administrators may read AI incidents.")
        return Response(ops.incident_summary())


# ── Drafts and approval (task 8) ─────────────────────────────────────────────

class DraftViewSet(viewsets.ReadOnlyModelViewSet):
    """
    The review desk.

    The whole desk is an administrator surface (28 Dec 2026 ruling):
    institution_admin / platform_admin / ``ai.audit.view`` holders see
    every draft; everyone else sees only drafts they requested, so an
    instructor's own generate → submit → approve → publish drawer flow
    keeps working without exposing colleagues' drafts. **Writes** are
    actions that call the engine, so a transition cannot be skipped by
    PATCHing a status field — the reason the viewset is read-only.
    """

    serializer_class = DraftSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None
    queryset = AIContentDraft.objects.select_related(
        "course_offering__course", "requested_by", "approved_by").order_by("-created_at")

    def get_queryset(self):
        user = self.request.user
        if (
            set(effective_system_roles(user))
            & {"institution_admin", "platform_admin"}
            or _has(user, Permission.AI_AUDIT_VIEW)
        ):
            return super().get_queryset()
        return AIContentDraft.objects.filter(requested_by=user).select_related(
            "course_offering__course", "requested_by", "approved_by"
        ).order_by("-created_at")

    def _draft_or_404(self, pk, *, scoped: bool = False):
        """
        Resolve a draft for a custom action, or a structured 404.

        ``scoped=True`` (submit/revise/history/diff) applies the same
        visibility as list/retrieve — administrators / AI-audit holders
        see the whole desk, everyone else only drafts they requested —
        so knowing a
        pk is not enough to read or mutate somebody else's draft.
        Approve/publish/reject stay unscoped here because the engine
        gates them on oversight *of that draft* (403
        ``not_reviewer`` — whole-desk administrators / AI-audit
        holders, the requester, or staff on the draft's course
        offering), and that audited refusal is the documented answer
        for everyone else, student or colleague alike.
        """
        qs = self.get_queryset() if scoped else (
            AIContentDraft.objects.select_related(
                "course_offering__course", "requested_by", "approved_by"))
        try:
            return qs.get(pk=pk), None
        except (AIContentDraft.DoesNotExist, ValueError, TypeError):
            return None, Response(
                {"code": "no_such_draft",
                 "detail": "That draft does not exist.", "remediation": {}},
                status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=["post"], url_path="submit")
    def submit(self, request, pk=None):
        draft, error = self._draft_or_404(pk, scoped=True)
        if error:
            return error
        try:
            draft = drafts.submit_for_review(actor=request.user, draft=draft)
        except drafts.AIDraftRefused as exc:
            return refusal(exc)
        return Response(self.get_serializer(draft).data)

    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request, pk=None):
        draft, error = self._draft_or_404(pk)
        if error:
            return error
        try:
            draft = drafts.approve(actor=request.user, draft=draft)
        except drafts.AIDraftRefused as exc:
            return refusal(exc)
        return Response(self.get_serializer(draft).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish(self, request, pk=None):
        draft, error = self._draft_or_404(pk)
        if error:
            return error
        try:
            draft = drafts.publish(actor=request.user, draft=draft)
        except drafts.AIDraftRefused as exc:
            return refusal(exc)
        return Response(self.get_serializer(draft).data)

    @action(detail=True, methods=["post"], url_path="reject")
    def reject(self, request, pk=None):
        draft, error = self._draft_or_404(pk)
        if error:
            return error
        try:
            draft = drafts.reject(actor=request.user, draft=draft,
                                  reason=request.data.get("reason", ""))
        except drafts.AIDraftRefused as exc:
            return refusal(exc)
        return Response(self.get_serializer(draft).data)

    @action(detail=True, methods=["post"], url_path="revise")
    def revise(self, request, pk=None):
        body = request.data.get("body")
        if not isinstance(body, dict):
            return Response(
                {"code": "no_body",
                 "detail": "Send the revised content as a JSON object in 'body'.",
                 "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        draft, error = self._draft_or_404(pk, scoped=True)
        if error:
            return error
        try:
            revised = drafts.revise(actor=request.user, draft=draft,
                                    body=body,
                                    title=request.data.get("title", ""))
        except drafts.AIDraftRefused as exc:
            return refusal(exc)
        return Response(self.get_serializer(revised).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="history")
    def history(self, request, pk=None):
        draft, error = self._draft_or_404(pk, scoped=True)
        if error:
            return error
        chain = drafts.version_history(draft)
        return Response({
            # Newest first: a reviewer opening "history" wants the current
            # version at the top, with the ones they replaced below it.
            "versions": [DraftSerializer(d).data for d in reversed(chain)],
            "events": DraftEventSerializer(
                AIDraftEvent.objects.filter(draft__in=chain),
                many=True).data,
        })

    @action(detail=True, methods=["get"], url_path="diff")
    def diff(self, request, pk=None):
        """
        What changed between two versions.

        Resolves to the **tip** of the chain first: asking for the diff of a
        superseded version would otherwise answer "nothing changed" and quietly
        hide the revision that replaced it. ``?against=<draft_id>`` compares two
        named versions explicitly.
        """
        requested, error = self._draft_or_404(pk, scoped=True)
        if error:
            return error
        against_id = request.query_params.get("against")

        if against_id:
            try:
                other = self.get_queryset().get(pk=int(against_id))
            except (AIContentDraft.DoesNotExist, ValueError, TypeError):
                return Response(
                    {"code": "no_such_version",
                     "detail": "That version does not exist.", "remediation": {}},
                    status=status.HTTP_404_NOT_FOUND)
            draft = requested
        else:
            draft = drafts.latest_version(requested)
            other = draft.parent
            if other is None:
                return Response({
                    "changed": False, "versions": [draft.version],
                    "fields_changed": [], "text_diff": [],
                    "note": "This draft has no earlier version to compare with.",
                })
        return Response(drafts.diff_versions(first=other, second=draft))


# ── Tutor (task 4) ───────────────────────────────────────────────────────────

def _content_item(raw):
    """Resolve an optional AI Conversation content item id."""
    if not raw:
        return None, None
    from academic.models import ContentItem

    try:
        return ContentItem.objects.select_related("module").get(pk=raw), None
    except (ContentItem.DoesNotExist, ValueError, TypeError):
        return None, Response(
            {"code": "no_such_content_item",
             "detail": "That content item does not exist.",
             "remediation": {}},
            status=status.HTTP_404_NOT_FOUND)


class TutorAskView(APIView):
    """Ask one grounded question. The only write path into the tutor."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        offering_id = request.data.get("course_offering")
        question = request.data.get("question") or ""
        if not offering_id:
            return Response(
                {"code": "no_offering",
                 "detail": "Name the course offering you are asking about.",
                 "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST)
        from academic.models import CourseOffering

        try:
            offering = CourseOffering.objects.get(pk=offering_id)
        except (CourseOffering.DoesNotExist, ValueError, TypeError):
            return Response(
                {"code": "no_such_offering",
                 "detail": "That course offering does not exist.", "remediation": {}},
                status=status.HTTP_404_NOT_FOUND)

        conversation = None
        conversation_id = request.data.get("conversation")
        if conversation_id:
            try:
                conversation = TutorConversation.objects.get(pk=conversation_id)
            except TutorConversation.DoesNotExist:
                return Response(
                    {"code": "no_such_conversation",
                     "detail": "That conversation does not exist.",
                     "remediation": {}},
                    status=status.HTTP_404_NOT_FOUND)

        content_item, error = _content_item(request.data.get("content_item"))
        if error:
            return error
        try:
            answer = tutor.ask(actor=request.user, course_offering=offering,
                               question=question, conversation=conversation,
                               content_item=content_item)
        except tutor.TutorRefused as exc:
            return refusal(exc)

        return Response({
            "conversation_id": answer.conversation_id,
            "content_item_id": answer.conversation.content_item_id,
            "answer": TutorMessageSerializer(answer).data,
        }, status=status.HTTP_201_CREATED)


class TutorThreadListView(APIView):
    """The instructor's view: threads with a summary, and guardrail totals."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        offering_id = request.query_params.get("course_offering")
        if not offering_id:
            return Response(
                {"code": "no_offering",
                 "detail": "Name the course offering.", "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST)
        from academic.models import CourseOffering

        try:
            offering = CourseOffering.objects.get(pk=offering_id)
        except (CourseOffering.DoesNotExist, ValueError):
            return Response(
                {"code": "no_such_offering",
                 "detail": "That course offering does not exist.",
                 "remediation": {}},
                status=status.HTTP_404_NOT_FOUND)

        content_item, error = _content_item(
            request.query_params.get("content_item"))
        if error:
            return error
        try:
            rows = tutor.threads_for_instructor(
                actor=request.user, course_offering=offering,
                content_item=content_item)
        except tutor.TutorRefused as exc:
            return refusal(exc)

        return Response({
            "threads": [{
                "conversation_id": row["conversation"].pk,
                "content_item_id": row.get("content_item_id"),
                "student_name": row["student_name"],
                "title": row["title"],
                "message_count": row["message_count"],
                "blocked_count": row["blocked_count"],
                "reviewed": row["reviewed"],
                "reviewed_by_name": (f"{row['reviewed_by'].first_name} "
                                     f"{row['reviewed_by'].last_name}"
                                     ).strip() if row["reviewed_by"] else "",
                "created_at": row["conversation"].created_at,
            } for row in rows],
            "guardrails": tutor.guardrail_summary(course_offering=offering),
        })


class TutorTranscriptView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        """POST .../threads/{id}/review/ is routed here with action=review
        via TutorThreadReviewView; see ai.urls."""
        return self._review(request, pk)

    def _review(self, request, pk):
        try:
            conversation = TutorConversation.objects.select_related(
                "course_offering").get(pk=pk)
        except TutorConversation.DoesNotExist:
            return Response(
                {"code": "no_such_conversation",
                 "detail": "That conversation does not exist.",
                 "remediation": {}},
                status=status.HTTP_404_NOT_FOUND)
        try:
            conversation = tutor.mark_reviewed(
                actor=request.user, conversation=conversation)
        except tutor.TutorRefused as exc:
            return refusal(exc)
        return Response({
            "conversation_id": conversation.pk,
            "reviewed": True,
            "reviewed_at": conversation.reviewed_at,
        })

    def get(self, request, pk):
        try:
            conversation = TutorConversation.objects.select_related(
                "course_offering").get(pk=pk)
        except TutorConversation.DoesNotExist:
            return Response(
                {"code": "no_such_conversation",
                 "detail": "That conversation does not exist.", "remediation": {}},
                status=status.HTTP_404_NOT_FOUND)
        try:
            messages = tutor.transcript(actor=request.user,
                                        course_offering=conversation.course_offering,
                                        conversation=conversation)
        except tutor.TutorRefused as exc:
            return refusal(exc)
        return Response({"messages": TutorMessageSerializer(messages, many=True).data})


# ── Generators and the model selector (tasks 5, 6, 7) ────────────────────────

def _generator_failure(exc) -> Response:
    """
    A refusal from either layer becomes the same HTTP answer.

    ``ops.AIRefused`` (budget, provider outage) and
    ``design.GenerationRefused`` (unusable output) are different types with the
    same shape, and a view that only caught one would answer 500 for the other
    — which is exactly how "the AI is down" turns into an unhandled 500 in the
    logs and a blank panel in the UI.
    """
    return refusal(exc, default_status=status.HTTP_409_CONFLICT)


def _offering(request):
    from academic.models import CourseOffering

    offering_id = request.data.get("course_offering")
    if not offering_id:
        return None, Response(
            {"code": "no_offering",
             "detail": "Name the course offering.", "remediation": {}},
            status=status.HTTP_400_BAD_REQUEST)
    try:
        return CourseOffering.objects.get(pk=offering_id), None
    except (CourseOffering.DoesNotExist, ValueError, TypeError):
        return None, Response(
            {"code": "no_such_offering",
             "detail": "That course offering does not exist.", "remediation": {}},
            status=status.HTTP_404_NOT_FOUND)


class DesignCourseView(APIView):
    """I9 — propose a course structure. Returns a draft; never applies it."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        offering, error = _offering(request)
        if error:
            return error
        try:
            weeks = int(request.data.get("weeks", 6))
        except (TypeError, ValueError):
            return Response(
                {"code": "bad_weeks",
                 "detail": "'weeks' must be a whole number.",
                 "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            result = design.design_course(
                actor=request.user, course_offering=offering,
                brief=request.data.get("brief", ""),
                weeks=weeks,
                title=request.data.get("title", ""),
            )
        except (design.GenerationRefused, ops.AIRefused) as exc:
            return _generator_failure(exc)
        return Response({
            "draft": DraftSerializer(result.draft).data,
            "model_name": result.model_name,
            "provider": result.provider,
            "degraded": result.degraded,
            "estimated_cost_usd": str(result.cost),
        }, status=status.HTTP_201_CREATED)


class GenerateAssessmentView(APIView):
    """I10 — propose questions and a rubric, aligned to stated outcomes."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        offering, error = _offering(request)
        if error:
            return error
        outcomes = request.data.get("outcomes") or []
        if not isinstance(outcomes, list):
            return Response(
                {"code": "bad_outcomes",
                 "detail": "'outcomes' must be a list of strings.",
                 "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            count = int(request.data.get("count", 5))
        except (TypeError, ValueError):
            return Response(
                {"code": "bad_count",
                 "detail": "'count' must be a whole number.",
                 "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            result = design.generate_assessment(
                actor=request.user, course_offering=offering,
                outcomes=[o for o in outcomes if isinstance(o, str) and o.strip()],
                count=count,
                difficulty=request.data.get("difficulty", "intermediate"),
                bloom_levels=request.data.get("bloom_levels") or None,
                kinds=request.data.get("kinds") or None,
                # Target question bank: approve+publish materialises
                # draft questions into this category. Optional for
                # backward compatibility (status-only publish without).
                category_id=(request.data.get("category_id")
                             if request.data.get("category_id") is not None
                             else request.data.get("category")),
            )
        except (design.GenerationRefused, ops.AIRefused) as exc:
            return _generator_failure(exc)
        return Response({
            "draft": DraftSerializer(result.draft).data,
            "model_name": result.model_name,
            "provider": result.provider,
            "degraded": result.degraded,
            "estimated_cost_usd": str(result.cost),
        }, status=status.HTTP_201_CREATED)


class GenerateAnnouncementView(APIView):
    """Propose a course announcement. Returns a draft; never posts it.
    Publishing the approved draft materialises the Announcement."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        offering, error = _offering(request)
        if error:
            return error
        try:
            result = design.generate_announcement(
                actor=request.user, course_offering=offering,
                brief=request.data.get("brief", ""),
                title=request.data.get("title", ""),
            )
        except (design.GenerationRefused, ops.AIRefused) as exc:
            return _generator_failure(exc)
        return Response({
            "draft": DraftSerializer(result.draft).data,
            "model_name": result.model_name,
            "provider": result.provider,
            "degraded": result.degraded,
            "estimated_cost_usd": str(result.cost),
        }, status=status.HTTP_201_CREATED)


class ModelOptionsView(APIView):
    """
    I11 — which models may serve this feature, with a hint and a cost preview.

    Deliberately an **allowlist**: it returns the routed chain, so the selector
    cannot offer a model the engine would refuse. An instructor choosing a
    model and then getting a 409 at generate time would be worse than no
    selector at all.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        feature = request.query_params.get("feature") or ""
        if not feature:
            return Response(
                {"code": "no_feature",
                 "detail": "Name the feature you want a model for.",
                 "remediation": {}},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            tokens = int(request.query_params.get("tokens", 2000))
        except (TypeError, ValueError):
            tokens = 2000

        options = design.available_models(feature=feature, estimate_tokens=tokens)
        return Response({
            "feature": feature,
            "estimate_tokens": tokens,
            "options": ModelOptionSerializer([
                {
                    "id": o.pk,
                    "display_name": o.display_name,
                    "provider": o.provider,
                    "recommended": o.recommended,
                    "reason": o.reason,
                    "priority": o.priority,
                    "estimated_cost_usd": o.estimated_cost,
                } for o in options
            ], many=True).data,
        })


class ProviderHealthView(APIView):
    """
    Sprint 23 — live provider health + key-vault status for the ops dashboard.

    Permission-gated like the other operations views
    (``ai.audit.view`` or ``ai.providers.manage``): it exposes latency
    and error rates per provider, plus how many active keys each
    provider has.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _has(request.user, Permission.AI_AUDIT_VIEW,
                    Permission.AI_PROVIDERS_MANAGE):
            return Response(
                {"code": "not_permitted",
                 "detail": "AI provider health is an administrator view.",
                 "remediation": {"contact": "tenant administrator"}},
                status=status.HTTP_403_FORBIDDEN)

        from .keys_models import ProviderKey
        from .keys_service import health_snapshot

        snapshot = health_snapshot()
        key_counts = {
            row["provider"]: {
                "active": row["active"],
                "retired": row["retired"],
            }
            for row in ProviderKey.objects.values("provider").annotate(
                active=Count("id", filter=Q(status="active")),
                retired=Count("id", filter=Q(status="retired")),
            )
        }
        # A 429'd key sits out (priority 0) but stays status=active for the
        # audit trail — report it separately so the panel can say "this
        # provider is serving on fewer keys than it owns".
        for row in ProviderKey.objects.filter(
                status="active", priority=0).values("provider").annotate(
                sitting=Count("id")):
            entry = key_counts.setdefault(
                row["provider"], {"active": 0, "retired": 0})
            entry["sitting_out"] = row["sitting"]
        for entry in key_counts.values():
            entry.setdefault("sitting_out", 0)
        providers = sorted(set(snapshot) | set(key_counts))
        return Response({
            "window_hours": 24,
            "providers": [
                {
                    "provider": name,
                    **snapshot.get(name, {}),
                    "keys": key_counts.get(name, {"active": 0, "retired": 0}),
                }
                for name in providers
            ],
        })


class StudentVisibleContentView(APIView):
    """
    The only endpoint a student's browser ever uses for AI content.

    It reads through :func:`ai.drafts.student_visible`, which is the same
    function the tests pin — so "no AI content reaches a student without
    approval" is enforced by the read path, not by the UI hiding a tab.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        kind = request.query_params.get("kind") or ""
        offering = None
        offering_id = request.query_params.get("course_offering")
        if offering_id:
            from academic.models import CourseOffering

            offering = CourseOffering.objects.filter(pk=offering_id).first()

        visible = drafts.student_visible(kind, course_offering=offering)
        return Response({
            "items": [{
                "id": d.pk,
                "kind": d.kind,
                "title": d.title,
                "body": d.body,
                "model_name": d.model_name,
                "provider_name": d.provider_name,
                "is_ai_generated": d.is_ai_generated,
                "approved_by": (f"{d.approved_by.first_name} {d.approved_by.last_name}"
                                ).strip() if d.approved_by else "",
                "published_at": d.published_at,
            } for d in visible],
        })