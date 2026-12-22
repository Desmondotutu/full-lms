"""
Per-assessment result report — print/export scope matrix §5.1
(docs/lms-upgrade/Unified_System_Upgrade.md, PART V "Transcript &
Attendance Printing/Export").

Implements the matrix row:

    Per-Assessment Result | Student, Instructor, Administrator
                          | PDF, JSON
                          | Assessment name, score, rubric breakdown,
                            feedback, attempt history

Two scopes share one document (`aviatolms-assessment-result/1`):

  * ``scope="self"``  — a student's own result.
  * ``scope="staff"`` — an official reading a student's result.

Results visibility
------------------
A student may only see a *scored* result once it is released, so for
self scope this honours ``exception_service.results_visible_to``
(per-student show/hide exception beats ``assessment.show_results_after``)
and raises ``ResultNotReleased`` when the document cannot be produced.
Staff scope is never gated — the official marked the work.

Answer-key redaction
--------------------
This document is built from an explicit whitelist of non-sensitive
fields. It never serialises:

  * ``QuestionVersion.content`` option ``is_correct`` flags,
    ``acceptable_answers``, ``suggested_answer`` or ``explanation``
    (the answer key lives *inside* the same JSON blob as the stem, so
    the field is projected per-key rather than copied);
  * ``ObjectiveAnswerKey`` (correct answer, partial-credit rules,
    explanation) — not referenced here at all.

``Assessment.show_correct_answers`` exists on the model but is not yet
enforced anywhere in the platform (no view consults it), so this
service deliberately does not start disclosing keys on its own:
silently becoming the first thing that honours that flag would make
it look like keys had always been exposed. When key disclosure is
implemented it should be one shared helper that both this document and
the existing results payloads consult. Until then the stem the student
already saw during the attempt is the only question content disclosed.

Per-answer scores
-----------------
Only subjective answers carry a per-answer score in this platform
(``ManualMarking.score``); objective scoring writes the attempt total
and keeps no per-answer row. Rather than invent a number, a question
with no marking reports ``marked: false`` and contributes to
``unmarked_objective_questions``, so the reader can see the total is
authoritative while the per-question detail is partial.
"""
from __future__ import annotations

from django.utils import timezone

from assessment.models import (
    AssessmentAttempt,
    ManualMarking,
    Rubric,
    RubricCriterion,
)
from assessment.services.exception_service import results_visible_to

DOCUMENT_FORMAT = "aviatolms-assessment-result/1"

#: Keys inside QuestionVersion.content that are safe to show the
#: student who already saw them mid-attempt. Everything else in that
#: blob (is_correct, acceptable_answers, suggested_answer, explanation,
#: pairs, correct_position) is scoring material and stays out.
#: ``stem_with_blanks`` is the fill_blank prompt with the answers
#: removed (``{{0}}`` placeholders), so it is presentation, not key.
_STEM_KEYS = ("stem", "prompt", "passage", "stem_with_blanks")


