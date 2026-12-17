"""
AI governance models — data-handling policy and the immutable invocation log.

Phase 2 Sprint 12 (§3.8 hardening, A16 auditability). Imported at the bottom
of `ai/models.py` so Django discovers both models from one app.
"""

from __future__ import annotations

import hashlib
import json

from django.core.exceptions import ValidationError
from django.db import models


class AIDataPolicy(models.Model):
    """
    Per-tenant data-handling policy for AI inference (Sprint 12 §3.8).

    Four dials, all enforced in `ai.hardening.prepare_call` **before** a
    request is built:

    - ``allowed_regions`` — where inference may happen. An unknown region
      is refused rather than assumed safe.
    - ``self_hosted_only`` — only providers that run inside the operator's
      own network (Ollama / vLLM / LM Studio) may be called.
    - ``redact_pii`` — scrub e-mails, phone numbers, IBANs, card numbers,
      national-id-like numbers, passport references and IPs from prompts.
    - ``zero_retention`` — send ``store=false`` and keep nothing but
      hashes on our side.

    One policy per institution, or one tenant-wide policy (no institution),
    so a multi-school operator can hold a stricter rule for one school.
    """

    REGION_CHOICES = [
        ("local", "Self-hosted (inside this network)"),
        ("eu", "European Union"),
        ("uk", "United Kingdom"),
        ("us", "United States"),
        ("apac", "Asia-Pacific"),
    ]

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_data_policies",
        help_text="Leave empty for the tenant-wide policy.",
    )
    allowed_regions = models.JSONField(
        default=list,
        blank=True,
        help_text="Regions inference may happen in. Empty = local only.",
    )
    self_hosted_only = models.BooleanField(
        default=False,
        help_text="Refuse every hosted provider; only self-hosted inference.",
    )
    redact_pii = models.BooleanField(default=True)
    zero_retention = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_data_policies_updated",
    )

    class Meta:
        db_table = "ai_data_policy"
        verbose_name_plural = "AI data policies"
        constraints = [
            models.UniqueConstraint(
                fields=["institution"],
                name="uniq_ai_data_policy_per_institution",
                condition=models.Q(institution__isnull=True),
            ),
        ]
        ordering = ["institution"]

    def __str__(self):
        scope = self.institution.name if self.institution_id else "tenant-wide"
        regions = ",".join(self.regions) or "none"
        suffix = " · self-hosted only" if self.self_hosted_only else ""
        return f"AI policy ({scope}): regions={regions}{suffix}"

    @property
    def regions(self) -> list:
        """Only the region codes the platform actually knows about."""
        known = dict(self.REGION_CHOICES)
        return [r for r in (self.allowed_regions or []) if r in known]

    def as_hardening_policy(self):
        """The pure-Python policy object `ai.hardening` understands."""
        from .hardening import DataPolicy

        return DataPolicy(
            allowed_regions=tuple(self.regions) or ("local",),
            self_hosted_only=self.self_hosted_only,
            redact_pii=self.redact_pii,
            zero_retention=self.zero_retention,
        )

    @classmethod
    def resolve(cls, institution=None) -> AIDataPolicy | None:
        """Institution policy first, then the tenant-wide fallback."""
        policy = None
        if institution is not None and getattr(institution, "pk", None):
            policy = cls.objects.filter(institution=institution).first()
        if policy is None:
            policy = cls.objects.filter(institution__isnull=True).first()
        return policy


class AIInvocationLog(models.Model):
    """
    Append-only, hash-chained record of every AI call (Sprint 12 §3.8, A16).

    One row per attempt — success, failure or policy refusal. The row holds
    **who** called, **what** feature, **which** provider/model and region,
    **when**, the hashes of the prompt and output, what PII was redacted,
    and whether zero retention was on. It never holds the prompt or the
    response text: that is the point of zero-retention mode.

    Tamper evidence: ``entry_hash`` is the SHA-256 of this row's payload
    chained onto the previous row's hash, so editing or deleting a row
    breaks every hash after it — which `ai.audit.verify_chain()` reports.
    ``save()`` refuses updates and ``delete()`` refuses outright, so the
    ORM cannot quietly rewrite history either.
    """

    STATUS_CHOICES = [
        ("completed", "Completed"),
        ("failed", "Failed"),
        ("refused", "Refused — policy"),
    ]

    actor = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_invocations",
    )
    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_invocations",
    )
    feature = models.CharField(
        max_length=80,
        blank=True,
        help_text="Capability or endpoint that made the call.",
    )
    provider = models.CharField(max_length=50)
    model = models.CharField(max_length=100)
    region = models.CharField(max_length=20, default="local")
    self_hosted = models.BooleanField(default=False)
    zero_retention = models.BooleanField(default=True)

    prompt_hash = models.CharField(max_length=64)
    input_hash = models.CharField(max_length=64, blank=True)
    output_hash = models.CharField(max_length=64, blank=True)
    redactions = models.JSONField(
        default=dict,
        blank=True,
        help_text="Counts per PII label; no values are stored.",
    )

    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(
        max_digits=10,
        decimal_places=6,
        default=0,
        help_text="USD. Always 0 for self-hosted inference.",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="completed",
    )
    provider_request_id = models.CharField(max_length=100, blank=True)
    error = models.TextField(blank=True)

    previous_hash = models.CharField(max_length=64, blank=True)
    entry_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_invocation_log"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["created_at"], name="ai_inv_created_idx"),
            models.Index(fields=["provider", "model"], name="ai_inv_model_idx"),
            models.Index(fields=["actor"], name="ai_inv_actor_idx"),
            models.Index(fields=["feature"], name="ai_inv_feature_idx"),
        ]

    def __str__(self):
        return (
            f"{self.created_at:%Y-%m-%d %H:%M} {self.feature or 'ai'} "
            f"{self.provider}/{self.model} ({self.status})"
        )

    # ── Hash chain ────────────────────────────────────────────────────

    def compute_hash(self) -> str:
        """SHA-256 over this row's payload plus the previous row's hash."""
        payload = json.dumps(
            {
                "actor_id": self.actor_id,
                "feature": self.feature,
                "provider": self.provider,
                "model": self.model,
                "region": self.region,
                "self_hosted": self.self_hosted,
                "zero_retention": self.zero_retention,
                "prompt_hash": self.prompt_hash,
                "input_hash": self.input_hash,
                "output_hash": self.output_hash,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "status": self.status,
                "previous_hash": self.previous_hash,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            raise ValidationError(
                "AI invocation log rows are append-only; write a new row "
                "instead of editing history."
            )
        if not self.entry_hash:
            last = AIInvocationLog.objects.order_by("-id").first()
            self.previous_hash = last.entry_hash if last else ""
            self.entry_hash = self.compute_hash()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            "AI invocation log rows cannot be deleted; they are the "
            "immutable record an auditor reads."
        )
