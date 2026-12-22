"""
Services for the standards app (Phase 4 Sprint 20).

The seam that matters here is :func:`commit_runtime`. Everything a learner does
is held in :class:`~standards.models.ScormRuntime` while the session is open —
that is where ``suspend_data`` lives, so a dropped connection loses nothing. But
``academic.SCORMPackage``/``academic.SCORMAttempt`` are what the gradebook
rollup, the offering rollup and the admin UI already read, and those tables have
their own one-row-per-student shape that predates this sprint.

So Commit **writes through**: the runtime is the detail, the existing attempt is
the summary, and the summary is refreshed from the latest attempt on every
commit. Moving the tables was rejected deliberately — they carry data, they are
referenced from a rollup that shipped in an earlier sprint, and nothing about
this sprint's requirements needed them moved.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from standards import aicc as aicc_mod
from standards import cmi, scorm_api
from standards.models import AiccAttempt, ScormRuntime

#: Completion/success values that map onto ``SCORMAttempt``'s narrower choices.
_TO_COMPLETION = {
    "completed": "completed",
    "passed": "completed",
    "incomplete": "incomplete",
    "not attempted": "unknown",
    "unknown": "unknown",
    "browsed": "incomplete",
}
_TO_SUCCESS = {
    "passed": "passed",
    "failed": "failed",
    "unknown": "unknown",
    "not attempted": "unknown",
    "completed": "unknown",
    "incomplete": "unknown",
    "browsed": "unknown",
}


@transaction.atomic
def commit_runtime(runtime: ScormRuntime) -> ScormRuntime:
    """
    ``Commit``: fold the session's elapsed time into ``total_time`` and refresh
    the ``SCORMAttempt`` summary every other part of the platform reads.

    ``total_time`` is *accumulated*, not assigned. Content reports the time for
    the current session, and a learner who takes three sittings must end up with
    all three — the field means "total time in this attempt", which is what
    makes a completion-time estimate meaningful.
    """
    session_seconds = max(0, int(runtime.session_seconds or 0))
    if session_seconds:
        already = scorm_api.parse_duration(runtime.total_time or "PT0S")
        runtime.total_time = scorm_api.format_duration(already + session_seconds)
        runtime.session_seconds = 0

    runtime.committed_at = _now()
    runtime.save(update_fields=["total_time", "session_seconds", "committed_at",
                                "updated_at"])
    _write_through(runtime)
    return runtime


def _now():
    from django.utils import timezone
    return timezone.now()


def _write_through(runtime: ScormRuntime) -> None:
    """
    Refresh ``academic.SCORMAttempt`` for this (package, student) from its
    attempts.

    **Best attempt, not latest.** A learner who reattempts and does worse should
    not lose a recorded pass — this table is what the gradebook rollup and the
    instructor's report read, and "latest" would let a single bad sitting erase
    a good one. Best is defined in :func:`_attempt_rank`: a pass beats a fail,
    then the higher normalised score, then the later attempt as a tiebreak so
    equal-scoring passes resolve to the most recent one.
    """
    from academic.models.integrations import SCORMAttempt

    best = _best_attempt(runtime)
    if best is None:
        best = runtime

    attempt, _ = SCORMAttempt.objects.update_or_create(
        package=runtime.package, student=runtime.student,
        defaults={
            "completion_status": _TO_COMPLETION.get(
                best.completion_status, "unknown"),
            "success_status": _TO_SUCCESS.get(best.success_status, "unknown"),
            "score_raw": _normalise_score(best),
            "session_seconds": scorm_api.parse_duration(best.total_time or "PT0S"),
        },
    )
    _sync_gradebook(attempt)


def _best_attempt(runtime: ScormRuntime) -> ScormRuntime | None:
    attempts = list(
        ScormRuntime.objects.filter(package=runtime.package, student=runtime.student)
    )
    if not attempts:
        return None
    return max(attempts, key=_attempt_rank)


def _attempt_rank(runtime: ScormRuntime) -> tuple:
    """
    Sort key for "which attempt counts".

    ``(passed, normalised score, attempt_number)`` — pass first, then score,
    then recency. Recency comes **last** so it only ever breaks a genuine tie
    rather than quietly outranking a better result.
    """
    passed = 1 if runtime.success_status == "passed" else 0
    score = _normalise_score(runtime)
    return (
        passed,
        score if score is not None else Decimal("-1"),
        runtime.attempt_number,
    )


def _normalise_score(runtime: ScormRuntime) -> Decimal | None:
    """
    The learner's score on 0–100, because ``SCORMAttempt.score_raw`` is
    documented as normalised.

    SCORM's own ``score.min``/``score.max`` are declared by the content, so a
    module scoring 0–10 must become 0–100 here or it lands in the gradebook as
    a 7% after a perfect run. No min/max means the raw value is already on a
    0–100 scale by SCORM's own convention.
    """
    if runtime.score_raw is None:
        return None
    low = runtime.score_min if runtime.score_min is not None else Decimal(0)
    high = runtime.score_max if runtime.score_max is not None else Decimal(100)
    span = high - low
    if span == 0:
        return None
    scaled = (runtime.score_raw - low) * Decimal(100) / span
    return max(Decimal(0), min(Decimal(100), scaled)).quantize(Decimal("0.01"))


def open_scorm_session(*, package, student, version=None) -> ScormRuntime:
    return scorm_api.open_runtime(package=package, student=student, version=version)


# ── AICC ────────────────────────────────────────────────────────────────────

@transaction.atomic
def open_aicc_attempt(*, package, student) -> AiccAttempt:
    """AICC has no ``entry``/``resume`` handshake — the status string carries it."""
    existing = (
        AiccAttempt.objects.filter(package=package, student=student)
        .order_by("-attempt_number").first()
    )
    if existing is not None and not _aicc_finished(existing):
        return existing
    number = (existing.attempt_number + 1) if existing is not None else 1
    return AiccAttempt.objects.create(
        package=package, student=student, attempt_number=number,
    )


def _aicc_finished(attempt: AiccAttempt) -> bool:
    """
    Is this attempt closed?

    **Not** "does the status contain L". ``L`` means the learner saved a
    bookmark to return to — that is the definition of an attempt still being
    open, and treating it as finished closes the attempt at the exact moment
    suspend/resume becomes necessary.

    What closes an attempt is the LMS's own ``exit_lesson``: ``normal``,
    ``time-out`` and ``logout`` all mean the session is over, while ``suspend``
    and the empty string mean it can be picked back up.
    """
    return (attempt.exit_lesson or "") in ("normal", "time-out", "logout")


def set_aicc_value(*, attempt: AiccAttempt, key: str, value: str) -> str:
    """
    ``SetValue`` for the AICC data model.

    AICC's own error codes are not SCORM's, so a caller cannot share a handler
    between the two: 101 is "invalid argument" in both, but 401 in SCORM does
    not exist in AICC. The mapping is explicit in :mod:`standards.aicc` rather
    than shared.
    """
    handler = aicc_mod.SETS.get(key)
    if handler is None:
        attempt.last_error = aicc_mod.ERR_INVALID_ARGUMENT
        attempt.save(update_fields=["last_error"])
        return ""
    try:
        handler(attempt, value)
    except aicc_mod.AiccVocabularyError:
        attempt.last_error = aicc_mod.ERR_INVALID_SET
        attempt.save(update_fields=["last_error"])
        return ""
    except ValidationError:
        attempt.last_error = aicc_mod.ERR_INVALID_ARGUMENT
        attempt.save(update_fields=["last_error"])
        return ""
    attempt.last_error = aicc_mod.ERR_GENERAL
    attempt.save()
    return "true"


def get_aicc_value(*, attempt: AiccAttempt, key: str) -> str:
    getter = aicc_mod.GETS.get(key)
    if getter is None:
        attempt.last_error = aicc_mod.ERR_INVALID_ARGUMENT
        attempt.save(update_fields=["last_error"])
        return ""
    attempt.last_error = aicc_mod.ERR_GENERAL
    attempt.save(update_fields=["last_error"])
    return getter(attempt)


@transaction.atomic
def commit_aicc(attempt: AiccAttempt) -> AiccAttempt:
    """
    ``Commit`` for AICC, which also writes through to ``SCORMAttempt``.

    The legacy CBT content reports to instructors through the same rollup as
    SCORM content, and splitting them would mean a second report to build and
    maintain for the same question.
    """
    from academic.models.integrations import SCORMAttempt
    from standards import scorm_api

    elapsed = attempt.session_seconds or 0
    if elapsed:
        already = scorm_api.parse_duration(attempt.total_time or "PT0S")
        attempt.total_time = scorm_api.format_duration(already + elapsed)
        attempt.session_seconds = 0
    attempt.committed_at = _now()
    attempt.save(update_fields=["total_time", "session_seconds", "committed_at",
                                "updated_at"])

    status = (attempt.lesson_status or "").upper()
    summary, _ = SCORMAttempt.objects.update_or_create(
        package=attempt.package, student=attempt.student,
        defaults={
            "completion_status": {
                "P": "completed", "F": "completed", "C": "completed",
                "I": "incomplete", "B": "incomplete",
            }.get(next((c for c in status if c in "PCFIB"), ""), "unknown"),
            "success_status": "passed" if "P" in status
            else ("failed" if "F" in status else "unknown"),
            "score_raw": attempt.score_raw,
            "session_seconds": scorm_api.parse_duration(attempt.total_time or "PT0S"),
        },
    )
    _sync_gradebook(summary)
    return attempt


def aicc_to_scorm_status(attempt: AiccAttempt) -> str:
    """
    The C/L/R string as an SCORM completion status, for display only.

    Not lossless in reverse: AICC's ``L`` (location) has no completion meaning,
    so this reports completion, not the raw status. Anything that needs the raw
    value must read ``lesson_status``.
    """
    status = (attempt.lesson_status or "").upper()
    if "P" in status:
        return "passed"
    if "F" in status:
        return "failed"
    if "C" in status:
        return "completed"
    if "I" in status:
        return "incomplete"
    if "B" in status:
        return "incomplete"
    return "not attempted"


def active_offerings_for(student) -> list:
    """
    Offering ids whose packages this student may launch.

    Membership is ``("active", "completed")`` for the same reason the calendar
    and the tutor use that pair: a learner returning to a finished course still
    needs its e-learning, and filtering on ``active`` alone would lock every
    module on the way out.
    """
    from academic.models.enrollment import Enrollment

    return list(
        Enrollment.objects.filter(
            student=student, status__in=("active", "completed"),
        ).values_list("course_offering_id", flat=True)
    )

def _sync_gradebook(attempt) -> None:
    """C6: the committed (best-attempt) score becomes a gradebook entry.

    Imported lazily: academic.services.scorm_gradebook_service is the
    gradebook side of the seam and standards must not import it at
    module load (academic imports standards-adjacent services too).
    """
    from academic.services.scorm_gradebook_service import (
        sync_attempt_to_gradebook,
    )

    sync_attempt_to_gradebook(attempt)
