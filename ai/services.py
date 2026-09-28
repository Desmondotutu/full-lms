"""
AI provider backends — OpenAI, Anthropic, and abstract base.

Each backend handles:
- Connection pooling (httpx)
- Timeouts (connect + read)
- Retry with exponential backoff
- Circuit breaker (fail open after N consecutive failures)
- Token counting (tiktoken for OpenAI, approximation for Anthropic)
- Cost calculation from model pricing
- Response parsing into structured score/feedback
"""

from __future__ import annotations

import json
import logging
import time
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional

import httpx

from .provider_config import (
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

    def __init__(self, config: ProviderConfig, model_info: ModelInfo):
        self._config = config
        self._model_info = model_info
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

        Handles: circuit breaker, retry with backoff, timing, token counting,
        cost calculation, and structured response parsing.
        """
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
                raw_response, request_id = self._call_api(prompt, input_content, **kwargs)

                # Success — reset circuit breaker
                self._circuit_breaker.record_success()

                latency_ms = int((time.monotonic() - start_time) * 1000)

                # Count tokens
                input_tokens = self.count_tokens(prompt + "\n" + input_content)
                output_tokens = self.count_tokens(raw_response)

                # Parse structured response
                parsed = self._parse_response(raw_response)

                # Calculate cost
                cost_usd = self._calculate_cost(input_tokens, output_tokens)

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

        raise RuntimeError(
            f"AI call to {self.provider_name}/{self.model_id} failed after "
            f"{max_retries} attempts. Last error: {last_error}"
        )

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
        base_url = self._config.base_url or "https://api.openai.com/v1"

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

        headers = {
            "Authorization": f"Bearer {self._config.api_key}",
            "Content-Type": "application/json",
        }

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

        content = choices[0].get("message", {}).get("content", "")

        # Token counts are measured via tiktoken in the base evaluate() method.
        # The API-reported usage (data["usage"]) is informational and can be
        # accessed by overrides if needed.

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

        headers = {
            "x-api-key": self._config.api_key,
            "anthropic-version": self.ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        }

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


# ── Backend factory ───────────────────────────────────────────────────────────


def create_backend(provider: str, model_key: str) -> Optional[AIProviderBackend]:
    """
    Create an AI backend instance for the given provider and model.

    Args:
        provider: 'openai' or 'anthropic'
        model_key: Model registry key (e.g., 'gpt-4o', 'claude-3-5-sonnet-20241022')

    Returns:
        Configured backend instance, or None if provider/model not found.
    """
    config = get_provider_config(provider)
    if config is None:
        logger.error("No provider configuration found for '%s'", provider)
        return None

    if not config.api_key:
        logger.error("No API key configured for provider '%s'", provider)
        return None

    model_info = get_model_info(model_key)
    if model_info is None:
        logger.error("No model info found for '%s'", model_key)
        return None

    if provider == "openai":
        return OpenAIBackend(config, model_info)
    elif provider == "anthropic":
        return AnthropicBackend(config, model_info)
    else:
        logger.error("Unsupported provider: '%s'", provider)
        return None


# ── Helpers ───────────────────────────────────────────────────────────────────


def _extract_json_from_text(text: str) -> Optional[dict]:
    """Extract a JSON object from text that may contain markdown fences."""
    import re

    # Try ```json ... ``` blocks
    fence_match = re.search(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.DOTALL)
    if fence_match:
        try:
            return json.loads(fence_match.group(1))
        except json.JSONDecodeError:
            pass

    # Try raw JSON object anywhere in the text
    for match in re.finditer(r"\{.*\}", text, re.DOTALL):
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            continue

    return None
