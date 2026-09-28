"""
AI provider configuration — model mappings, pricing, rate limits, defaults.

All values are overridable via Django settings or environment variables.
This module must be importable without Django (pure Python config).
"""

import os
from dataclasses import dataclass, field
from typing import Optional


# ── Provider definitions ──────────────────────────────────────────────────────

@dataclass
class ProviderConfig:
    """Configuration for a single AI provider."""
    api_key: str = ""
    base_url: Optional[str] = None
    default_model: str = ""
    timeout_connect: int = 30
    timeout_read: int = 120
    max_retries: int = 3
    circuit_breaker_threshold: int = 5
    circuit_breaker_cooldown: int = 30


@dataclass
class ModelInfo:
    """Metadata for a registered model."""
    provider: str
    model_id: str
    display_name: str
    input_price_per_1m: float   # USD per 1M input tokens
    output_price_per_1m: float  # USD per 1M output tokens
    supports_json_mode: bool = True
    max_tokens: int = 4096


# ── Model registry ────────────────────────────────────────────────────────────
# Pricing in USD per 1M tokens. Sources: provider pricing pages.

MODEL_REGISTRY: dict[str, ModelInfo] = {
    # OpenAI models
    "gpt-4o": ModelInfo(
        provider="openai",
        model_id="gpt-4o",
        display_name="GPT-4o",
        input_price_per_1m=2.50,
        output_price_per_1m=10.00,
        supports_json_mode=True,
        max_tokens=4096,
    ),
    "gpt-4o-mini": ModelInfo(
        provider="openai",
        model_id="gpt-4o-mini",
        display_name="GPT-4o Mini",
        input_price_per_1m=0.15,
        output_price_per_1m=0.60,
        supports_json_mode=True,
        max_tokens=4096,
    ),
    "gpt-4-turbo": ModelInfo(
        provider="openai",
        model_id="gpt-4-turbo",
        display_name="GPT-4 Turbo",
        input_price_per_1m=10.00,
        output_price_per_1m=30.00,
        supports_json_mode=True,
        max_tokens=4096,
    ),
    "gpt-3.5-turbo": ModelInfo(
        provider="openai",
        model_id="gpt-3.5-turbo",
        display_name="GPT-3.5 Turbo",
        input_price_per_1m=0.50,
        output_price_per_1m=1.50,
        supports_json_mode=True,
        max_tokens=4096,
    ),
    # Anthropic models
    "claude-3-5-sonnet-20241022": ModelInfo(
        provider="anthropic",
        model_id="claude-3-5-sonnet-20241022",
        display_name="Claude 3.5 Sonnet",
        input_price_per_1m=3.00,
        output_price_per_1m=15.00,
        supports_json_mode=False,  # Anthropic uses prompt instruction for JSON
        max_tokens=4096,
    ),
    "claude-3-haiku-20240307": ModelInfo(
        provider="anthropic",
        model_id="claude-3-haiku-20240307",
        display_name="Claude 3 Haiku",
        input_price_per_1m=0.25,
        output_price_per_1m=1.25,
        supports_json_mode=False,
        max_tokens=4096,
    ),
    "claude-3-opus-20240229": ModelInfo(
        provider="anthropic",
        model_id="claude-3-opus-20240229",
        display_name="Claude 3 Opus",
        input_price_per_1m=15.00,
        output_price_per_1m=75.00,
        supports_json_mode=False,
        max_tokens=4096,
    ),
}

# ── Default models per capability ─────────────────────────────────────────────

DEFAULT_MODELS: dict[str, str] = {
    "writing_scoring": "gpt-4o-mini",
    "writing_feedback": "gpt-4o",
    "speech_transcription": "gpt-4o-mini",
    "pronunciation_assessment": "gpt-4o-mini",
    "fluency_analysis": "gpt-4o-mini",
    "grammar_analysis": "gpt-4o-mini",
    "essay_generation": "gpt-4o",
}

# ── Provider configurations ───────────────────────────────────────────────────

PROVIDER_CONFIGS: dict[str, ProviderConfig] = {
    "openai": ProviderConfig(
        api_key=os.getenv("OPENAI_API_KEY", ""),
        base_url=os.getenv("OPENAI_BASE_URL", None),
        default_model="gpt-4o-mini",
    ),
    "anthropic": ProviderConfig(
        api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        base_url=os.getenv("ANTHROPIC_BASE_URL", None),
        default_model="claude-3-5-sonnet-20241022",
    ),
}

# ── Rate limits (requests per minute) ─────────────────────────────────────────

RATE_LIMITS: dict[str, int] = {
    "openai": int(os.getenv("OPENAI_RATE_LIMIT_RPM", "500")),
    "anthropic": int(os.getenv("ANTHROPIC_RATE_LIMIT_RPM", "50")),
}

DEFAULT_PROVIDER = os.getenv("AI_DEFAULT_PROVIDER", "openai")

# ── Helper functions ──────────────────────────────────────────────────────────


def get_model_info(model_key: str) -> Optional[ModelInfo]:
    """Look up a model by its registry key."""
    return MODEL_REGISTRY.get(model_key)


def get_model_for_capability(capability: str) -> Optional[ModelInfo]:
    """Get the default model info for a given capability."""
    model_key = DEFAULT_MODELS.get(capability)
    if model_key:
        return MODEL_REGISTRY.get(model_key)
    return None


def get_provider_config(provider: str) -> Optional[ProviderConfig]:
    """Get provider configuration, with optional Django settings override."""
    config = PROVIDER_CONFIGS.get(provider)
    if config is None:
        return None

    # Try Django settings override
    try:
        from django.conf import settings
        ai_providers = getattr(settings, "AI_PROVIDERS", {})
        provider_settings = ai_providers.get(provider, {})
        if provider_settings:
            config = ProviderConfig(
                api_key=provider_settings.get("api_key", config.api_key),
                base_url=provider_settings.get("base_url", config.base_url),
                default_model=provider_settings.get("default_model", config.default_model),
                timeout_connect=getattr(settings, "AI_REQUEST_TIMEOUT_CONNECT", config.timeout_connect),
                timeout_read=getattr(settings, "AI_REQUEST_TIMEOUT", config.timeout_read),
                max_retries=getattr(settings, "AI_MAX_RETRIES", config.max_retries),
                circuit_breaker_threshold=config.circuit_breaker_threshold,
                circuit_breaker_cooldown=config.circuit_breaker_cooldown,
            )
    except Exception:
        pass

    return config
