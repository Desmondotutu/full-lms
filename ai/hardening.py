"""
AI data-handling hardening (Phase 2, Sprint 12 — §3.8, A16).

Four controls, all enforced **before** a byte leaves the building:

1. **Self-hosted providers.** `ollama`, `vllm` and `lmstudio` speak the
   OpenAI-compatible wire format, so one backend covers all three. A
   self-hosted provider needs no API key, is pinned to the region
   ``local``, and always costs zero.
2. **Region pinning.** Every provider config declares the region its
   inference happens in (``us`` / ``eu`` / ``apac`` / ``local``). A
   tenant policy names the regions it is allowed to use; a call outside
   that set is **refused** (409-shaped ``RegionRefusal``), never silently
   downgraded.
3. **PII redaction.** Prompts and student content are scrubbed of e-mail
   addresses, phone numbers, IBANs, payment-card numbers (Luhn-checked),
   national-id-like numbers, passport references, and IP addresses before
   they are sent. Each hit is reported so the caller can show it.
   Free-text person names are **not** regex-guessable; pass them as
   template variables so they can be substituted instead.
4. **Zero retention.** When enabled, the request carries ``store=false``
   and the zero-retention marker header, the response body is not kept
   in process logs, and only hashes reach the invocation log.

This module is import-light (no Django models at import time) so it can be
unit-tested and reused by Celery tasks.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

# ── Regions ────────────────────────────────────────────────────────────────

REGION_US = "us"
REGION_EU = "eu"
REGION_APAC = "apac"
REGION_LOCAL = "local"

ALL_REGIONS = (REGION_US, REGION_EU, REGION_APAC, REGION_LOCAL)

#: Where each built-in provider actually runs. ``local`` means the
#: inference happens inside the operator's own network — the only region
#: that is always acceptable.
PROVIDER_REGIONS: dict[str, str] = {
    "openai": REGION_US,
    "anthropic": REGION_US,
    "ollama": REGION_LOCAL,
    "vllm": REGION_LOCAL,
    "lmstudio": REGION_LOCAL,
    # Sprint 23 roster — regions mirror ai.provider_config so pinning
    # applies to them instead of refusing them as unknown providers.
    "azure_openai": REGION_EU,
    "aws_bedrock": REGION_US,
    "google_gemini": REGION_US,
    "mistral": REGION_EU,
    "meta_llama": REGION_US,
    "cohere": REGION_EU,
    # Operator-chosen OpenAI-compatible endpoint: typically on the
    # operator's own network (a local gateway), hence ``local`` unless
    # the operator declares otherwise.
    "custom_openai": os.getenv("CUSTOM_OPENAI_REGION", REGION_LOCAL),
}


class RegionRefusal(Exception):
    """A call that the tenant's data-residency policy forbids.

    Raised rather than returned so a misconfigured provider fails the
    evaluation loudly instead of leaking data to the wrong jurisdiction.
    """

    code = "region_refused"

    def __init__(self, provider: str, region: str, allowed: Iterable[str]):
        self.provider = provider
        self.region = region
        self.allowed = sorted(set(allowed))
        super().__init__(
            f"Provider '{provider}' runs in region '{region}', which this "
            f"tenant's data-residency policy does not allow "
            f"(allowed: {', '.join(self.allowed) or 'none'})."
        )

    @property
    def detail(self) -> str:
        return str(self)

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "detail": self.detail,
            "provider": self.provider,
            "region": self.region,
            "allowed_regions": self.allowed,
        }


# ── Policy ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DataPolicy:
    """What a tenant permits for AI inference.

    ``self_hosted_only`` is the strictest setting: only providers running
    inside the operator's network may be called at all.
    """

    allowed_regions: tuple[str, ...] = (REGION_LOCAL, REGION_US, REGION_EU)
    self_hosted_only: bool = False
    redact_pii: bool = True
    zero_retention: bool = True

    def allows(self, region: str) -> bool:
        if self.self_hosted_only and region != REGION_LOCAL:
            return False
        return region in self.allowed_regions

    @property
    def allows_all_regions(self) -> bool:
        return set(self.allowed_regions) >= set(ALL_REGIONS)

    @classmethod
    def permissive(cls) -> "DataPolicy":
        return cls(allowed_regions=tuple(ALL_REGIONS))


DEFAULT_POLICY = DataPolicy()

SELF_HOSTED_PROVIDERS = ("ollama", "vllm", "lmstudio")


# ── PII redaction ─────────────────────────────────────────────────────────

#: (label, pattern) pairs. Order matters: the most specific first, so a
#: card number is not first eaten by the generic "long digits" rule.
_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")),
    ("card", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("national_id", re.compile(
        r"\b(?:\d{3}-\d{2}-\d{4}|\d{9,12}|[A-Z]{2}\d{6,9})\b")),
    ("passport", re.compile(
        r"(?i)\bpassport\s*(?:no\.?|number|#)?\s*[:#-]?\s*[A-Z0-9]{6,12}\b")),
    ("phone", re.compile(
        r"(?<![\w])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{1,4}\)[\s.-]?)?"
        r"\d{2,5}(?:[\s.-]\d{2,6}){1,3}(?!\d)")),
    ("ipv4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
]


_DATE_LIKE = re.compile(
    r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$|^\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}$")


def _is_luhn_valid(digits: str) -> bool:
    """Card numbers are only redacted when the checksum agrees, so that
    ordinary long identifiers are not mangled."""
    numbers = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(numbers) <= 19:
        return False
    checksum, parity = 0, len(numbers) % 2
    for index, digit in enumerate(numbers):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


@dataclass(frozen=True)
class Redaction:
    label: str
    count: int

    def as_dict(self) -> dict:
        return {"label": self.label, "count": self.count}


@dataclass
class RedactionResult:
    text: str
    findings: list[Redaction] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(f.count for f in self.findings)

    @property
    def labels(self) -> list[str]:
        return [f.label for f in self.findings]

    def as_dict(self) -> dict:
        return {
            "redactions": [f.as_dict() for f in self.findings],
            "total": self.total,
            "labels": self.labels,
        }


def redact_pii(text: str) -> RedactionResult:
    """Replace PII in ``text`` with stable ``[label]`` placeholders.

    The placeholder is stable so the model can still reason about the
    structure ("[email] reported a fault on [phone]") without ever seeing
    the value.
    """
    if not text:
        return RedactionResult(text=text)
    findings: dict[str, int] = {}
    result = text
    for label, pattern in _PII_PATTERNS:
        def _replace(match: re.Match) -> str:
            matched = match.group(0)
            if label == "card" and not _is_luhn_valid(matched):
                return matched
            if label == "phone":
                # A date is not a phone number, and a sortie log is full
                # of dates — redacting them would destroy the answer.
                if _DATE_LIKE.match(matched.strip()):
                    return matched
                if not 7 <= len(re.sub(r"\D", "", matched)) <= 15:
                    return matched
            if label == "national_id" and matched.isalpha():
                return matched
            findings[label] = findings.get(label, 0) + 1
            return f"[{label}]"

        result = pattern.sub(_replace, result)
    return RedactionResult(
        text=result,
        findings=[Redaction(label, n) for label, n in sorted(findings.items())],
    )


# ── Zero retention ────────────────────────────────────────────────────────

ZERO_RETENTION_HEADER = "X-AviatoLMS-Zero-Retention"


def zero_retention_extras() -> dict:
    """Body/header extras that ask the provider not to retain anything."""
    return {"body": {"store": False}, "headers": {ZERO_RETENTION_HEADER: "1"}}


# ── Preflight ─────────────────────────────────────────────────────────────


@dataclass
class PreparedCall:
    """What actually gets sent once the hardening has run."""

    prompt: str
    input_content: str
    provider: str
    model: str
    region: str
    self_hosted: bool
    zero_retention: bool
    redaction: RedactionResult
    extras: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "region": self.region,
            "self_hosted": self.self_hosted,
            "zero_retention": self.zero_retention,
            "redaction": self.redaction.as_dict(),
        }


def assert_region_allowed(provider: str, policy: Optional[DataPolicy] = None) -> str:
    """Return the provider's region, or raise :class:`RegionRefusal`."""
    policy = policy or DEFAULT_POLICY
    region = PROVIDER_REGIONS.get(provider)
    if region is None:
        # An unknown provider cannot be pinned, so it is only trusted when
        # the tenant explicitly allows every region.
        if not policy.allows_all_regions:
            raise RegionRefusal(provider, "unknown", policy.allowed_regions)
        return REGION_LOCAL
    if not policy.allows(region):
        raise RegionRefusal(provider, region, policy.allowed_regions)
    return region


def prepare_call(
    *,
    provider: str,
    model: str,
    prompt: str,
    input_content: str,
    policy: Optional[DataPolicy] = None,
) -> PreparedCall:
    """Run region pinning + PII redaction + zero-retention before a call."""
    policy = policy or DEFAULT_POLICY
    region = assert_region_allowed(provider, policy)

    redaction = RedactionResult(text="")
    if policy.redact_pii:
        prompt_result = redact_pii(prompt or "")
        content_result = redact_pii(input_content or "")
        redaction = RedactionResult(
            text="",
            findings=sorted(
                prompt_result.findings + content_result.findings,
                key=lambda f: f.label,
            ),
        )
        prompt, input_content = prompt_result.text, content_result.text
    else:
        redaction = RedactionResult(text="", findings=[])

    extras = zero_retention_extras() if policy.zero_retention else {}
    return PreparedCall(
        prompt=prompt,
        input_content=input_content,
        provider=provider,
        model=model,
        region=region,
        self_hosted=provider in SELF_HOSTED_PROVIDERS,
        zero_retention=policy.zero_retention,
        redaction=redaction,
        extras=extras,
    )