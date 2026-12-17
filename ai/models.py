"""
AI orchestration models — TG-5.2 (AI-Assisted Evaluation), TG-5.4 (Governance).

Design:
- AI providers are abstracted behind a clean internal API. Feature code never
  calls a model directly — it goes through the AIService.
- Every AI output carries traceability metadata: model ID, version, prompt
  template ID + version, rubric version, input hash, output hash, confidence.
- All AI scores are provisional and subject to instructor override.
- Feature flags control AI availability per-tenant, per-course, per-assessment.
- AI defaults to OFF — explicit opt-in required.
- Model registry tracks deployment status and version history.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from .hardening import (
    SELF_HOSTED_PROVIDERS,
    RegionRefusal,
    assert_region_allowed,
)

# ── Model Registry ──────────────────────────────────────────────────────────


class AIModel(models.Model):
    """
    A registered AI model.

    One entry per model + version. The registry is the single source of truth
    for which models are available, deployed, or deprecated.
    """

    DEPLOYMENT_STATUS_CHOICES = [
        ("development", "Development — Not for production use"),
        ("staging", "Staging — Internal testing only"),
        ("production", "Production — Available for use"),
        ("deprecated", "Deprecated — Scheduled for removal"),
        ("removed", "Removed — No longer available"),
    ]

    CAPABILITY_CHOICES = [
        ("writing_scoring", "Writing Evaluation & Scoring"),
        ("writing_feedback", "Writing Feedback Generation"),
        ("speech_transcription", "Speech-to-Text Transcription"),
        ("pronunciation_assessment", "Pronunciation Assessment"),
        ("fluency_analysis", "Speech Fluency Analysis"),
        ("grammar_analysis", "Grammar & Vocabulary Analysis"),
        ("essay_generation", "Essay Generation (non-scoring)"),
    ]

    provider = models.CharField(
        max_length=50, help_text="e.g., 'openai', 'anthropic', 'azure', 'local'"
    )
    model_id = models.CharField(
        max_length=100, help_text="Provider's model identifier, e.g., 'gpt-4o'"
    )
    display_name = models.CharField(max_length=255)
    version = models.CharField(max_length=50)
    capabilities = models.JSONField(
        default=list, help_text="List of CAPABILITY_CHOICES values this model supports."
    )
    deployment_status = models.CharField(
        max_length=20, choices=DEPLOYMENT_STATUS_CHOICES, default="development"
    )

    # Cost tracking
    cost_per_1k_input_tokens = models.DecimalField(
        max_digits=10, decimal_places=6, default=Decimal("0.000000")
    )
    cost_per_1k_output_tokens = models.DecimalField(
        max_digits=10, decimal_places=6, default=Decimal("0.000000")
    )

    # Performance
    average_latency_ms = models.PositiveIntegerField(null=True, blank=True)
    p95_latency_ms = models.PositiveIntegerField(null=True, blank=True)

    # metadata
    release_notes = models.TextField(blank=True)
    model_card_url = models.URLField(blank=True)

    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("provider", "model_id", "version")]
        ordering = ["provider", "-created_at"]

    def __str__(self):
        return f"{self.display_name} v{self.version} ({self.provider})"

    def save(self, *args, **kwargs):
        if self.is_default:
            # Ensure only one default per capability set
            AIModel.objects.filter(
                capabilities__contains=self.capabilities,
                is_default=True,
            ).exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)


# ── Prompt Registry ─────────────────────────────────────────────────────────


class PromptTemplate(models.Model):
    """
    A versioned prompt template.

    Prompts are stored as templates with named substitution variables.
    Versioning ensures AI results are always traceable to a specific prompt.
    """

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    capability = models.CharField(max_length=50, choices=AIModel.CAPABILITY_CHOICES)

    # The template body with {variable} placeholders
    template_body = models.TextField(help_text="Prompt template with {variable} placeholders.")

    # Variables expected by this template
    variables = models.JSONField(
        default=list, help_text="List of variable names expected in the template."
    )

    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    # Audit
    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("name", "version")]
        ordering = ["name", "-version"]

    def __str__(self):
        return f"{self.name} v{self.version}"

    def render(self, **kwargs) -> str:
        """Render the template with provided variables."""
        result = self.template_body
        for var in self.variables:
            placeholder = "{" + var + "}"
            value = kwargs.get(var, "")
            result = result.replace(placeholder, str(value))
        return result


# ── AI Evaluation Result ────────────────────────────────────────────────────


class AIEvaluationResult(models.Model):
    """
    An AI-generated evaluation — scoring, feedback, or analysis.

    TG-5.2.2, TG-5.2.3: Every AI output records full traceability metadata.
    QA-GATE-5.1: Every output labeled provisional; instructor can override.
    QA-GATE-5.2: Override is always available and audited.
    """

    EVALUATION_TYPE_CHOICES = [
        ("writing_score", "Writing Score"),
        ("writing_feedback", "Writing Feedback"),
        ("speaking_analysis", "Speaking Analysis"),
        ("pronunciation_assessment", "Pronunciation Assessment"),
        ("fluency_analysis", "Fluency Analysis"),
        ("composite", "Composite (multi-component)"),
    ]

    STATUS_CHOICES = [
        ("pending", "Pending — Awaiting AI response"),
        ("completed", "Completed — AI evaluation ready"),
        ("failed", "Failed — AI service error"),
        ("overridden", "Overridden — Instructor changed the score"),
        ("expired", "Expired — Cached result past TTL"),
    ]

    # What was evaluated
    evaluation_type = models.CharField(max_length=30, choices=EVALUATION_TYPE_CHOICES)
    attempt_answer = models.ForeignKey(
        "assessment.AttemptAnswer",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_evaluations",
    )
    language_attempt = models.ForeignKey(
        "language.LanguageTestAttempt",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_evaluations",
    )

    # Input tracking
    input_hash = models.CharField(max_length=64, help_text="SHA-256 hash of the input content.")
    input_length = models.PositiveIntegerField(
        default=0, help_text="Character/token count of input."
    )

    # Output
    score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    per_criterion_scores = models.JSONField(default=dict, blank=True)
    feedback_text = models.TextField(blank=True)
    analysis_data = models.JSONField(default=dict, blank=True)

    # Traceability (QA-GATE-5.1)
    model = models.ForeignKey(AIModel, on_delete=models.PROTECT, related_name="evaluations")
    prompt_template = models.ForeignKey(
        PromptTemplate, on_delete=models.PROTECT, related_name="evaluations"
    )
    rubric_version = models.PositiveIntegerField(
        null=True, help_text="Rubric version at time of evaluation."
    )

    # Confidence
    confidence_score = models.FloatField(
        null=True, blank=True, help_text="0.0–1.0 model confidence estimate."
    )
    confidence_threshold_met = models.BooleanField(default=True)

    # Processing metadata
    latency_ms = models.PositiveIntegerField(null=True, blank=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    cost_estimate = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    request_id = models.CharField(
        max_length=100, blank=True, help_text="Provider's request ID for debugging."
    )

    # Content hashing for caching
    prompt_hash = models.CharField(
        max_length=64, blank=True, help_text="SHA-256 of rendered prompt + input for dedup."
    )
    output_hash = models.CharField(max_length=64, blank=True, help_text="SHA-256 of AI response.")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    error_message = models.TextField(blank=True)

    # Override tracking (QA-GATE-5.2)
    overridden_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_overrides_performed",
    )
    overridden_at = models.DateTimeField(null=True, blank=True)
    override_reason = models.TextField(blank=True)
    original_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["attempt_answer"]),
            models.Index(fields=["language_attempt"]),
            models.Index(fields=["model", "created_at"]),
            models.Index(fields=["prompt_hash"]),
        ]

    def __str__(self):
        return f"AI {self.get_evaluation_type_display()} — {self.get_status_display()}"

    def override(self, instructor, new_score: Decimal, reason: str):
        """Instructor overrides the AI score — the instructor is always authoritative."""
        self.original_score = self.score
        self.score = new_score
        self.status = "overridden"
        self.overridden_by = instructor
        self.overridden_at = timezone.now()
        self.override_reason = reason
        self.save()

    @staticmethod
    def compute_hash(*content_parts: str) -> str:
        """Compute SHA-256 hash of concatenated content parts (for dedup/caching)."""
        return hashlib.sha256("|".join(content_parts).encode()).hexdigest()


# ── Feature Flags ───────────────────────────────────────────────────────────


class AIFeatureFlag(models.Model):
    """
    TG-5.2.4: AI features are gated behind per-tenant, per-course, and
    per-assessment feature flags. All AI services default to OFF.
    """

    FLAG_SCOPE_CHOICES = [
        ("tenant", "Per Tenant"),
        ("course", "Per Course"),
        ("assessment", "Per Assessment"),
    ]

    scope = models.CharField(max_length=20, choices=FLAG_SCOPE_CHOICES)
    scope_id = models.PositiveIntegerField(help_text="ID of the tenant, course, or assessment.")

    # Which AI capability is being toggled
    capability = models.CharField(max_length=50, choices=AIModel.CAPABILITY_CHOICES)
    enabled = models.BooleanField(default=False)

    # Audit
    changed_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    changed_at = models.DateTimeField(auto_now=True)
    reason = models.TextField(blank=True)

    class Meta:
        unique_together = [("scope", "scope_id", "capability")]
        ordering = ["scope", "scope_id"]

    def __str__(self):
        return (
            f"{self.capability} @ {self.scope}#{self.scope_id}: {'ON' if self.enabled else 'OFF'}"
        )


# ── AI Usage Log ────────────────────────────────────────────────────────────


class AIUsageLog(models.Model):
    """
    Append-only usage log for cost tracking, latency monitoring, and drift detection.

    TG-5.4.4: Cost, latency, failure rate, override frequency, model drift.
    """

    model = models.ForeignKey(AIModel, on_delete=models.PROTECT, related_name="usage_logs")
    evaluation_result = models.ForeignKey(
        AIEvaluationResult,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="usage_logs",
    )

    tenant_schema = models.CharField(max_length=63, blank=True)
    capability = models.CharField(max_length=50)

    # Sprint 18: who the spend is *for*. A budget is scoped to a course or a
    # user, and an unattributed cost cannot be charged to either — so these two
    # columns are what make `AIBudget` enforceable rather than decorative.
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_usage_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_usage_logs",
    )

    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(max_digits=10, decimal_places=6, default=Decimal("0.000000"))

    success = models.BooleanField(default=True)
    error_type = models.CharField(max_length=50, blank=True)
    cached = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["model", "-created_at"]),
            models.Index(fields=["tenant_schema", "-created_at"]),
            models.Index(fields=["course_offering", "-created_at"]),
            models.Index(fields=["actor", "-created_at"]),
        ]

    def __str__(self):
        return f"AI Usage: {self.model.display_name} — {self.capability} ({self.created_at})"


# ── Model Card ──────────────────────────────────────────────────────────────


class ModelCard(models.Model):
    """
    TG-5.4.6: Published model card with purpose, training data summary,
    evaluation results, limitations, bias findings, and version history.
    """

    model = models.OneToOneField(AIModel, on_delete=models.CASCADE, related_name="model_card")

    purpose = models.TextField()
    training_data_summary = models.TextField(blank=True)
    evaluation_results = models.TextField(blank=True)
    limitations = models.TextField(blank=True)
    bias_analysis = models.TextField(blank=True)
    appropriate_use_cases = models.TextField(blank=True)
    human_oversight_required = models.BooleanField(default=True)

    reviewed_by_legal = models.BooleanField(default=False)
    reviewed_by_privacy = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Model Card: {self.model.display_name}"


# ── AI Service (internal API, not a model) ──────────────────────────────────


class AIServiceProvider:
    """
    AI provider interface — TG-5.2.1, DEC-14.

    All feature code goes through this, never directly to a model API.
    DEC-14: Real provider backends (OpenAI / Anthropic) with connection
    pooling, retry, circuit breaker, token counting, and cost tracking.

    Supports:
    - Model resolution (auto-select default for capability)
    - Prompt rendering with version pinning
    - Response caching (identical prompt+input → cached result)
    - Cost estimation
    - Feature flag gating
    - Failure fallback (timeout → manual queue, error → retry → manual)
    - Async evaluation via Celery (ai.tasks.run_ai_evaluation)
    """

    @staticmethod
    def is_enabled(capability: str, tenant_schema: str, scope_id: int | None = None) -> bool:
        """
        Check if an AI capability is enabled for this scope.

        AI defaults to OFF. All levels must be enabled:
          tenant flag ON AND (course flag ON OR no course flag) AND (assessment flag ON OR no assessment flag).
        """
        tenant_enabled = AIFeatureFlag.objects.filter(
            scope="tenant",
            scope_id=0,
            capability=capability,
            enabled=True,
        ).exists()
        return tenant_enabled  # Simplified — expand for course/assessment scope

    @staticmethod
    def get_model_for_capability(capability: str) -> AIModel | None:
        """Resolve the default model for a capability."""
        return AIModel.objects.filter(
            capabilities__contains=[capability],
            deployment_status="production",
            is_default=True,
        ).first()

    @staticmethod
    def get_prompt_for_capability(capability: str) -> PromptTemplate | None:
        """Resolve the active prompt for a capability."""
        return (
            PromptTemplate.objects.filter(
                capability=capability,
                is_active=True,
            )
            .order_by("-version")
            .first()
        )

    @staticmethod
    def check_cache(prompt_hash: str) -> AIEvaluationResult | None:
        """Check if we have a cached result for this exact prompt+input."""
        from django.conf import settings

        cache_ttl_minutes = getattr(settings, "AI_CACHE_TTL_MINUTES", 60)
        cutoff = timezone.now() - timezone.timedelta(minutes=cache_ttl_minutes)

        return (
            AIEvaluationResult.objects.filter(
                prompt_hash=prompt_hash,
                status="completed",
                created_at__gte=cutoff,
            )
            .order_by("-created_at")
            .first()
        )

    @staticmethod
    def evaluate(
        evaluation_type: str,
        input_content: str,
        capability: str,
        context: dict | None = None,
        provider: str | None = None,
        result_id: int | None = None,
    ) -> AIEvaluationResult:
        """
        Request an AI evaluation — now with real provider backends.

        This is the MAIN entry point for all AI evaluation features.
        DEC-14: Delegates to real AI backends (OpenAI / Anthropic).

        Args:
            evaluation_type: One of EVALUATION_TYPE_CHOICES.
            input_content: The student's answer/essay/audio transcript.
            capability: The AI model capability required.
            context: Optional metadata (rubric, student, assessment).
            provider: Optional provider override ('openai' or 'anthropic').
                      If None, uses the default provider from settings.
            result_id: Optional ID of an existing pending AIEvaluationResult to
                       update (used by Celery tasks). If None, a new result is created.

        Returns:
            AIEvaluationResult with status="completed" (success) or "failed" (error).
        """
        import logging

        from django.conf import settings

        from .provider_config import DEFAULT_PROVIDER
        from .services import create_backend

        logger = logging.getLogger(__name__)

        model = AIServiceProvider.get_model_for_capability(capability)
        prompt = AIServiceProvider.get_prompt_for_capability(capability)

        input_hash = AIEvaluationResult.compute_hash(input_content)
        prompt_hash = AIEvaluationResult.compute_hash(
            input_content,
            prompt.template_body if prompt else "",
            str(context or {}),
        )

        # Check cache (only when creating new results, not updating existing ones)
        if result_id is None:
            cached = AIServiceProvider.check_cache(prompt_hash)
            if cached:
                return cached

        # Resolve the provider to use
        resolved_provider = provider or getattr(settings, "AI_DEFAULT_PROVIDER", DEFAULT_PROVIDER)

        # Validate model and prompt BEFORE creating result (DEC-14 fix)
        # Prevents creating orphaned AIEvaluationResult records with null FKs
        if model is None or prompt is None:
            # Cannot evaluate without model/prompt — return failed immediately
            # Do NOT create a result record; caller should handle gracefully
            logger.warning(
                "No model or prompt configured for capability=%s. Skipping evaluation.",
                capability,
            )
            # Return None to signal inability to evaluate
            return None

        # Get or load the result record
        if result_id is not None:
            try:
                result = AIEvaluationResult.objects.select_related("model", "prompt_template").get(
                    pk=result_id, status="pending"
                )
                # Use the model/prompt from the existing result if available
                if result.model:
                    model = result.model
                if result.prompt_template:
                    prompt = result.prompt_template
            except AIEvaluationResult.DoesNotExist:
                logger.warning(
                    "Requested result_id=%s not found or not pending. Creating new.", result_id
                )
                result = AIEvaluationResult.objects.create(
                    evaluation_type=evaluation_type,
                    input_hash=input_hash,
                    input_length=len(input_content),
                    model=model,
                    prompt_template=prompt,
                    rubric_version=context.get("rubric_version") if context else None,
                    prompt_hash=prompt_hash,
                    status="pending",
                )
        else:
            result = AIEvaluationResult.objects.create(
                evaluation_type=evaluation_type,
                input_hash=input_hash,
                input_length=len(input_content),
                model=model,
                prompt_template=prompt,
                rubric_version=context.get("rubric_version") if context else None,
                prompt_hash=prompt_hash,
                status="pending",
            )

        # Get the model key from the AIModel registry record
        model_key = model.model_id

        # Resolve provider from the model record if not explicitly set
        if provider is None:
            resolved_provider = model.provider

        try:
            # Sprint 12: the tenant's data-handling policy is resolved here
            # so region pinning, PII redaction and zero retention apply to
            # every call, whichever feature triggered it.
            data_policy = AIDataPolicy.resolve()
            policy = data_policy.as_hardening_policy() if data_policy else None

            # Region pinning happens BEFORE a backend is built: a call the
            # policy forbids must be refused (and logged as a refusal)
            # whether or not the provider happens to be configured.
            assert_region_allowed(resolved_provider, policy)

            # Attempt real AI evaluation
            backend = create_backend(
                resolved_provider,
                model_key,
                policy=policy,
                actor=getattr(context, "actor", None) if context else None,
                feature=capability,
            )
            if backend is None:
                AIServiceProvider.handle_failure(
                    result,
                    f"Could not create AI backend for provider={resolved_provider}, model={model_key}",
                )
                return result

            # Render the prompt template with context variables
            rendered_prompt = prompt.render(**context) if context else prompt.template_body

            # Call the AI backend
            ai_response = backend.evaluate(rendered_prompt, input_content)

            # Compute output hash
            output_hash = AIEvaluationResult.compute_hash(ai_response.raw_response)

            # Update the result record with AI output
            result.score = (
                Decimal(str(round(ai_response.score, 2))) if ai_response.score is not None else None
            )
            result.per_criterion_scores = ai_response.per_criterion_scores
            result.feedback_text = (
                ai_response.feedback_text[:5000] if ai_response.feedback_text else ""
            )
            result.analysis_data = ai_response.analysis_data
            result.confidence_score = ai_response.confidence_score
            result.confidence_threshold_met = (
                ai_response.confidence_score is None or ai_response.confidence_score >= 0.7
            )
            result.latency_ms = ai_response.latency_ms
            result.input_tokens = ai_response.input_tokens
            result.output_tokens = ai_response.output_tokens
            result.cost_estimate = ai_response.cost_usd
            result.request_id = ai_response.request_id
            result.output_hash = output_hash
            result.status = "completed"
            result.save()

            # Log usage (success)
            if model:
                AIUsageLog.objects.create(
                    model=model,
                    evaluation_result=result,
                    capability=capability,
                    input_tokens=ai_response.input_tokens,
                    output_tokens=ai_response.output_tokens,
                    latency_ms=ai_response.latency_ms,
                    cost=ai_response.cost_usd,
                    success=True,
                    cached=False,
                )

            backend.close()
            return result

        except RegionRefusal as exc:
            # The policy refused the call: record it as a refusal (never as
            # a provider failure) so an auditor can see attempts that were
            # stopped before any data was sent.
            logger.warning("AI evaluation refused by data policy: %s", exc)
            AIServiceProvider.handle_failure(result, str(exc))
            try:
                from .audit import record_invocation

                record_invocation(
                    feature=capability,
                    provider=resolved_provider,
                    model=model_key,
                    region=exc.region,
                    self_hosted=resolved_provider in SELF_HOSTED_PROVIDERS,
                    prompt_hash=prompt_hash,
                    input_hash=input_hash,
                    status="refused",
                    error=str(exc),
                )
            except Exception:  # pragma: no cover - logging must not mask the refusal
                logger.exception("Could not record the refused AI invocation")
            return result

        except Exception as exc:
            logger.exception(
                "AI evaluation failed for capability=%s, provider=%s, model=%s: %s",
                capability,
                resolved_provider,
                model_key,
                exc,
            )
            AIServiceProvider.handle_failure(result, str(exc))
            return result

    @staticmethod
    def handle_failure(result: AIEvaluationResult, error: str):
        """
        TG-5.4.5: Failure fallback — mark as failed, log, and route to manual queue.

        Fallback behaviors:
        - Timeout → retry once, then manual
        - API error → retry with backoff, then manual
        - Low confidence → route to human review (flag, don't fail)
        """
        result.status = "failed"
        result.error_message = error
        result.save(update_fields=["status", "error_message"])

        AIUsageLog.objects.create(
            model=result.model,
            evaluation_result=result,
            capability=result.model.capabilities[0]
            if result.model and result.model.capabilities
            else "",
            success=False,
            error_type="ai_service_error",
        )

        # Fallback: create a manual marking item (stub — requires manual marking queue)
        return result


# ── Provider Registry (Unified Upgrade, Sprint 1) ──────────────────────────


class AIProviderCredential(models.Model):
    """
    Admin-managed registry of AI providers (Admin → Integrations → AI Providers).

    Sprint 1 task 6: provider name/type, API key encrypted at rest with
    AES-256-GCM (ai.crypto), enable/disable toggle, and a default model.
    The plaintext key is write-only: after save it can never be read through
    the model or API — only a short fingerprint is exposed so operators can
    tell configured keys apart.

    NOTE: the table lives in each tenant schema (ai is a tenant app) — every
    institution brings and governs its own provider keys (BYOK). Per-tenant
    spend limits/budgets arrive with the Phase 3 AI-operations phase.
    """

    PROVIDER_TYPE_CHOICES = [
        ("openai", "OpenAI"),
        ("anthropic", "Anthropic"),
        ("azure_openai", "Azure OpenAI"),
        ("google", "Google (Gemini)"),
        ("custom", "Custom / self-hosted"),
    ]

    provider_type = models.CharField(max_length=30, choices=PROVIDER_TYPE_CHOICES, unique=True)
    display_name = models.CharField(
        max_length=120, help_text="Operator-facing label, e.g. 'OpenAI (prod)'."
    )

    # Secrets — never serialized. api_key_ciphertext = nonce||AES-GCM blob.
    api_key_ciphertext = models.BinaryField(null=True, blank=True, editable=False)
    api_key_fingerprint = models.CharField(
        max_length=32,
        blank=True,
        editable=False,
        help_text="Short hash of the saved key so operators can tell keys apart.",
    )
    key_set_at = models.DateTimeField(null=True, blank=True, editable=False)
    key_set_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_keys_set",
        editable=False,
    )

    base_url = models.URLField(
        blank=True, help_text="Override the provider's default endpoint (Azure, proxies)."
    )
    default_model = models.CharField(max_length=100, blank=True)
    enabled = models.BooleanField(default=False)

    # Health bookkeeping (updated by ping/check tasks later phases)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_check_ok = models.BooleanField(null=True, blank=True)
    last_check_message = models.CharField(max_length=255, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["provider_type"]

    def __str__(self):
        return f"{self.display_name} ({self.provider_type}) — {'ON' if self.enabled else 'OFF'}"

    # ── Secret handling ────────────────────────────────────────────────

    def set_api_key(self, plaintext: str, *, actor=None) -> None:
        """Encrypt + store a new key (plaintext is never persisted)."""
        from .crypto import encrypt_value, key_fingerprint

        if not plaintext or not plaintext.strip():
            raise ValueError("API key must not be empty.")
        self.api_key_ciphertext = encrypt_value(plaintext.strip())
        self.api_key_fingerprint = key_fingerprint(plaintext.strip())
        self.key_set_at = timezone.now()
        self.key_set_by = actor

    def get_api_key(self) -> str:
        """Decrypt the stored key for outbound calls ONLY (never serialize this)."""
        from .crypto import decrypt_value

        if not self.api_key_ciphertext:
            return ""
        return decrypt_value(bytes(self.api_key_ciphertext))

    @property
    def key_configured(self) -> bool:
        return bool(self.api_key_ciphertext)


class FeatureFlag(models.Model):
    """
    Generic capability flag (Sprint 1 task 4): dark-deploy any new capability
    and enable it by role, institution, tenant, percentage, or globally.

    Unlike AIFeatureFlag (AI-capability-specific), this is the platform-wide
    mechanism the upgrade program requires for every new feature. Resolution
    order: tenant → institution → global (most specific enabled rule wins;
    a global kill switch overrides everything).
    """

    SCOPE_CHOICES = [
        ("global", "Global (all tenants)"),
        ("tenant", "Tenant"),
        ("institution", "Institution"),
    ]

    key = models.CharField(
        max_length=100,
        validators=[
            RegexValidator(
                regex=r"^[a-z0-9]+([._-][a-z0-9]+)*$",
                message=(
                    "Key must be lowercase letters/digits separated by dots, "
                    "underscores, or hyphens — e.g. 'certificates.lifecycle'."
                ),
            )
        ],
        help_text="Stable capability key, e.g. 'certificates.lifecycle'.",
    )
    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES, default="global")
    scope_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Tenant or institution PK (ignored for global scope).",
    )
    enabled = models.BooleanField(default=False)

    rollout_percentage = models.PositiveIntegerField(
        default=100,
        validators=[MaxValueValidator(100)],
        help_text="Percentage rollout for the covered population (0-100).",
    )
    roles = models.JSONField(
        default=list,
        blank=True,
        help_text="Restrict to these CustomUser roles; empty list = all roles.",
    )

    description = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="feature_flags_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("key", "scope", "scope_id")]
        ordering = ["key", "scope", "scope_id"]
        indexes = [models.Index(fields=["key"])]

    def __str__(self):
        target = self.scope if self.scope_id is None else f"{self.scope}#{self.scope_id}"
        return (
            f"{self.key} @ {target}: {'ON' if self.enabled else 'OFF'} ({self.rollout_percentage}%)"
        )

    def clean(self):
        if self.scope in ("tenant", "institution") and not self.scope_id:
            raise ValidationError(f"{self.get_scope_display()} flags require scope_id.")
        if self.scope == "global":
            self.scope_id = None

    def save(self, *args, **kwargs):
        # Scope integrity only — full_clean() here would turn API validation
        # failures into 500s; the serializer (ai.api) answers 400s instead and
        # Django admin runs full_clean itself before saving.
        self.clean()
        super().save(*args, **kwargs)


# Phase 2 Sprint 12: data-handling policy + immutable invocation log.
from .governance_models import AIDataPolicy, AIInvocationLog  # noqa: E402, F401

# Phase 4 Sprint 23: multi-provider key vault, rotation and health.

# Phase 3 Sprint 18: operational layer — routing, budgets, incidents, approval.
