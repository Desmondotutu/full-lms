"""
Immutable AI invocation log (Phase 2 Sprint 12 §3.8, A16).

Every AI call — successful, failed or refused by policy — appends one row
to `AIInvocationLog`. The row chains its own SHA-256 onto the previous
row's hash, so the history is verifiable: `verify_chain()` re-hashes the
whole log and reports the first row that no longer matches.

Only hashes and counts are stored. The prompt and the response never are.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import AIInvocationLog

#: Columns of the exported report, in order (A16 "exportable reports").
EXPORT_COLUMNS = [
    "created_at",
    "actor",
    "feature",
    "provider",
    "model",
    "region",
    "self_hosted",
    "zero_retention",
    "status",
    "input_tokens",
    "output_tokens",
    "latency_ms",
    "cost",
    "redactions",
    "prompt_hash",
    "input_hash",
    "output_hash",
    "entry_hash",
]


@transaction.atomic
def record_invocation(
    *,
    actor=None,
    institution=None,
    feature: str = "",
    provider: str,
    model: str,
    region: str = "local",
    self_hosted: bool = False,
    zero_retention: bool = True,
    redactions: dict | None = None,
    prompt_hash: str = "",
    input_hash: str = "",
    output_hash: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
    cost=Decimal("0"),
    status: str = "completed",
    request_id: str = "",
    error: str = "",
) -> AIInvocationLog:
    """Append one hash-chained row. Never updates an existing one."""
    return AIInvocationLog.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        institution=institution if getattr(institution, "pk", None) else None,
        feature=feature or "",
        provider=provider,
        model=model,
        region=region,
        self_hosted=bool(self_hosted),
        zero_retention=bool(zero_retention),
        redactions=redactions or {},
        prompt_hash=prompt_hash or "",
        input_hash=input_hash or "",
        output_hash=output_hash or "",
        input_tokens=input_tokens or 0,
        output_tokens=output_tokens or 0,
        latency_ms=latency_ms or 0,
        cost=cost or Decimal("0"),
        status=status,
        provider_request_id=request_id or "",
        error=error or "",
    )


def _redaction_counts(row) -> dict:
    """{label: count} from a stored redaction payload."""
    payload = row.redactions or {}
    return {
        item.get("label", "?"): int(item.get("count", 0))
        for item in payload.get("redactions", []) or []
    }


def verify_chain(rows: Iterable[AIInvocationLog] | None = None) -> dict:
    """Re-hash the log and report the first break, if any.

    Returns ``{"valid": bool, "checked": int, "broken_at": id|None,
    "reason": str}``. An empty log is valid.
    """
    # The chain is only meaningful in write order: the queryset's default
    # ordering is newest-first for display, so sort by id here.
    ordered = sorted(
        rows if rows is not None else AIInvocationLog.objects.all(),
        key=lambda row: row.id,
    )
    previous = ""
    for row in ordered:
        if (row.previous_hash or "") != previous:
            return {
                "valid": False,
                "checked": len(ordered),
                "broken_at": row.id,
                "reason": "previous_hash does not match the preceding entry",
            }
        if row.compute_hash() != row.entry_hash:
            return {
                "valid": False,
                "checked": len(ordered),
                "broken_at": row.id,
                "reason": "entry_hash does not match the row contents",
            }
        previous = row.entry_hash
    return {"valid": True, "checked": len(ordered), "broken_at": None, "reason": ""}


def report(rows: Iterable[AIInvocationLog] | None = None) -> dict:
    """Summary an auditor asks for: volume, spend, residency, redactions."""
    rows = list(rows if rows is not None else AIInvocationLog.objects.select_related("actor").all())
    by_provider: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_region: dict[str, int] = {}
    redactions: dict[str, int] = {}
    input_tokens = output_tokens = 0
    cost = Decimal("0")
    latency_total = 0

    for row in rows:
        by_provider[f"{row.provider}/{row.model}"] = (
            by_provider.get(f"{row.provider}/{row.model}", 0) + 1
        )
        by_status[row.status] = by_status.get(row.status, 0) + 1
        by_region[row.region] = by_region.get(row.region, 0) + 1
        for label, count in _redaction_counts(row).items():
            redactions[label] = redactions.get(label, 0) + count
        input_tokens += row.input_tokens
        output_tokens += row.output_tokens
        cost += row.cost or Decimal("0")
        latency_total += row.latency_ms

    return {
        "generated_at": timezone.now(),
        "total": len(rows),
        "by_provider": by_provider,
        "by_status": by_status,
        "by_region": by_region,
        "redactions": redactions,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": str(cost),
        "average_latency_ms": int(latency_total / len(rows)) if rows else 0,
        "self_hosted_share": (
            round(100 * sum(1 for r in rows if r.self_hosted) / len(rows), 1) if rows else 0.0
        ),
        "chain": verify_chain(rows),
    }


def export_csv(rows: Iterable[AIInvocationLog] | None = None) -> str:
    """CSV of the log for an external auditor (A16)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_COLUMNS)
    for row in rows if rows is not None else AIInvocationLog.objects.select_related("actor"):
        writer.writerow(
            [
                row.created_at.isoformat() if row.created_at else "",
                row.actor.email if row.actor_id else "",
                row.feature,
                row.provider,
                row.model,
                row.region,
                "yes" if row.self_hosted else "no",
                "yes" if row.zero_retention else "no",
                row.status,
                row.input_tokens,
                row.output_tokens,
                row.latency_ms,
                row.cost,
                ";".join(f"{label}x{count}" for label, count in _redaction_counts(row).items()),
                row.prompt_hash[:16],
                row.input_hash[:16],
                row.output_hash[:16],
                row.entry_hash[:16],
            ]
        )
    return buffer.getvalue()
