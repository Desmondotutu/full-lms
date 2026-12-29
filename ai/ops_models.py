"""
Sprint 18 — AI operations: routing, budgets, incidents and human approval.

Four problems this module exists to solve, all of which are the *operational*
half of §3.8 (the governance half arrived in Sprint 12):

1. **Which model serves which feature.** :class:`AIFeatureRoute` is an ordered
   chain per feature. Priority is the number: a feature with three routes fails
   over 1 → 2 → 3 in that order. There is no implicit "the default model" —
   a feature with no route is refused, which is deliberate: a new AI feature
   must be pointed at a model by an administrator before it can spend money.

2. **How much it may spend.** :class:`AIBudget` is a ceiling on a scope
   (provider, tenant, course or user) for a month. Every route checks before it
   calls, so a breach *stops* spend rather than discovering it afterwards.
   :class:`AIBudgetAlert` records each threshold crossing once per period, so
   "warn me at 80%" cannot spam.

3. **What happened when a provider died.** :class:`AIIncident` is written by the
   failover engine for every attempt that failed, including the case where
   *every* provider failed — that one is the interesting one, because it is the
   difference between "slow" and "AI is unavailable for this institution".

4. **Nobody is served unapproved AI output.** :class:`AIContentDraft` is the
   spine. A draft is created, revised (each revision is a new row with a
   ``parent``), reviewed, and only then approved and published. Nothing reads a
   draft's body to a student until ``status == published``, and publishing is a
   separate call from approving — so a single actor cannot quietly do both.

The draft body is **always** AI-generated and stays labelled as such through
publication: ``is_ai_generated`` is set on create and never cleared. A
human-approved AI draft is still an AI draft.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


# ── Feature vocabulary ───────────────────────────────────────────────────────

# The features Sprint 18 routes. Kept as plain strings on the models (rather
# than choices) because a deployment legitimately adds features without a
# migration — but named here so the API can validate and document them.
AI_FEATURE_CHOICES = [
    ("tutor", "AI tutor — student Q&A grounded in course materials"),
    ("course_design", "AI design assistant — courses, modules, outcomes"),
    ("assessment_generation", "AI assessment generator — questions and rubrics"),
    ("grading_feedback", "AI-drafted feedback on a graded submission"),
    ("summarisation", "Summarisation of long material"),
    # Sprint 30 — aviation training features (Mapping doc rows #35–36).
    ("announcement_generation", "AI announcement generator — course announcements"),
    ("flight_briefing", "AI pre-flight briefing drafted from a pilot's training record"),
    ("flight_debrief", "AI post-flight debrief of one logged session"),
]


class AIFeatureRoute(models.Model):
    """
    One link in a feature's failover chain.

    ``priority`` starts at 1 and is unique per feature, so the chain is a total
    order — "try 1, then 2" must never depend on row creation order or on
    ``AIModel.Meta.ordering``, both of which can change under you.
    """

    feature = models.CharField(max_length=80)
    model = models.ForeignKey(
        "ai.AIModel", on_delete=models.CASCADE, related_name="feature_routes",
    )
    priority = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    #: When False the engine steps over this route without counting it as a
    #: provider failure — useful for draining a model that is degrading rather
    #: than down, and the difference between an incident and a non-event.
    skip_on_failure = models.BooleanField(default=False)

    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_feature_route"
        ordering = ["feature", "priority"]
        constraints = [
            models.UniqueConstraint(
                fields=["feature", "priority"], name="ai_route_feature_priority_uniq",
            ),
        ]
        indexes = [models.Index(fields=["feature", "is_active"])]

    def __str__(self) -> str:
        return f"{self.feature} #{self.priority} → {self.model.display_name}"


class AIBudget(models.Model):
    """
    A monthly spend ceiling on one scope.

    Scopes nest deliberately: a request is checked against the **most specific
    budgets that apply to it**, and it must pass all of them. A course budget
    does not release the institution budget; both are independent ceilings. The
    effective allowance for a request is the *first* one that would be breached,
    not a sum, because limits are limits.
    """

    SCOPE_CHOICES = [
        ("provider", "Provider — one model/provider"),
        ("institution", "Institution — the whole institution"),
        ("course", "Course offering"),
        ("user", "User"),
    ]

    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES)
    name = models.CharField(max_length=120)
    limit_usd = models.DecimalField(
        max_digits=12, decimal_places=6,
        validators=[MinValueValidator(Decimal("0.000001"))],
    )

    #: Fraction of ``limit_usd`` at which an alert is raised, 0 < threshold < 1.
    #: Spending continues; this is the "before overspend" signal.
    warning_threshold = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.80"),
    )
    #: When True, crossing ``limit_usd`` refuses the call instead of warning.
    hard_stop = models.BooleanField(default=True)

    model = models.ForeignKey(
        "ai.AIModel", on_delete=models.CASCADE, null=True, blank=True,
        related_name="budgets",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE, null=True, blank=True,
        related_name="ai_budgets",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
        related_name="ai_budgets",
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_budget"
        ordering = ["scope", "name"]
        indexes = [
            models.Index(fields=["scope", "is_active"]),
            models.Index(fields=["course_offering", "is_active"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.scope}) — ${self.limit_usd}/month"

    @property
    def month_start(self):
        """The period this budget is currently accruing in (UTC month)."""
        today = timezone.now().date()
        return today.replace(day=1)

    def applies_to(self, *, model=None, course_offering_id=None, user_id=None) -> bool:
        """Does this budget govern the described request?"""
        if not self.is_active:
            return False
        if self.scope == "provider":
            return bool(model) and self.model_id == getattr(model, "pk", None)
        if self.scope == "institution":
            return True
        if self.scope == "course":
            return bool(course_offering_id) and self.course_offering_id == course_offering_id
        if self.scope == "user":
            return bool(user_id) and self.user_id == user_id
        return False

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (Decimal("0") < self.warning_threshold <= Decimal("1")):
            raise ValidationError(
                {"warning_threshold": "Threshold must be greater than 0 and at most 1."}
            )
        # A budget that names nothing in its own scope silently governs
        # everything (tenant) or nothing (provider) — both are operator errors
        # that should never reach the database.
        if self.scope == "provider" and not self.model_id:
            raise ValidationError({"model": "A provider budget must name a model."})
        if self.scope == "course" and not self.course_offering_id:
            raise ValidationError(
                {"course_offering": "A course budget must name an offering."}
            )
        if self.scope == "user" and not self.user_id:
            raise ValidationError({"user": "A user budget must name a user."})


class AIBudgetAlert(models.Model):
    """
    One row per threshold crossing, per budget, per month.

    The dedupe key is ``(budget, period_start, level)``: a budget at 85% that
    stays at 95% all day alerts once, not once per request.
    """

    LEVEL_CHOICES = [
        ("warning", "Warning threshold crossed"),
        ("blocked", "Hard stop — spend refused"),
    ]

    budget = models.ForeignKey(
        AIBudget, on_delete=models.CASCADE, related_name="alerts",
    )
    period_start = models.DateField()
    level = models.CharField(max_length=20, choices=LEVEL_CHOICES)
    spend_usd = models.DecimalField(max_digits=12, decimal_places=6)
    limit_usd = models.DecimalField(max_digits=12, decimal_places=6)
    feature = models.CharField(max_length=80, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ai_budget_alerts",
    )
    message = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_budget_alert"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["budget", "period_start", "level"],
                name="ai_budget_alert_once_per_period",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.budget.name} {self.level} at ${self.spend_usd}"


class AIIncident(models.Model):
    """
    A provider attempt that failed. Written for *every* failed attempt, and —
    the row that matters — one with ``all_providers_down=True`` when the whole
    chain was exhausted and the request was refused.

    The attempted chain is stored so an operator can see the order that was
    tried without reconstructing it from invocation logs.
    """

    RESOLVED_BY_CHOICES = [
        ("failover", "Served by a lower-priority route"),
        ("degraded", "Refused — no provider available"),
        ("none", "Not resolved"),
    ]

    feature = models.CharField(max_length=80)
    provider = models.CharField(max_length=50, blank=True)
    model_id = models.CharField(max_length=100, blank=True)
    error = models.TextField(blank=True)
    latency_ms = models.PositiveIntegerField(default=0)

    attempted_chain = models.JSONField(default=list, blank=True)
    served_by = models.CharField(max_length=150, blank=True)
    resolved_by = models.CharField(
        max_length=20, choices=RESOLVED_BY_CHOICES, default="none",
    )
    all_providers_down = models.BooleanField(default=False)

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ai_incidents",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ai_incidents",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_incident"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["feature", "-created_at"]),
            models.Index(fields=["all_providers_down", "-created_at"]),
        ]

    def __str__(self) -> str:
        outcome = "degraded" if self.all_providers_down else f"→ {self.served_by}"
        return f"{self.feature}: {self.provider}/{self.model_id} failed ({outcome})"


# ── Human in the loop ────────────────────────────────────────────────────────

class AIContentDraft(models.Model):
    """
    An AI-produced piece of content on its way to a student, and the approval
    gate it has to pass.

    The lifecycle is a fixed set of transitions (:attr:`STATUS_ORDER`) and the
    engine is the only thing that may move ``status`` — no PATCH on a draft, the
    same rule Sprint 16 used for certificate stages, because a stage you can
    ``PATCH`` is a stage you can skip.

    Revising creates a **new row** with ``parent`` pointing at the previous
    version rather than mutating the old one, so version history is a real
    chain and a diff between any two versions is computable.

    ``is_ai_generated`` is set True on create and is never cleared. A draft that
    a human has edited is still AI-generated and still labelled, all the way
    through publication.
    """

    STATUS_ORDER = ["draft", "in_review", "approved", "published", "rejected"]

    KIND_CHOICES = [
        ("grading_feedback", "Feedback on a graded submission"),
        ("assessment", "Questions, assignment or rubric"),
        ("course_design", "Course structure, modules or outcomes"),
        ("tutor_summary", "Summary of a tutor conversation"),
        ("outcome", "Programme or course learning outcome"),
        # Sprint 30 — aviation documents grounded in the flight training
        # record. Per-pilot: the ``target`` JSON names the pilot, so the
        # read path can keep one pilot's documents out of another's list.
        ("flight_briefing", "AI pre-flight briefing for a pilot"),
        ("flight_debrief", "AI post-flight debrief of one logged session"),
        # Sprint 32 — AI regulatory compliance check (roadmap row #37),
        # grounded in the Sprint 8 regulatory engine. Per-pilot like the
        # flight documents; the ``target`` JSON also names the authority.
        ("compliance_check", "AI regulatory compliance check for a pilot"),
        # C11 completion: AI-drafted course announcement; publishing
        # materialises an academic.Announcement (see ai.materialise).
        ("announcement", "Course announcement"),
    ]

    kind = models.CharField(max_length=40, choices=KIND_CHOICES)
    feature = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=20, default="draft")

    title = models.CharField(max_length=200, blank=True)
    body = models.JSONField(default=dict)

    #: What the approved content will be written onto, e.g.
    #: ``{"target": "assessment", "id": 42}``. Publication is deliberately
    #: dumb: it records that this draft was published *to* something, and the
    #: feature module decides what that means. The governance layer must not
    #: grow opinions about assessments.
    target = models.JSONField(default=dict, blank=True)

    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE, null=True, blank=True,
        related_name="ai_drafts",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ai_drafts",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ai_approved_drafts",
    )
    published_at = models.DateTimeField(null=True, blank=True)

    #: Which model produced it, for the label shown to students.
    model_name = models.CharField(max_length=150, blank=True)
    provider_name = models.CharField(max_length=50, blank=True)
    is_ai_generated = models.BooleanField(default=True)

    version = models.PositiveIntegerField(default=1)
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="revisions",
    )
    latest = models.BooleanField(
        default=True,
        help_text="False on superseded versions; only the latest is actionable.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_content_draft"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["kind", "status"]),
            models.Index(fields=["course_offering", "status"]),
            models.Index(fields=["latest", "kind"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} v{self.version} ({self.status})"

    def save(self, *args, **kwargs):
        # The label is not negotiable. Editing the body must not be able to
        # launder AI output into something that reads as human-written.
        self.is_ai_generated = True
        super().save(*args, **kwargs)

    @property
    def is_latest(self) -> bool:
        return bool(self.latest and self.status not in ("rejected",))

    def visible_to_student(self) -> bool:
        """
        The single rule that keeps AC3 honest.

        Only a published draft is visible, only its latest version is, and a
        rejected draft never is. Everything that renders to a student goes
        through this — there is no second path.
        """
        return self.status == "published" and self.latest and self.is_ai_generated


class AIDraftEvent(models.Model):
    """
    One row per lifecycle transition, **including refused ones**.

    "Reviewer pressed approve on a superseded version" and "reviewer pressed
    approve on a published draft" are facts an auditor wants; if a refusal
    raises before its transaction commits, the refusal row goes with it.
    """

    ACTION_CHOICES = [
        ("created", "Draft created"),
        ("revised", "Revised"),
        ("submitted", "Submitted for review"),
        ("approved", "Approved"),
        ("published", "Published"),
        ("rejected", "Rejected"),
        ("refused", "Refused"),
    ]

    draft = models.ForeignKey(
        AIContentDraft, on_delete=models.CASCADE, related_name="events",
    )
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ai_draft_events",
    )
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, blank=True)
    code = models.CharField(max_length=50, blank=True)
    detail = models.CharField(max_length=255, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_draft_event"
        ordering = ["created_at", "pk"]

    def __str__(self) -> str:
        return f"{self.draft_id}: {self.action} → {self.to_status or '—'}"


# ── AI tutor (task 4) ────────────────────────────────────────────────────────

class TutorConversation(models.Model):
    """
    One student's thread with the tutor, inside one course offering.

    Conversation is the unit of **instructor visibility**: an instructor sees
    whole threads, not stray answers, because "what did this student ask and
    what did we tell them" is the question that matters, and it is also the
    question that only a thread can answer.
    """

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tutor_conversations",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="tutor_conversations",
    )
    #: C12: the placeable AI Conversation content item this thread belongs
    #: to. Null for the standalone tutor page. SET_NULL so removing the
    #: item keeps the thread readable in instructor review.
    content_item = models.ForeignKey(
        "academic.ContentItem", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="ai_conversations",
    )
    title = models.CharField(max_length=200, blank=True)
    is_closed = models.BooleanField(default=False)
    #: Set when the instructor has read the thread. Visibility without
    #: acknowledgement is surveillance; the flag makes "she never looked" a
    #: fact the platform can show rather than a guess.
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="tutor_threads_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_tutor_conversation"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.student_id} × {self.course_offering_id}"


class TutorMessage(models.Model):
    """
    One turn. Refusals are messages too.

    A question the tutor declined to answer is stored as a ``blocked`` message
    with its ``guardrail`` reason. That is the single most useful thing for an
    instructor to see — it is how a cohort-wide pattern ("everybody is asking
    the tutor to write their essay") becomes visible before term-end.
    """

    ROLE_CHOICES = [
        ("student", "Student"),
        ("assistant", "Tutor"),
    ]

    conversation = models.ForeignKey(
        TutorConversation, on_delete=models.CASCADE, related_name="messages",
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    body = models.TextField(blank=True)

    #: [{"content_item": 12, "title": "Lecture 3 — recursion"}]
    citations = models.JSONField(default=list, blank=True)
    was_redacted = models.BooleanField(default=False)
    redactions = models.JSONField(default=dict, blank=True)

    blocked = models.BooleanField(default=False)
    guardrail = models.CharField(max_length=50, blank=True)

    model_name = models.CharField(max_length=150, blank=True)
    provider_name = models.CharField(max_length=50, blank=True)
    degraded = models.BooleanField(default=False)
    cost = models.DecimalField(max_digits=10, decimal_places=6, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_tutor_message"
        ordering = ["created_at", "pk"]

    def __str__(self) -> str:
        return f"{self.role}: {self.body[:40]}"