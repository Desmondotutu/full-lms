"""
Originality-check service — provider-agnostic similarity interface
(Blackboard parity row #34, SafeAssign-style).

Integrations implement OriginalityProvider and register an instance in
PROVIDERS. The built-in provider performs a conservative internal
comparison against previously submitted text for the same assessment;
external services (Turnitin, SafeAssign-compatible endpoints) plug in
the same interface without touching the API layer.
"""
from abc import ABC, abstractmethod
from decimal import Decimal
from difflib import SequenceMatcher


class OriginalityProvider(ABC):
    """Interface for an originality-checking integration."""

    key: str = "abstract"

    @abstractmethod
    def submit(self, *, attempt, text: str) -> "OriginalityReport":
        """Start a check for the attempt; returns a pending/complete report."""

    @abstractmethod
    def poll(self, report: "OriginalityReport") -> "OriginalityReport":
        """Refresh a pending report's status/score from the provider."""


class InternalOriginalityProvider(OriginalityProvider):
    """
    Conservative internal check: compares the submission text against
    other submitted attempts' saved answer text for the same assessment
    and reports the best match ratio. Runs synchronously (status=complete).
    """

    key = "internal"

    def submit(self, *, attempt, text: str) -> "OriginalityReport":
        from academic.models import OriginalityReport

        report = OriginalityReport.objects.create(
            attempt=attempt, provider=self.key, status="processing",
        )
        return self._evaluate(report, attempt, text)

    def poll(self, report):
        return report  # internal checks complete synchronously

    def _evaluate(self, report, attempt, text) -> "OriginalityReport":
        from django.utils import timezone
        from assessment.models import AttemptAnswer

        norm = " ".join((text or "").lower().split())
        best = Decimal("0")
        matches = []
        if norm:
            others = (
                AttemptAnswer.objects.filter(
                    attempt__assessment=attempt.assessment,
                    attempt__status="submitted",
                )
                .exclude(attempt_id=attempt.id)
                .select_related("attempt__student")
                .order_by("-attempt_id")
                .values("attempt_id", "answer_data")[:200]
            )
            for row in others:
                other_text = self._extract_text(row["answer_data"])
                other_norm = " ".join((other_text or "").lower().split())
                if len(other_norm) < 40 or len(norm) < 40:
                    continue  # too short to compare meaningfully
                ratio = SequenceMatcher(None, norm, other_norm).ratio()
                if ratio > float(best):
                    best = Decimal(str(round(ratio * 100, 2)))
                    matches.append({
                        "attempt_id": row["attempt_id"],
                        "similarity": float(best),
                    })

        report.status = "complete"
        report.similarity_score = best
        report.matches = matches[:5]
        report.checked_at = timezone.now()
        report.save()
        return report

    @staticmethod
    def _extract_text(answer_data) -> str:
        if isinstance(answer_data, dict):
            for key in ("text", "body", "answer", "value", "content"):
                value = answer_data.get(key)
                if isinstance(value, str) and value.strip():
                    return value
            return " ".join(
                str(v) for v in answer_data.values() if isinstance(v, str)
            )
        if isinstance(answer_data, str):
            return answer_data
        return ""


PROVIDERS: dict[str, OriginalityProvider] = {
    InternalOriginalityProvider.key: InternalOriginalityProvider(),
}


def get_provider(name: str = "internal") -> OriginalityProvider:
    return PROVIDERS.get(name) or PROVIDERS["internal"]


def check_attempt(attempt, provider_name: str = "internal"):
    """
    Run an originality check over the attempt's free-text answers.
    Returns the persisted OriginalityReport.
    """
    from assessment.models import AttemptAnswer

    answers = AttemptAnswer.objects.filter(attempt=attempt)
    text = "\n".join(
        piece
        for ans in answers
        if (piece := InternalOriginalityProvider._extract_text(ans.answer_data))
    )
    provider = get_provider(provider_name)
    report = provider.submit(attempt=attempt, text=text)
    provider.poll(report)
    return report
