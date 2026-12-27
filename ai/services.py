"""
AI provider backends — OpenAI, Anthropic, self-hosted, and abstract base.

Each backend handles:
- Connection pooling (httpx)
- Timeouts (connect + read)
- Retry with exponential backoff
- Circuit breaker (fail open after N consecutive failures)
- Token counting (tiktoken for OpenAI, approximation for Anthropic)
- Cost calculation from model pricing
- Response parsing into structured score/feedback

Phase 2 Sprint 12 (§3.8): before every call the base class runs the
hardening pipeline from `ai.hardening` — region pinning, PII redaction and
zero-retention — and every attempt lands in the immutable invocation log
(`ai.audit`). A provider that is not allowed to see the data never gets a
request at all.
"""

from __future__ import annotations

import json
import hashlib
import logging
import time
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional

import httpx

from .hardening import (
    SELF_HOSTED_PROVIDERS,
    DataPolicy,
    PreparedCall,
    RegionRefusal,
    prepare_call,
)
from .provider_config import (
    OPENAI_COMPATIBLE_PROVIDERS,
    ModelInfo,
    ProviderConfig,
    get_model_info,
    get_provider_config,
)

logger = logging.getLogger(__name__)


# ── Circuit Breaker ───────────────────────────────────────────────────────────


class CircuitBreaker:
    """
    Fail-open circuit breaker.

    After `threshold` consecutive failures, the breaker OPENs for `cooldown_seconds`.
    During cooldown, all calls fail immediately with CircuitBreakerOpen.
    After cooldown, the first call goes through (HALF_OPEN); if it succeeds,
    the breaker resets to CLOSED; if it fails, it goes back to OPEN.
    """

    def __init__(self, threshold: int = 5, cooldown_seconds: int = 30):
        self._threshold = threshold
        self._cooldown = cooldown_seconds
        self._failures = 0
        self._opened_at: float = 0.0
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        if self._failures < self._threshold:
            return False
        if time.monotonic() - self._opened_at >= self._cooldown:
            return False  # cooldown expired → half-open
        return True

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self._threshold:
                self._opened_at = time.monotonic()


class CircuitBreakerOpen(Exception):
    """Raised when the circuit breaker is open and no calls should be made."""
    pass


# ── Response envelope ─────────────────────────────────────────────────────────


@dataclass
class AIResponse:
    """Normalized response from any AI provider backend."""
    score: Optional[float] = None
    per_criterion_scores: dict[str, float] = field(default_factory=dict)
    feedback_text: str = ""
    analysis_data: dict[str, Any] = field(default_factory=dict)
    confidence_score: Optional[float] = None
    raw_response: str = ""
    request_id: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost_usd: Decimal = field(default_factory=lambda: Decimal("0.000000"))


# ── Abstract backend ──────────────────────────────────────────────────────────


