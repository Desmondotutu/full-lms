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

    def submit_submission(self, *, submission, text: str) -> "OriginalityReport":
        """Assignment-submission counterpart of :meth:`submit` (P0c)."""
        from academic.models import OriginalityReport

        report = OriginalityReport.objects.create(
            assignment_submission=submission, provider=self.key,
            status="processing",
        )
        return self._evaluate_submission(report, submission, text)

    def poll(self, report):
        return report  # internal checks complete synchronously

    @staticmethod
    def _normalise(text) -> str:
        return " ".join((text or "").lower().split())

    @classmethod
    def _compare(cls, norm, candidates):
        """
        Compare normalised ``norm`` against ``(source, other_text)`` pairs,
        where ``source`` is the match dict identifying the other work
        (e.g. ``{"attempt_id": …}`` / ``{"submission_id": …}``).

        Returns ``(best_percent, matches)`` — matches carry the source
        keys plus ``similarity`` (percent) and ``passage`` (the longest
        verbatim run shared with that source), best first, top 5.
        """
        best = Decimal("0")
        matches = []
        if len(norm) < 40:
            return best, matches  # too short to compare meaningfully
        for source, other_text in candidates:
            other_norm = cls._normalise(other_text)
            if len(other_norm) < 40:
                continue
            matcher = SequenceMatcher(None, norm, other_norm)
            similarity = round(matcher.ratio() * 100, 2)
            if similarity <= 0:
                continue
            if Decimal(str(similarity)) > best:
                best = Decimal(str(similarity))
            block = matcher.find_longest_match(0, len(norm), 0, len(other_norm))
            passage = norm[block.a:block.a + block.size].strip()
            matches.append({
                **source,
                "similarity": similarity,
                "passage": passage[:300],
            })
        matches.sort(key=lambda m: m["similarity"], reverse=True)
        return best, matches[:5]

    @staticmethod
    def _finish(report, best, matches) -> "OriginalityReport":
        from django.utils import timezone

        report.status = "complete"
        report.similarity_score = best
        report.matches = matches
        report.checked_at = timezone.now()
        report.save()
        return report

    def _evaluate(self, report, attempt, text) -> "OriginalityReport":
        from assessment.models import AttemptAnswer

        norm = self._normalise(text)
        others = (
            AttemptAnswer.objects.filter(
                attempt__assessment=attempt.assessment,
                attempt__status="submitted",
            )
            .exclude(attempt_id=attempt.id)
            .order_by("-attempt_id")
            .values("attempt_id", "answer_data")[:200]
        )
        # One candidate per peer attempt (its answers joined), so a peer
        # cannot appear several times in the match list.
        by_attempt: dict[int, list[str]] = {}
        for row in others:
            piece = self._extract_text(row["answer_data"])
            if piece:
                by_attempt.setdefault(row["attempt_id"], []).append(piece)
        best, matches = self._compare(norm, (
            ({"attempt_id": attempt_id}, "\n".join(pieces))
            for attempt_id, pieces in by_attempt.items()
        ))
        return self._finish(report, best, matches)

    def _evaluate_submission(self, report, submission, text):
        from academic.models import AssignmentSubmission

        norm = self._normalise(text)
        others = (
            AssignmentSubmission.objects.filter(
                assignment_id=submission.assignment_id,
                status="submitted",
                is_latest=True,
            )
            .exclude(pk=submission.pk)
            # A student's own earlier attempt is not plagiarism.
            .exclude(student_id=submission.student_id)
            .prefetch_related("attachments")
            .order_by("-id")[:200]
        )
        best, matches = self._compare(norm, (
            (
                {"submission_id": other.id, "student_id": other.student_id},
                submission_text(other),
            )
            for other in others
        ))
        return self._finish(report, best, matches)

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


class TurnitinOriginalityProvider(OriginalityProvider):
    """
    Resolves the Turnitin adapter *per call* rather than holding one instance.

    Two things forced this shape.

    First, authorisation is per tenant and lives in the database, so an instance
    built at import time can only ever carry a stale answer. Registering
    ``TurnitinAdapter(authorised=False)`` once would have made Turnitin refuse
    forever, even for a tenant that completed the grant — the one thing the
    connector row exists to allow.

    Second, ``get_provider`` falls back to the internal provider for an unknown
    name. That fallback is deliberate for typos, and dangerous here: a caller
    asking for Turnitin who got the internal heuristic would see a plausible
    similarity number that came from a different algorithm entirely, with
    nothing on the page saying so. This provider therefore **raises** rather
    than being silent, and the request fails loudly instead.
    """

    key = "turnitin"

    def _adapter(self):
        from standards.models import ToolConnector
        from standards.tool_adapters import TurnitinAdapter

        connector = ToolConnector.objects.filter(
            provider_key=self.key).first()
        return TurnitinAdapter(authorised=bool(connector and connector.is_authorised))

    def submit(self, *, attempt, text: str) -> "OriginalityReport":
        return self._adapter().submit(attempt=attempt, text=text)

    def poll(self, report) -> "OriginalityReport":
        return self._adapter().poll(report)


PROVIDERS: dict[str, OriginalityProvider] = {
    InternalOriginalityProvider.key: InternalOriginalityProvider(),
    # Phase 4 Sprint 20: Turnitin plugs into the Sprint 1 interface rather than
    # a second one, so the originality API and the gradebook do not learn that
    # Turnitin exists.
    TurnitinOriginalityProvider.key: TurnitinOriginalityProvider(),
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


#: Plain-text attachment types whose bytes are trivially readable.
_TEXT_ATTACHMENT_SUFFIXES = (".txt", ".md", ".text")
_MAX_ATTACHMENT_BYTES = 200_000


def _attachment_text(attachment) -> str:
    """Text of a plain-text submission attachment, else "".

    Only text/* (or .txt/.md) files are read — docx/pdf extraction is
    deliberately out of scope, so those attachments contribute nothing
    to the comparison.
    """
    name = (attachment.original_name or "").lower()
    content_type = (attachment.content_type or "").lower()
    if not (content_type.startswith("text/")
            or name.endswith(_TEXT_ATTACHMENT_SUFFIXES)):
        return ""
    try:
        with attachment.file.open("rb") as fh:
            raw = fh.read(_MAX_ATTACHMENT_BYTES)
    except Exception:
        return ""
    return raw.decode("utf-8", errors="ignore")


def submission_text(submission) -> str:
    """Checkable text of an assignment submission: ``text_content`` plus
    any plain-text attachments (see :func:`_attachment_text`)."""
    pieces = [submission.text_content or ""]
    pieces.extend(
        piece
        for attachment in submission.attachments.all()
        if attachment.kind == "submission"
        and (piece := _attachment_text(attachment))
    )
    return "\n".join(piece for piece in pieces if piece.strip())


def check_assignment_submission(submission, provider_name: str = "internal"):
    """
    Run an originality check over an assignment submission (P0c),
    comparing it against other students' latest submitted work for the
    same assignment. Returns the persisted OriginalityReport.

    Only the internal provider supports submissions so far; asking for
    another provider fails loudly rather than silently running the
    internal heuristic under that provider's name.
    """
    from django.core.exceptions import ValidationError

    if provider_name != InternalOriginalityProvider.key:
        raise ValidationError(
            f"Provider '{provider_name}' does not support assignment "
            "submissions yet."
        )
    provider = InternalOriginalityProvider()
    return provider.submit_submission(
        submission=submission, text=submission_text(submission),
    )
