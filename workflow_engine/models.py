"""
Workflow engine (T-WF-01..07).

Implements the missing ``WorkflowTemplate`` / ``WorkflowVersion`` /
``WorkflowRule`` models from the task design (scope §4.1–4.2).

Design rules enforced here (from the D3 ruling, 13 Nov 2026):

* Templates are **versioned**. Editing a template creates a new version; it
  never silently mutates the version live rules instantiated from.
* A template lists its trigger events, conditions and actions.
* A custom template may trigger **existing** workflow events only — it may
  NOT define new events in v1. ``KNOWN_EVENTS`` is the closed vocabulary; a
  ``clean()`` guard rejects unknown trigger events.
* Authoring is role-gated at the view layer (Admin / HoT / QM only), not
  here in the model.
* Every template/version/rule mutation is written to the core audit log by
  the service/view layer (audit writer never throws).
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

# ---------------------------------------------------------------------------
# Closed vocabulary of existing workflow events (scope §4.1/§4.2).
# A custom template may only reference these; defining a new event is not
# permitted in v1 (D3 ruling).
# ---------------------------------------------------------------------------
KNOWN_EVENTS = {
    # Core domain events (scope §4.1)
    "certificate.issued",
    "stock.below_reorder",
    "session.completed",
    "ncr.raised",
    # Monday-absorbed automations (scope §4.2)
    "licence.expiry_30d",
    "licence.expiry_15d",
    "licence.expiry_60d",
    "licence.expired",
    "dispatch.lock_on_expired_licence",
    "sim.high_priority_alert",
    "sim.aog_alert",
    "evaluation.link_auto_send",
    "grading.pass_fail_gate",
    "qms.nonconformance_auto_capa",
    "procurement.escalation_over_500",
    "booking.auto_actions",  # Flow B AUT-01..11 aggregate trigger bucket
}

# Labels for the admin / authoring UI.
EVENT_LABELS = {
    "certificate.issued": "Certificate issued",
    "stock.below_reorder": "Stock below reorder level",
    "session.completed": "Training session completed",
    "ncr.raised": "Non-conformance report raised",
    "licence.expiry_60d": "Licence expiry alert (60 days)",
    "licence.expiry_30d": "Licence expiry alert (30 days)",
    "licence.expiry_15d": "Licence expiry alert (15 days)",
    "licence.expired": "Licence expired",
    "dispatch.lock_on_expired_licence": "Dispatch lock on expired licence",
    "sim.high_priority_alert": "High-priority SIM alert",
    "sim.aog_alert": "AOG alert",
    "evaluation.link_auto_send": "Auto-send evaluation link",
    "grading.pass_fail_gate": "Pass/fail grading gate",
    "qms.nonconformance_auto_capa": "NCR → CAPA auto-creation",
    "procurement.escalation_over_500": "Procurement escalation > $500",
    "booking.auto_actions": "Booking auto-actions (Flow B)",
}


class WorkflowTemplate(models.Model):
    """A reusable workflow template.

    One template carries a name, an author, an optional department scope for
    reuse, and a line of immutable versions (see ``WorkflowVersion``). The
    *current* version is the one new rules should be instantiated from.
    """

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    # Reuse across departments: when set, the template is explicitly shared.
    # Empty means institution-wide (reusable across all departments).
    department = models.CharField(max_length=120, blank=True)

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="workflow_templates_authored",
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Workflow template"

    def __str__(self):
        return self.name

    @property
    def current_version(self):
        return self.versions.filter(is_current=True).order_by("-version_number").first()

    def clean(self):
        # Templates are always reusable; nothing to reject here yet.
        return super().clean()


class WorkflowVersion(models.Model):
    """One immutable revision of a template.

    The definition is stored as JSON: ``{"events": [...], "conditions": [...],
    "actions": [...]}``. Versions are never edited in place — creating a new
    version is the only mutation path (the view layer handles that).
    """

    template = models.ForeignKey(
        WorkflowTemplate,
        on_delete=models.CASCADE,
        related_name="versions",
    )
    version_number = models.PositiveIntegerField(default=1)
    definition = models.JSONField(default=dict)
    is_current = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="workflow_versions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["template", "-version_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["template", "version_number"],
                name="uniq_template_version",
            ),
            models.UniqueConstraint(
                fields=["template"],
                condition=models.Q(is_current=True),
                name="uniq_template_current_version",
            ),
        ]
        verbose_name = "Workflow version"

    def __str__(self):
        return f"{self.template.name} v{self.version_number}"

    def clean(self):
        definition = self.definition or {}
        events = definition.get("events") or []

        # Check D3 setting: allow custom events?
        try:
            from core_platform.models import get_setting

            custom_events_allowed = get_setting("workflow_custom_events_allowed", {}).get(
                "allowed", False
            )
        except Exception:
            custom_events_allowed = False

        for ev in events:
            if ev not in KNOWN_EVENTS and not custom_events_allowed:
                raise ValidationError(
                    {
                        "definition": (
                            f"Unknown workflow event '{ev}'. In v1 a custom "
                            "template may only trigger existing events "
                            f"(known: {', '.join(sorted(KNOWN_EVENTS))})."
                        )
                    }
                )
        return super().clean()


class WorkflowRule(models.Model):
    """A live rule — a template instantiated for a concrete context.

    ``context_kind`` / ``context_id`` point at the entity the rule applies to
    (e.g. a course offering, a department, a certificate type). Rules are
    what the rule engine evaluates (T-WF-02).
    """

    name = models.CharField(max_length=255)
    version = models.ForeignKey(
        WorkflowVersion,
        on_delete=models.CASCADE,
        related_name="rules",
    )
    context_kind = models.CharField(max_length=60, blank=True)
    context_id = models.PositiveBigIntegerField(null=True, blank=True)

    # Runtime-overridable condition/action payload (optional; falls back to
    # the version's definition when empty).
    overrides = models.JSONField(default=dict, blank=True)

    enabled = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="workflow_rules_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Workflow rule"

    def __str__(self):
        return self.name

    @property
    def definition(self):
        """Effective definition: version definition + rule overrides."""
        base = dict(self.version.definition or {})
        base.update(self.overrides or {})
        return base


class WorkflowRuleExecution(models.Model):
    """Append-only record of a rule firing against an event.

    Idempotency key: ``(rule, event_id)`` — a rule fires at most once per
    event. Rows are never edited or deleted (audit trail, WORM).
    """

    STATUS_CHOICES = [
        ("fired", "Fired"),
        ("conditions_failed", "Conditions failed"),
        ("not_matching", "Event did not match"),
    ]

    rule = models.ForeignKey(
        WorkflowRule,
        on_delete=models.CASCADE,
        related_name="executions",
    )
    event_id = models.CharField(max_length=64)
    event_key = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=40, choices=STATUS_CHOICES)
    result = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "event_id"],
                name="uniq_rule_event",
            ),
        ]
        verbose_name = "Workflow rule execution"

    def __str__(self):
        return f"{self.rule} — {self.event_key} ({self.status})"

    def save(self, *args, **kwargs):
        # Append-only: refuse in-place edits/deletes at the model level.
        if self.pk and WorkflowRuleExecution.objects.filter(pk=self.pk).exists():
            from django.core.exceptions import ValidationError

            raise ValidationError("WorkflowRuleExecution rows are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError("WorkflowRuleExecution rows cannot be deleted.")
