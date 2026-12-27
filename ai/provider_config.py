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
    #: Where this provider runs — region pinning (Phase 2 Sprint 12 §3.8).
    #: Self-hosted providers are always ``local``: inference never leaves
    #: the operator's network.
    region: str = "us"
    self_hosted: bool = False

    @property
    def requires_api_key(self) -> bool:
        """Self-hosted inference has no vendor key — localhost is the key."""
        return not self.self_hosted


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
    # ── Sprint 23: the extended roster ────────────────────────────────
    "azure/gpt-4o": ModelInfo(
        provider="azure_openai", model_id="gpt-4o",
        display_name="GPT-4o (Azure)",
        input_price_per_1m=2.50, output_price_per_1m=10.00),
    "bedrock/nova-pro": ModelInfo(
        provider="aws_bedrock", model_id="us.amazon.nova-pro-v1:0",
        display_name="Amazon Nova Pro",
        input_price_per_1m=0.80, output_price_per_1m=3.20),
    "gemini/gemini-1.5-pro": ModelInfo(
        provider="google_gemini", model_id="gemini-1.5-pro",
        display_name="Gemini 1.5 Pro",
        input_price_per_1m=1.25, output_price_per_1m=5.00),
    "mistral/mistral-large": ModelInfo(
        provider="mistral", model_id="mistral-large-latest",
        display_name="Mistral Large",
        input_price_per_1m=2.00, output_price_per_1m=6.00),
    "llama/llama-3.1-405b": ModelInfo(
        provider="meta_llama", model_id="llama-3.1-405b-instruct",
        display_name="Llama 3.1 405B",
        input_price_per_1m=2.70, output_price_per_1m=2.70),
    "cohere/command-r-plus": ModelInfo(
        provider="cohere", model_id="command-r-plus",
        display_name="Command R+",
        input_price_per_1m=2.50, output_price_per_1m=10.00),
    "custom/default": ModelInfo(
        provider="custom_openai", model_id="default",
        display_name="Custom OpenAI-compatible",
        input_price_per_1m=0.0, output_price_per_1m=0.0,
        # Many OpenAI-compatible gateways choke on or mishandle
        # response_format=json_object (error text with a 200, empty
        # content); the generator prompts demand JSON and the extractor
        # is lenient, so do not send it to an unknown gateway.
        supports_json_mode=False,
        # Structured drafts (a multi-week course design) need headroom;
        # reasoning models behind gateways spend output tokens thinking.
        max_tokens=8192),
    # ── Self-hosted (Phase 2 Sprint 12 §3.8) ───────────────────────────
    # Free at the margin because the compute is the operator's own, and
    # pinned to the `local` region by PROVIDER_CONFIGS below.
    "llama3.1": ModelInfo(
        provider="ollama",
        model_id="llama3.1",
        display_name="Llama 3.1 (self-hosted)",
        input_price_per_1m=0.0,
        output_price_per_1m=0.0,
        supports_json_mode=True,
        max_tokens=4096,
    ),
    "mistral-nemo": ModelInfo(
        provider="ollama",
        model_id="mistral-nemo",
        display_name="Mistral Nemo (self-hosted)",
        input_price_per_1m=0.0,
        output_price_per_1m=0.0,
        supports_json_mode=True,
        max_tokens=4096,
    ),
    "qwen2.5-14b-instruct": ModelInfo(
        provider="vllm",
        model_id="qwen2.5-14b-instruct",
        display_name="Qwen 2.5 14B (self-hosted)",
        input_price_per_1m=0.0,
        output_price_per_1m=0.0,
        supports_json_mode=True,
        max_tokens=4096,
    ),
    "local-instruct": ModelInfo(
        provider="lmstudio",
        model_id="local-instruct",
        display_name="Local instruct model (self-hosted)",
        input_price_per_1m=0.0,
        output_price_per_1m=0.0,
        supports_json_mode=True,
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

#: Capability → self-hosted model, used when a tenant runs
#: ``self_hosted_only`` and no local model has been chosen explicitly.
SELF_HOSTED_DEFAULT_MODELS: dict[str, str] = {
    "writing_scoring": "llama3.1",
    "writing_feedback": "llama3.1",
    "grammar_analysis": "mistral-nemo",
    "essay_generation": "llama3.1",
}

# ── Provider configurations ───────────────────────────────────────────────────

PROVIDER_CONFIGS: dict[str, ProviderConfig] = {
    "openai": ProviderConfig(
        api_key=os.getenv("OPENAI_API_KEY", ""),
        base_url=os.getenv("OPENAI_BASE_URL", None),
        default_model="gpt-4o-mini",
        region=os.getenv("OPENAI_REGION", "us"),
    ),
    "anthropic": ProviderConfig(
        api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        base_url=os.getenv("ANTHROPIC_BASE_URL", None),
        default_model="claude-3-5-sonnet-20241022",
        region=os.getenv("ANTHROPIC_REGION", "us"),
    ),
    # ── Self-hosted, OpenAI-compatible wire format (Sprint 12) ──────────
    # No API key: the endpoint is the operator's own machine or network.
    "ollama": ProviderConfig(
        api_key="local",
        base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"),
        default_model="llama3.1",
        region="local",
        self_hosted=True,
        # Local models are slower than an API call; a breaker trip is
        # cheap to recover from by restarting the server.
        circuit_breaker_threshold=3,
        circuit_breaker_cooldown=20,
    ),
    "vllm": ProviderConfig(
        api_key=os.getenv("VLLM_API_KEY", "local"),
        base_url=os.getenv("VLLM_BASE_URL", "http://127.0.0.1:8000/v1"),
        default_model="qwen2.5-14b-instruct",
        region="local",
        self_hosted=True,
    ),
    "lmstudio": ProviderConfig(
        api_key="local",
        base_url=os.getenv("LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1"),
        default_model="local-instruct",
        region="local",
        self_hosted=True,
    ),
    # ── Phase 4 Sprint 23: the full BYO-AI roster ────────────────────────
    # Each is a drop-in config + a thin adapter on an existing wire
    # format; no core change. Regions follow the vendor's hosted locus so
    # Phase 2's region pinning applies unchanged.
    "azure_openai": ProviderConfig(
        api_key=os.getenv("AZURE_OPENAI_API_KEY", ""),
        base_url=os.getenv("AZURE_OPENAI_BASE_URL", ""),
        default_model="gpt-4o",
        region="eu",
    ),
    "aws_bedrock": ProviderConfig(
        api_key=os.getenv("AWS_BEDROCK_ACCESS_KEY", ""),
        base_url=os.getenv("AWS_BEDROCK_BASE_URL", ""),
        default_model="us.amazon.nova-pro-v1:0",
        region="us",
    ),
    "google_gemini": ProviderConfig(
        api_key=os.getenv("GEMINI_API_KEY", ""),
        base_url=os.getenv(
            "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"),
        default_model="gemini-1.5-pro",
        region="us",
    ),
    "mistral": ProviderConfig(
        api_key=os.getenv("MISTRAL_API_KEY", ""),
        base_url=os.getenv("MISTRAL_BASE_URL", "https://api.mistral.ai/v1"),
        default_model="mistral-large-latest",
        region="eu",
    ),
    "meta_llama": ProviderConfig(
        api_key=os.getenv("LLAMA_API_KEY", ""),
        base_url=os.getenv("LLAMA_BASE_URL", "https://api.llama-api.com/v1"),
        default_model="llama-3.1-405b-instruct",
        region="us",
    ),
    "cohere": ProviderConfig(
        api_key=os.getenv("COHERE_API_KEY", ""),
        base_url=os.getenv("COHERE_BASE_URL", "https://api.cohere.com/v2"),
        default_model="command-r-plus",
        region="eu",
    ),
    "custom_openai": ProviderConfig(
        # Generic OpenAI-compatible endpoint: the tenant names the base
        # URL and the model; the wire format does the rest. The endpoint
        # is operator-chosen and typically on the operator's own network
        # (e.g. a local gateway), so the region defaults to ``local`` —
        # set CUSTOM_OPENAI_REGION if it actually runs elsewhere, or
        # region pinning will (correctly) refuse it.
        api_key=os.getenv("CUSTOM_OPENAI_API_KEY", ""),
        base_url=os.getenv("CUSTOM_OPENAI_BASE_URL", ""),
        default_model=os.getenv("CUSTOM_OPENAI_MODEL", "default"),
        region=os.getenv("CUSTOM_OPENAI_REGION", "local"),
    ),
}

#: Sprint 23 providers that speak the OpenAI wire format. They reuse
#: OpenAIBackend verbatim — a new adapter for a compatible API would be
#: a copy with the names changed.
OPENAI_COMPATIBLE_PROVIDERS = (
    "azure_openai", "mistral", "meta_llama", "custom_openai",
)

# ── Rate limits (requests per minute) ─────────────────────────────────────────

RATE_LIMITS: dict[str, int] = {
    "openai": int(os.getenv("OPENAI_RATE_LIMIT_RPM", "500")),
    "anthropic": int(os.getenv("ANTHROPIC_RATE_LIMIT_RPM", "50")),
    "ollama": int(os.getenv("OLLAMA_RATE_LIMIT_RPM", "20")),
    "vllm": int(os.getenv("VLLM_RATE_LIMIT_RPM", "60")),
    "lmstudio": int(os.getenv("LMSTUDIO_RATE_LIMIT_RPM", "20")),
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
                # Region pinning must survive a settings override —
                # dropping it here silently re-homed every provider
                # to the dataclass default ("us").
                region=provider_settings.get("region", config.region),
                self_hosted=provider_settings.get("self_hosted", config.self_hosted),
            )
    except Exception:
        pass

    return config