class AIProviderBackend(ABC):
    """
    Contract for AI provider backends.

    Each subclass must implement _call_api() and count_tokens().
    The public evaluate() method handles retries, circuit breaking,
    timing, and cost calculation.
    """

    def __init__(
        self,
        config: ProviderConfig,
        model_info: ModelInfo,
        *,
        policy: Optional[DataPolicy] = None,
        actor=None,
        feature: str = "",
        institution=None,
    ):
        self._config = config
        self._model_info = model_info
        self._policy = policy or DataPolicy()
        self._actor = actor
        self._feature = feature
        self._institution = institution
        self._circuit_breaker = CircuitBreaker(
            threshold=config.circuit_breaker_threshold,
            cooldown_seconds=config.circuit_breaker_cooldown,
        )
        self._http_client: Optional[httpx.Client] = None

    @property
    def provider_name(self) -> str:
        return self._model_info.provider

    @property
    def model_id(self) -> str:
        return self._model_info.model_id

    def _get_client(self) -> httpx.Client:
        """Lazy-initialize a connection-pooled httpx client."""
        if self._http_client is None:
            limits = httpx.Limits(
                max_keepalive_connections=10,
                max_connections=20,
                keepalive_expiry=30,
            )
            timeout = httpx.Timeout(
                connect=self._config.timeout_connect,
                read=self._config.timeout_read,
                write=60,
                pool=10,
            )
            self._http_client = httpx.Client(
                limits=limits,
                timeout=timeout,
                http1=True,
                http2=False,
            )
        return self._http_client

    def evaluate(self, prompt: str, input_content: str, **kwargs) -> AIResponse:
        """
        Evaluate input content using this backend.

        Handles: the Sprint 12 hardening preflight (region pinning, PII
        redaction, zero retention), the circuit breaker, retry with
        backoff, timing, token counting, cost calculation, structured
        response parsing, and the immutable invocation log.
        """
        # ── Hardening preflight (before anything leaves the process) ──
        prepared: PreparedCall = prepare_call(
            provider=self.provider_name,
            model=self.model_id,
            prompt=prompt,
            input_content=input_content,
            policy=self._policy,
        )
        if prepared.redaction.total:
            logger.info(
                "Redacted %d PII item(s) before calling %s/%s: %s",
                prepared.redaction.total,
                self.provider_name,
                self.model_id,
                ", ".join(prepared.redaction.labels),
            )
        extras = prepared.extras or {}
        kwargs["extra_body"] = {**(kwargs.get("extra_body") or {}),
                                **(extras.get("body") or {})}
        kwargs["extra_headers"] = {**(kwargs.get("extra_headers") or {}),
                                   **(extras.get("headers") or {})}

        if self._circuit_breaker.is_open:
            raise CircuitBreakerOpen(
                f"Circuit breaker open for {self.provider_name}/{self.model_id}"
            )

        start_time = time.monotonic()
        last_error: Optional[Exception] = None

        max_retries = self._config.max_retries
        if max_retries < 1:
            max_retries = 1

        for attempt in range(max_retries):
            try:
                raw_response, request_id = self._call_api(
                    prepared.prompt, prepared.input_content, **kwargs
                )

                # Success — reset circuit breaker
                self._circuit_breaker.record_success()

                latency_ms = int((time.monotonic() - start_time) * 1000)

                # Count tokens
                input_tokens = self.count_tokens(
                    prepared.prompt + "\n" + prepared.input_content
                )
                output_tokens = self.count_tokens(raw_response)

                # Parse structured response
                parsed = self._parse_response(raw_response)

                # Calculate cost
                cost_usd = self._calculate_cost(input_tokens, output_tokens)

                self._record_invocation(
                    prepared=prepared,
                    status="completed",
                    request_id=request_id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                )

                return AIResponse(
                    score=parsed.get("score"),
                    per_criterion_scores=parsed.get("per_criterion_scores", {}),
                    feedback_text=parsed.get("feedback_text", ""),
                    analysis_data=parsed.get("analysis_data", {}),
                    confidence_score=parsed.get("confidence_score"),
                    raw_response=raw_response,
                    request_id=request_id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    cost_usd=cost_usd,
                )

            except CircuitBreakerOpen:
                raise
            except Exception as exc:
                last_error = exc
                self._circuit_breaker.record_failure()

                if attempt < max_retries - 1:
                    backoff = 2 ** attempt  # 1s, 2s, 4s
                    logger.warning(
                        "AI call attempt %d/%d failed for %s/%s: %s. Retrying in %ds.",
                        attempt + 1,
                        max_retries,
                        self.provider_name,
                        self.model_id,
                        exc,
                        backoff,
                    )
                    time.sleep(backoff)
                else:
                    logger.error(
                        "AI call failed after %d attempts for %s/%s: %s",
                        max_retries,
                        self.provider_name,
                        self.model_id,
                        exc,
                    )

        self._record_invocation(
            prepared=prepared,
            status="failed",
            request_id="",
            input_tokens=0,
            output_tokens=0,
            latency_ms=int((time.monotonic() - start_time) * 1000),
            error=str(last_error)[:500],
        )
        raise RuntimeError(
            f"AI call to {self.provider_name}/{self.model_id} failed after "
            f"{max_retries} attempts. Last error: {last_error}"
        )

    def _record_invocation(
        self,
        *,
        prepared: PreparedCall,
        status: str,
        request_id: str,
        input_tokens: int,
        output_tokens: int,
        latency_ms: int,
        error: str = "",
    ) -> None:
        """Append one row to the immutable AI invocation log.

        Logging must never be the reason an evaluation fails, so any error
        here is swallowed after being reported.
        """
        try:
            from .audit import record_invocation

            record_invocation(
                actor=self._actor,
                institution=self._institution,
                feature=self._feature,
                provider=self.provider_name,
                model=self.model_id,
                region=prepared.region,
                self_hosted=prepared.self_hosted,
                zero_retention=prepared.zero_retention,
                redactions=prepared.redaction.as_dict(),
                prompt_hash=hashlib.sha256(
                    prepared.prompt.encode("utf-8")).hexdigest(),
                input_hash=hashlib.sha256(
                    prepared.input_content.encode("utf-8")).hexdigest(),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=latency_ms,
                status=status,
                request_id=request_id,
                error=error,
            )
        except Exception:  # pragma: no cover - logging must not break a call
            logger.exception("Could not write the AI invocation log")

    @abstractmethod
    def _call_api(self, prompt: str, input_content: str, **kwargs) -> tuple[str, str]:
        """
        Make the actual API call.

        Returns:
            Tuple of (raw_response_text, provider_request_id).
        """
        ...

    @abstractmethod
    def count_tokens(self, text: str) -> int:
        """Count the number of tokens in the given text."""
        ...

    def _parse_response(self, raw: str) -> dict[str, Any]:
        """Parse the raw API response into structured fields."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Try to extract JSON from markdown code fences
            extracted = _extract_json_from_text(raw)
            if extracted:
                data = extracted
            else:
                return {
                    "score": None,
                    "feedback_text": raw[:2000],
                    "per_criterion_scores": {},
                    "analysis_data": {"raw_response": raw},
                }

        return {
            "score": data.get("score"),
            "feedback_text": data.get("feedback") or data.get("feedback_text", ""),
            "per_criterion_scores": data.get("per_criterion_scores", {}),
            "analysis_data": data.get("analysis", {}) or data.get("analysis_data", {}),
            "confidence_score": data.get("confidence") or data.get("confidence_score"),
        }

    def _calculate_cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        """Calculate USD cost based on model pricing (per 1M tokens)."""
        input_cost = (input_tokens / 1_000_000) * self._model_info.input_price_per_1m
        output_cost = (output_tokens / 1_000_000) * self._model_info.output_price_per_1m
        return Decimal(str(round(input_cost + output_cost, 6)))

    def close(self) -> None:
        """Close the HTTP client connection pool."""
        if self._http_client is not None:
            self._http_client.close()
            self._http_client = None

    def __del__(self):
        self.close()


# ── OpenAI Backend ────────────────────────────────────────────────────────────


class OpenAIBackend(AIProviderBackend):
    """
    OpenAI backend using the chat completions API.

    Uses httpx for connection pooling and explicitly manages API key auth.
    Supports JSON mode for structured output.
    """

    def _call_api(self, prompt: str, input_content: str, **kwargs) -> tuple[str, str]:
        client = self._get_client()
        base_url = (self._config.base_url or "https://api.openai.com/v1").rstrip("/")

        temperature = kwargs.get("temperature", 0.3)
        max_tokens = kwargs.get("max_tokens", self._model_info.max_tokens)
        use_json_mode = kwargs.get("json_mode", self._model_info.supports_json_mode)

        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": input_content},
        ]

        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}

        # Sprint 12: zero-retention body/header extras (store=false, marker).
        payload.update(kwargs.get("extra_body") or {})

        headers = {
            "Authorization": f"Bearer {self._config.api_key}",
            "Content-Type": "application/json",
        }
        headers.update(kwargs.get("extra_headers") or {})

        response = client.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json=payload,
        )

        if response.status_code != 200:
            error_detail = response.text[:1000]
            raise RuntimeError(
                f"OpenAI API returned {response.status_code}: {error_detail}"
            )

        data = response.json()
        request_id = data.get("id", "")

        # Extract content from the first choice
        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError("OpenAI returned no choices in the response")

        choice = choices[0]
        message = choice.get("message", {}) or {}
        content = message.get("content", "")

        # Some OpenAI-compatible gateways return content as a list of
        # parts rather than a string; str(list) is unparseable downstream,
        # so join the text parts. Reasoning models behind gateways may
        # also leave content empty and put the answer in
        # reasoning_content — use it rather than reporting an empty reply.
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        if not content:
            content = (
                message.get("reasoning_content")
                or message.get("refusal")
                or ""
            )

        return str(content), str(request_id)

    def count_tokens(self, text: str) -> int:
        """Count tokens using tiktoken (cl100k_base for modern OpenAI models)."""
        try:
            import tiktoken
            encoding = tiktoken.get_encoding("cl100k_base")
            return len(encoding.encode(text))
        except Exception:
            # Fallback: approximate 1 token ~= 4 characters
            return len(text) // 4


# ── Anthropic Backend ─────────────────────────────────────────────────────────


class AnthropicBackend(AIProviderBackend):
    """
    Anthropic backend using the Messages API.

    Uses httpx for connection pooling. System prompt is separate from messages.
    """

    ANTHROPIC_VERSION = "2023-06-01"

    def _call_api(self, prompt: str, input_content: str, **kwargs) -> tuple[str, str]:
        client = self._get_client()
        base_url = self._config.base_url or "https://api.anthropic.com/v1"

        temperature = kwargs.get("temperature", 0.3)
        max_tokens = kwargs.get("max_tokens", self._model_info.max_tokens)

        payload: dict[str, Any] = {
            "model": self.model_id,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": prompt,
            "messages": [{"role": "user", "content": input_content}],
        }
        payload.update(kwargs.get("extra_body") or {})

        headers = {
            "x-api-key": self._config.api_key,
            "anthropic-version": self.ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        }
        headers.update(kwargs.get("extra_headers") or {})

        response = client.post(
            f"{base_url}/messages",
            headers=headers,
            json=payload,
        )

        if response.status_code != 200:
            error_detail = response.text[:1000]
            raise RuntimeError(
                f"Anthropic API returned {response.status_code}: {error_detail}"
            )

        data = response.json()
        request_id = data.get("id", "")

        # Extract content from response
        content_list = data.get("content", [])
        text_parts = []
        for block in content_list:
            if block.get("type") == "text":
                text_parts.append(block.get("text", ""))

        content = "\n".join(text_parts)

        return str(content), str(request_id)

    def count_tokens(self, text: str) -> int:
        """
        Approximate token count for Anthropic models.

        Claude uses a similar tokenization to GPT but not identical.
        For accurate counts, track API-reported usage via usage_input/output_tokens.
        """
        # Approximate: 1 token ~= 4 characters for English text
        return len(text) // 4


# ── Self-hosted backends (Phase 2 Sprint 12 §3.8) ───────────────────────────


class SelfHostedBackend(OpenAIBackend):
    """Ollama / vLLM / LM Studio — OpenAI-compatible, inside the network.

    Differences from the hosted OpenAI backend, all of them consequences of
    the inference being local:
    - no vendor API key (the endpoint is the operator's own machine),
    - JSON mode is opt-in because small open-weight models do not always
      honour ``response_format``; the base class falls back to extracting a
      JSON object out of the text,
    - no real tokenizer, so tokens are approximated (and cost is zero),
    - a long read timeout, because a 14B model on a laptop is slow but not
      broken.
    """

    def __init__(self, config: ProviderConfig, model_info: ModelInfo, **kwargs):
        super().__init__(config, model_info, **kwargs)
        # Local generation is slower than an API round trip.
        self._config.timeout_read = max(self._config.timeout_read, 300)

    def _call_api(self, prompt: str, input_content: str, **kwargs) -> tuple[str, str]:
        # JSON mode off by default: the OpenAI-compatible servers accept the
        # field but smaller local models frequently ignore it.
        kwargs.setdefault("json_mode", False)
        return super()._call_api(prompt, input_content, **kwargs)

    def count_tokens(self, text: str) -> int:
        """~4 characters per token is close enough for local models."""
        return max(1, len(text) // 4) if text else 0


# ── Sprint 23 backends: the rest of the BYO-AI roster ────────────────────────


class GeminiBackend(AIProviderBackend):
    """Google Gemini — generateContent wire format, key as query param."""

    def _call_api(self, prompt: str, input_content: str,
                  **kwargs) -> tuple[str, str]:
        client = self._get_client()
        base = (self._config.base_url
                or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        payload = {
            "contents": [
                {"role": "user",
                 "parts": [{"text": f"{prompt}\n\n{input_content}"}]}],
            "generationConfig": {
                "temperature": kwargs.get("temperature", 0.3),
                "maxOutputTokens": kwargs.get(
                    "max_tokens", self._model_info.max_tokens),
            },
        }
        response = client.post(
            f"{base}/models/{self.model_id}:generateContent",
            params={"key": self._config.api_key}, json=payload)
        if response.status_code != 200:
            raise RuntimeError(
                f"Gemini returned {response.status_code}: {response.text[:500]}")
        data = response.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini returned no candidates")
        parts = candidates[0].get("content", {}).get("parts") or []
        content = "".join(p.get("text", "") for p in parts)
        return str(content), str(data.get("responseId", ""))

    def count_tokens(self, text: str) -> int:
        return max(1, len(text) // 4) if text else 0


class CohereBackend(AIProviderBackend):
    """Cohere v2 chat — role/content messages, no JSON mode guarantee."""

    def _call_api(self, prompt: str, input_content: str,
                  **kwargs) -> tuple[str, str]:
        client = self._get_client()
        base = (self._config.base_url or "https://api.cohere.com/v2").rstrip("/")
        payload = {
            "model": self.model_id,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": input_content},
            ],
            "temperature": kwargs.get("temperature", 0.3),
            "max_tokens": kwargs.get("max_tokens", self._model_info.max_tokens),
        }
        response = client.post(
            f"{base}/chat",
            headers={"Authorization": f"Bearer {self._config.api_key}"},
            json=payload)
        if response.status_code != 200:
            raise RuntimeError(
                f"Cohere returned {response.status_code}: {response.text[:500]}")
        data = response.json()
        content = "".join(
            m.get("content", "")
            for m in data.get("message", {}).get("content", []))
        return str(content), str(data.get("id", ""))

    def count_tokens(self, text: str) -> int:
        return max(1, len(text) // 4) if text else 0


class BedrockBackend(AIProviderBackend):
    """AWS Bedrock via its OpenAI-compatible endpoint: the "/openai/v1"
    chat-completions surface speaks the OpenAI wire format with an AWS
    SigV4-ish bearer; the deployed form signs with the platform's AWS
    credentials. Until live credentials are provisioned, this rides the
    OpenAI-compatible path with the configured base URL."""

    def _call_api(self, prompt: str, input_content: str,
                  **kwargs) -> tuple[str, str]:
        kwargs.setdefault("json_mode", False)  # Nova honours text prompts
        return OpenAIBackend._call_api(self, prompt, input_content, **kwargs)

    def count_tokens(self, text: str) -> int:
        # Same approximation as the OpenAI-compatible wire it rides.
        return OpenAIBackend.count_tokens(self, text)


# ── Backend factory ───────────────────────────────────────────────────────────


def create_backend(
    provider: str,
    model_key: str,
    *,
    policy: Optional[DataPolicy] = None,
    actor=None,
    feature: str = "",
    institution=None,
) -> Optional[AIProviderBackend]:
    """
    Create an AI backend instance for the given provider and model.

    Args:
        provider: 'openai', 'anthropic' or a self-hosted name
            ('ollama', 'vllm', 'lmstudio').
        model_key: Model registry key (e.g. 'gpt-4o', 'llama3.1').
        policy: Tenant data-handling policy — region pinning, PII redaction
            and zero retention. Defaults to `DEFAULT_POLICY`.
        actor: The user on whose behalf the call is made (invocation log).
        feature: Capability/feature label for the invocation log.

    Returns:
        Configured backend instance, or None if provider/model not found.
    """
    config = get_provider_config(provider)
    if config is None:
        logger.error("No provider configuration found for '%s'", provider)
        return None

    if config.requires_api_key and not config.api_key:
        logger.error("No API key configured for provider '%s'", provider)
        return None

    model_info = get_model_info(model_key)
    if model_info is None:
        logger.error("No model info found for '%s'", model_key)
        return None

    if provider == "custom_openai" and config.default_model \
            and config.default_model != "default":
        # The registry entry is a placeholder ("custom/default" →
        # wire name "default"); the operator names the real model via
        # CUSTOM_OPENAI_MODEL, and that is what the endpoint expects
        # in the request. Pricing stays the registry entry's (zero).
        from dataclasses import replace

        model_info = replace(model_info, model_id=config.default_model)

    extra = {
        "policy": policy,
        "actor": actor,
        "feature": feature,
        "institution": institution,
    }
    if provider == "openai":
        return OpenAIBackend(config, model_info, **extra)
    elif provider == "anthropic":
        return AnthropicBackend(config, model_info, **extra)
    elif provider in SELF_HOSTED_PROVIDERS:
        return SelfHostedBackend(config, model_info, **extra)
    elif provider == "google_gemini":
        return GeminiBackend(config, model_info, **extra)
    elif provider == "cohere":
        return CohereBackend(config, model_info, **extra)
    elif provider == "aws_bedrock":
        return BedrockBackend(config, model_info, **extra)
    elif provider in OPENAI_COMPATIBLE_PROVIDERS:
        # azure_openai, mistral, meta_llama, custom_openai: the OpenAI
        # wire format against a different base URL. base_url is required.
        if not config.base_url:
            logger.error(
                "Provider '%s' is OpenAI-compatible and needs a base_url.",
                provider)
            return None
        return OpenAIBackend(config, model_info, **extra)
    else:
        logger.error("Unsupported provider: '%s'", provider)
        return None


# ── Helpers ───────────────────────────────────────────────────────────────────


def _balanced_json_candidates(text: str):
    """
    Yield balanced ``{...}`` substrings, string- and escape-aware.

    A greedy ``{.*}`` regex spans from the first brace to the last, so any
    prose commentary containing braces — or trailing commentary after the
    object — corrupts the candidate. Scanning for balanced objects lets
    each plausible object be tried on its own. An unbalanced tail (the
    reply was cut off mid-object) yields nothing, which is how truncation
    stays a refusal rather than a half-applied draft.
    """
    starts = [i for i, ch in enumerate(text) if ch == "{"]
    for start in starts:
        depth = 0
        in_string = False
        escaped = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    yield text[start:i + 1]
                    break


def _loads_lenient(candidate: str) -> Optional[dict]:
    """json.loads, with one repair pass for trailing commas."""
    import re

    for text in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return None


def _extract_json_from_text(text: str) -> Optional[dict]:
    """
    Extract a JSON object from a model reply.

    Gateways and models wrap structured output in markdown fences, precede
    it with commentary ("Here is the course structure:"), or append a
    closing remark — all refused as ``not_json`` by the previous
    fence-or-greedy-regex extractor even when a perfectly valid object was
    present (observed live against a local OpenAI-compatible gateway,
    27 Dec 2026). Order: whole text, fenced blocks, then every balanced
    object in the text. Shape validation still happens in the caller —
    extraction being lenient never means acceptance is.
    """
    import re

    if not text or not text.strip():
        return None

    data = _loads_lenient(text.strip())
    if data is not None:
        return data

    for fence in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.DOTALL):
        data = _loads_lenient(fence.group(1).strip())
        if data is not None:
            return data
        for candidate in _balanced_json_candidates(fence.group(1)):
            data = _loads_lenient(candidate)
            if data is not None:
                return data

    for candidate in _balanced_json_candidates(text):
        data = _loads_lenient(candidate)
        if data is not None:
            return data

    return None


def _looks_truncated(text: str) -> bool:
    """True when the reply starts a JSON object it never finishes."""
    if not text:
        return False
    # Ignore braces inside strings when counting balance.
    depth = 0
    in_string = False
    escaped = False
    saw_open = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
            saw_open = True
        elif ch == "}":
            depth -= 1
    return saw_open and (depth > 0 or in_string)