class ResultNotReleased(Exception):
    """Raised when a student asks for a result that is not released."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _stem(content) -> str:
    """First present stem-ish key from a question content blob."""
    if not isinstance(content, dict):
        return ""
    for key in _STEM_KEYS:
        value = content.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _criterion_names(rubric_id: int) -> dict:
    """str(criterion_id) → {name, max_score} for one rubric.

    Keys are stringified deliberately: ``rubric_scores`` arrives from a
    JSONField, and JSON object keys are **always strings** — an int-keyed
    map would silently miss every criterion and fall back to labelling
    them by raw id (which the tests caught).
    """
    return {
        str(c.id): {"name": c.name, "max_score": c.max_score}
        for c in RubricCriterion.objects.filter(rubric_id=rubric_id)
    }


def _rubric_for_answer(answer, assessment) -> Rubric | None:
    """The rubric that scored this answer.

    Rubrics attach to a question version or (when shared across an
    assessment) to the assessment itself; prefer the specific one.
    """
    rubric = (
        Rubric.objects.filter(
            question_version_id=answer.question_version_id,
            is_active=True,
        ).first()
        if answer.question_version_id else None
    )
    if rubric is None:
        rubric = Rubric.objects.filter(
            assessment=assessment, is_active=True).first()
    return rubric


def _breakdown_for(marking, criterion_map: dict) -> list[dict]:
    """Turn one marking's {criterion_id: score} into named rows.

    An id with no matching criterion is still reported (labelled by
    id) rather than dropped — a stale id means the rubric changed
    under the marking, which is information, not noise.
    """
    scores = marking.rubric_scores or {}
    if not isinstance(scores, dict):
        return []
    rows = []
    for criterion_id, score in scores.items():
        meta = criterion_map.get(str(criterion_id)) or {}
        try:
            earned = float(score)
        except (TypeError, ValueError):
            continue
        max_score = meta.get("max_score")
        rows.append({
            "criterion": meta.get("name") or f"criterion {criterion_id}",
            "earned": round(earned, 2),
            "max": round(float(max_score), 2) if max_score is not None else None,
        })
    return sorted(rows, key=lambda r: r["criterion"])


def _markings_for_attempt(attempt):
    """(primary, secondary) markings keyed by answer id, one attempt.

    A double-marked answer keeps both rows: the secondary is reported
    alongside the primary so a discrepancy is visible rather than
    silently averaged away.
    """
    markings = (
        ManualMarking.objects
        .filter(attempt_answer__attempt=attempt)
        .select_related("marker", "attempt_answer")
        .order_by("attempt_answer_id", "is_secondary", "-created_at")
    )
    primary, secondary = {}, {}
    for marking in markings:
        target = secondary if marking.is_secondary else primary
        target.setdefault(marking.attempt_answer_id, marking)
    return primary, secondary


def _question_rows(attempt, assessment, primary, secondary) -> list[dict]:
    """Per-question result detail — score, feedback, rubric breakdown."""
    rows = []
    answers = (
        attempt.answers
        .select_related("question_version", "question_version__question")
        .order_by("section_order", "question_order", "id")
    )
    rubric_cache: dict[int, dict] = {}

    for answer in answers:
        marking = primary.get(answer.id)
        second = secondary.get(answer.id)
        version = answer.question_version
        question = version.question if version else None

        row = {
            "answer_id": answer.id,
            "section_order": answer.section_order,
            "order": answer.question_order,
            "title": question.title if question else "(question retired)",
            "stem": _stem(version.content) if version else "",
            "question_type": question.question_type if question else "",
            "points_available": str(version.points) if version else None,
            "status": answer.status,
            "time_spent_seconds": answer.time_spent_seconds,
            "marked": marking is not None,
            "auto_graded": False,
            # P1 (E20): under parallel grading the earned score is the
            # reconciled/moderated final, not the primary mark alone;
            # both individual marks are still reported alongside.
            "earned_score": (
                str(marking.final_score)
                if assessment.anonymous_grading == "double"
                and marking is not None and marking.final_score is not None
                else str(marking.score)
                if assessment.anonymous_grading != "double"
                and marking is not None and marking.score is not None
                else None),
            "reconciliation_status": (
                marking.reconciliation_status if marking else None),
            "final_score": (
                str(marking.final_score)
                if marking is not None and marking.final_score is not None
                else None),
            "max_score": str(marking.max_score) if marking else None,
            "marker": (
                marking.marker.get_full_name()
                if marking and marking.marker else None),
            "marked_at": (
                marking.marked_at.isoformat() if marking else None),
            "feedback": marking.general_comment if marking else "",
            "inline_comments": (
                marking.inline_comments or [] if marking else []),
            "rubric_breakdown": [],
            "discrepancy_flagged": bool(
                marking and marking.discrepancy_flagged),
        }

        if marking is None and answer.score is not None:
            # Sprint 27: the auto-grader's score, shown when no human
            # marker has touched the answer. Manual marking, when it
            # arrives, still wins — it is checked first above.
            row["auto_graded"] = True
            row["earned_score"] = str(answer.score)
            row["max_score"] = str(version.points) if version else None

        if marking is not None:
            rubric = _rubric_for_answer(answer, assessment)
            if rubric is not None:
                if rubric.id not in rubric_cache:
                    rubric_cache[rubric.id] = _criterion_names(rubric.id)
                row["rubric_breakdown"] = _breakdown_for(
                    marking, rubric_cache[rubric.id])
        if second is not None:
            row["secondary_marking"] = {
                "earned_score": (
                    str(second.score) if second.score is not None else None),
                "marker": (
                    second.marker.get_full_name()
                    if second.marker else None),
                "discrepancy_flagged": bool(second.discrepancy_flagged),
            }

        rows.append(row)
    return rows


def _attempt_history(assessment, student) -> list[dict]:
    """Every attempt the student has made, in attempt-number order."""
    return [
        {
            "attempt_id": a.id,
            "attempt_number": a.attempt_number,
            "status": a.status,
            "started_at": a.started_at.isoformat(),
            "submitted_at": (
                a.submitted_at.isoformat() if a.submitted_at else None),
            "deadline_at": a.deadline_at.isoformat(),
            "time_spent_seconds": a.accumulated_time_seconds,
            "total_score": str(a.total_score) if a.total_score is not None else None,
            "percentage": str(a.percentage) if a.percentage is not None else None,
            "passed": a.passed,
        }
        for a in AssessmentAttempt.objects.filter(
            assessment=assessment, student=student,
        ).order_by("attempt_number")
    ]


def _moderation_history(markings) -> list[dict]:
    """Moderation actions taken on this attempt's markings (§8.3 audit).

    A ModerationAction points at a ManualMarking, not at an answer, so
    the answer id is reached through that relation.
    """
    from assessment.models import ModerationAction

    return [
        {
            "answer_id": m.manual_marking.attempt_answer_id,
            "action": m.action,
            "moderator": m.moderator.get_full_name() if m.moderator else None,
            "reason": m.reason,
            "score_before": str(m.score_before) if m.score_before is not None else None,
            "score_after": str(m.score_after) if m.score_after is not None else None,
            "taken_at": m.taken_at.isoformat(),
        }
        for m in ModerationAction.objects.filter(
            manual_marking__in=markings,
        ).select_related(
            "moderator", "manual_marking",
            "manual_marking__attempt_answer",
        ).order_by("-taken_at")
    ]


def _appeal_history(assessment, student) -> list[dict]:
    from assessment.models import GradeAppeal

    return [
        {
            "appeal_id": a.id,
            "status": a.status,
            "reason": a.reason,
            "original_score": (
                str(a.original_score) if a.original_score is not None else None),
            "revised_score": (
                str(a.revised_score) if a.revised_score is not None else None),
            "reviewed_by": (
                a.reviewed_by.get_full_name() if a.reviewed_by else None),
            "review_notes": a.review_notes,
            "reviewed_at": (
                a.reviewed_at.isoformat() if a.reviewed_at else None),
            "created_at": a.created_at.isoformat(),
        }
        for a in GradeAppeal.objects.filter(
            attempt__assessment=assessment, student=student,
        ).select_related("reviewed_by").order_by("-created_at")
    ]


def _assessment_block(assessment) -> dict:
    offering = assessment.course_offering
    return {
        "assessment_id": assessment.id,
        "title": assessment.title,
        "status": assessment.status,
        "total_points": str(assessment.total_points),
        "passing_score_pct": str(assessment.passing_score_pct),
        "time_limit_minutes": assessment.time_limit_minutes,
        "max_attempts": assessment.max_attempts,
        "deadline": (
            assessment.deadline.isoformat() if assessment.deadline else None),
        "course_code": offering.course.code,
        "course_title": offering.course.title,
        "section": offering.section,
        "term": offering.term.name,
        "offering_id": offering.id,
    }


def build_assessment_result(
    *, assessment, student, requester, attempt=None,
) -> dict:
    """Assemble the §5.1 per-assessment result document.

    ``requester`` drives the visibility gate: a student reading their
    own result is held to ``results_visible_to``; an official is not.
    ``attempt`` selects one attempt (default: the student's latest).
    """
    group = None
    if attempt is None:
        attempt = (
            AssessmentAttempt.objects.filter(
                assessment=assessment, student=student)
            .order_by("-attempt_number")
            .first()
        )
        if attempt is None and getattr(assessment, "group_assignment", False):
            # Sprint 27 (row #5): for a group assessment the student's
            # result *is* the group's shared attempt. Resolve through
            # their membership rather than their own student FK.
            from assessment.services.group_attempt_service import (
                group_for,
                shared_attempt,
            )
            group = group_for(assessment, student)
            attempt = shared_attempt(assessment, group)
    if attempt is None:
        raise LookupError("No attempt exists for this student.")
    if attempt.student_id != student.id and attempt.group_id is None:
        # Belt and braces: never render another student's attempt
        # through a route that resolved a different subject.
        raise LookupError("This attempt does not belong to that student.")
    if attempt.group_id is not None and attempt.student_id != student.id:
        # A shared attempt is readable by a member only — verifying the
        # membership here keeps a guessed attempt id from disclosing the
        # group's paper and score.
        from assessment.services.group_attempt_service import may_use_attempt
        if not may_use_attempt(attempt, student):
            raise LookupError("This attempt does not belong to that student.")

    is_self = requester.id == student.id
    released, release_reason = results_visible_to(assessment, student)
    if is_self and not released:
        raise ResultNotReleased(release_reason)

    primary, secondary = _markings_for_attempt(attempt)
    questions = _question_rows(attempt, assessment, primary, secondary)
    history = _attempt_history(assessment, student)
    attempt_markings = list(primary.values()) + list(secondary.values())

    unmarked = sum(
        1 for q in questions
        if not q["marked"] and not q.get("auto_graded")
    )
    return {
        "format": DOCUMENT_FORMAT,
        "generated_at": timezone.now().isoformat(),
        "scope": "self" if is_self else "staff",
        "requester_role": getattr(requester, "role", None),
        "results_released": released,
        "release_reason": release_reason,
        "assessment": _assessment_block(assessment),
        "student": {
            "id": student.id,
            "full_name": student.get_full_name(),
            "email": student.email,
            "staff_id": student.staff_id,
        },
        "group": (
            {
                "id": attempt.group_id,
                "name": attempt.group.name,
                "members": attempt.group.memberships.count(),
            }
            if attempt.group_id else None
        ),
        "attempt": {
            "attempt_id": attempt.id,
            "attempt_number": attempt.attempt_number,
            "status": attempt.status,
            "started_at": attempt.started_at.isoformat(),
            "submitted_at": (
                attempt.submitted_at.isoformat()
                if attempt.submitted_at else None),
            "time_spent_seconds": attempt.accumulated_time_seconds,
        },
        "result": {
            "total_score": (
                str(attempt.total_score)
                if attempt.total_score is not None else None),
            "percentage": (
                str(attempt.percentage)
                if attempt.percentage is not None else None),
            "passed": attempt.passed,
            "questions": len(questions),
            "marked_questions": len(questions) - unmarked,
            "unmarked_objective_questions": unmarked,
        },
        "questions": questions,
        "attempt_history": history,
        "moderation": _moderation_history(attempt_markings),
        "appeals": _appeal_history(assessment, student),
        "redaction_notice": (
            "Correct answers and answer keys are not included in this "
            "document. Score detail is limited to what the platform "
            "records per question; objective questions report their "
            "contribution to the total only."
        ),
    }
