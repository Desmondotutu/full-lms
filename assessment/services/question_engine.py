"""Phase 1 question engine: behaviours, step replay and manual grading.

The engine is independent of the existing ``AssessmentAttempt`` flow.  Phase 2
will connect quiz attempts to this engine; the public helpers here are stable
and covered by tests.
"""
from __future__ import annotations

import json
from decimal import Decimal

from django.db import transaction

from assessment.models import (
    ObjectiveAnswerKey,
    QuestionAttempt,
    QuestionAttemptStep,
    QuestionAttemptStepData,
    QuestionUsage,
)

ZERO = Decimal("0.00")
ONE = Decimal("1.00")
BEHAVIOURS = {
    "deferredfeedback", "immediatefeedback", "adaptive",
    "interactive", "manualgraded", "informationitem",
}
MANUAL_TYPES = frozenset({"essay", "passage_based"})


def _norm(value) -> str:
    return " ".join(str(value or "").casefold().strip().split())


def _clamp(value: Decimal, low: Decimal = ZERO, high: Decimal = ONE) -> Decimal:
    return max(low, min(high, value))


def _legacy_fraction(version, answer_data) -> tuple[Decimal, bool, str] | None:
    from assessment.services.auto_grader import score_answer

    try:
        key = ObjectiveAnswerKey.objects.get(question_version=version)
    except ObjectiveAnswerKey.DoesNotExist:
        key = None
    if key is None:
        return None
    qtype = version.question.question_type
    result = score_answer(
        qtype, answer_data or {}, key.correct_answer or {},
        partial_credit=bool(version.partial_credit),
    )
    if result is None:
        return None
    ratio, correct = result
    feedback = key.explanation or ""
    return _clamp(ratio), bool(correct), feedback


def _answer_rows_ratio(version, answer_data) -> tuple[Decimal, bool, str] | None:
    """Score with QuestionAnswer rows when the version has them."""
    rows = list(version.answers.all().order_by("sort_order", "id"))
    if not rows:
        return None
    data = answer_data or {}
    qtype = version.question.question_type

    def row_by_id_or_text(raw):
        raw_str = str(raw)
        norm = _norm(raw)
        for row in rows:
            if str(row.id) == raw_str or _norm(row.answer) == norm:
                return row
        return None

    if qtype == "mcq_multi":
        selected = data.get("selected_option_ids") or []
        matched = [row_by_id_or_text(v) for v in selected]
        matched = [r for r in matched if r is not None]
        if not matched:
            return ZERO, False, ""
        total = sum((Decimal(str(r.fraction)) for r in matched), ZERO)
        ratio = _clamp(total)
        feedback = "; ".join(r.feedback for r in matched if r.feedback)
        return ratio.quantize(Decimal("0.0001")), ratio >= Decimal("0.9999"), feedback

    if qtype == "fill_blank":
        entries = data.get("answers") or []
        if not entries:
            return ZERO, False, ""
        given = _norm(entries[0].get("text", ""))
        for row in rows:
            if _norm(row.answer) == given:
                ratio = _clamp(Decimal(str(row.fraction)))
                return ratio, ratio >= Decimal("0.9999"), row.feedback
        wrong = next((r.feedback for r in rows if Decimal(str(r.fraction)) <= 0 and r.feedback), "")
        return ZERO, False, wrong

    # Single-option / true-false / aviation scenario types.
    selected = data.get("selected_option_id")
    if selected is None and "answer" in data:
        raw = data.get("answer")
        if isinstance(raw, bool):
            raw = "true" if raw else "false"
        selected = raw
    if selected is None:
        return ZERO, False, ""
    row = row_by_id_or_text(selected)
    if row is not None:
        ratio = _clamp(Decimal(str(row.fraction)))
        return ratio, ratio >= Decimal("0.9999"), row.feedback
    feedback = next(
        (r.feedback for r in rows if Decimal(str(r.fraction)) <= 0 and r.feedback),
        "",
    )
    return ZERO, False, feedback


def evaluate_answer(version, answer_data) -> tuple[Decimal, bool, str] | None:
    """Return (fraction 0..1, correct, feedback) or None when manual."""
    qtype = version.question.question_type
    if qtype == "informationitem":
        return ZERO, True, version.general_feedback or ""
    if qtype in MANUAL_TYPES:
        return None
    rows_result = _answer_rows_ratio(version, answer_data)
    if rows_result is not None:
        return rows_result
    legacy = _legacy_fraction(version, answer_data)
    if legacy is not None:
        return legacy
    return None


def _graded_state(fraction: Decimal, correct: bool) -> str:
    if fraction >= Decimal("0.9999"):
        return "gradedright"
    if fraction > 0:
        return "gradedpartial"
    return "gradedwrong"


def start_question_attempt(
    usage: QuestionUsage, slot: int, version, *,
    behaviour: str | None = None, max_mark: Decimal | str | None = None,
    variant: int = 1,
) -> QuestionAttempt:
    """Create a question attempt row inside a usage."""
    if behaviour is None:
        behaviour = usage.behaviour
    if behaviour not in BEHAVIOURS:
        raise ValueError(f"Unknown question behaviour: {behaviour}")
    if version.question.question_type == "informationitem":
        behaviour = "informationitem"
    mark = Decimal(str(max_mark if max_mark is not None else (version.default_mark or version.points)))
    if version.question.question_type == "informationitem":
        mark = ZERO
    attempt = QuestionAttempt.objects.create(
        usage=usage,
        slot=slot,
        question_version=version,
        variant=variant,
        behaviour=behaviour,
        max_mark=mark,
        current_state="finished" if behaviour == "informationitem" else "todo",
        final_fraction=ZERO if behaviour == "informationitem" else None,
    )
    if behaviour == "informationitem":
        step = QuestionAttemptStep.objects.create(
            attempt=attempt, sequence_number=1, state="finished",
            action="start", fraction=ZERO,
            response={"state": "finished", "fraction": "0.0000",
                      "feedback": version.general_feedback or ""},
        )
        QuestionAttemptStepData.objects.create(
            step=step, name="response", value=str(step.response),
        )
    return attempt


def _next_sequence(attempt: QuestionAttempt) -> int:
    last = attempt.steps.order_by("-sequence_number").values_list(
        "sequence_number", flat=True,
    ).first()
    return int(last or 0) + 1


def process_step(
    attempt: QuestionAttempt, action: str = "submit", *,
    data: dict | None = None, sequence_number: int | None = None,
    user=None,
) -> QuestionAttemptStep:
    """Process a question action idempotently by sequence number.

    Duplicate sequence number returns the stored step without side effects.
    """
    action = (action or "submit").lower()
    with transaction.atomic():
        if sequence_number is not None:
            existing = attempt.steps.filter(sequence_number=sequence_number).first()
            if existing is not None:
                return existing
        seq = sequence_number if sequence_number is not None else _next_sequence(attempt)
        version = attempt.question_version
        behaviour = attempt.behaviour
        data = data or {}
        response = {"state": attempt.current_state, "action": action}

        if behaviour == "informationitem" or version.question.question_type == "informationitem":
            state = "finished"
            fraction = ZERO
            response = {
                "state": state, "action": action, "fraction": "0.0000",
                "correct": True, "feedback": version.general_feedback or "",
            }
        elif action == "start":
            state = "inprogress"
            fraction = None
            response = {"state": state, "action": action}
        elif action == "reopen":
            state = "inprogress"
            fraction = attempt.final_fraction
            response = {"state": state, "action": action}
        elif action == "flag":
            attempt.flagged = bool(data.get("flagged", not attempt.flagged))
            attempt.save(update_fields=["flagged", "updated_at"])
            state = attempt.current_state
            fraction = attempt.final_fraction
            response = {"state": state, "action": action, "flagged": attempt.flagged}
        elif action == "save":
            response = _handle_save(attempt, version, behaviour, data)
            state = response["state"]
            fraction = (
                Decimal(response["fraction"])
                if response.get("fraction") not in (None, "") else None
            )
        elif action in ("submit", "finish", "check"):
            response = _handle_submit(attempt, version, behaviour, data)
            state = response["state"]
            fraction = (
                Decimal(response["fraction"])
                if response.get("fraction") not in (None, "") else None
            )
        elif action == "manualgrade":
            fraction = _clamp(Decimal(str(data.get("fraction", 0))))
            state = _graded_state(fraction, fraction >= Decimal("0.9999"))
            response = {
                "state": state, "action": action,
                "fraction": f"{fraction:.4f}",
                "correct": fraction >= Decimal("0.9999"),
                "comment": data.get("comment", ""),
            }
        else:
            raise ValueError(f"Unknown question action: {action}")

        # Persist the submitted answer with the step so later grading and
        # regrading do not need the legacy AttemptAnswer row.
        if action in ("save", "submit", "finish", "check"):
            response["answer"] = data
        step = QuestionAttemptStep.objects.create(
            attempt=attempt,
            sequence_number=seq,
            state=state,
            action=action,
            fraction=fraction,
            user=user if getattr(user, "is_authenticated", False) else None,
            response=response,
        )
        for key in ("answer", "comment", "feedback"):
            if key in response:
                raw_value = response[key]
                value = (
                    json.dumps(raw_value, sort_keys=True)
                    if isinstance(raw_value, (dict, list))
                    else str(raw_value)
                )
                QuestionAttemptStepData.objects.create(
                    step=step, name=key, value=value,
                )

        attempt.current_state = state
        if fraction is not None:
            attempt.final_fraction = fraction.quantize(Decimal("0.0001"))
        attempt.save(update_fields=["current_state", "final_fraction", "updated_at"])
        return step


def _handle_save(attempt, version, behaviour, data):
    if behaviour in ("deferredfeedback",):
        return {
            "state": "complete", "fraction": None,
            "answer_saved": True, "feedback": "",
        }
    if behaviour == "manualgraded":
        return {
            "state": "complete", "fraction": None,
            "answer_saved": True, "feedback": "",
        }
    result = evaluate_answer(version, data)
    if result is None:
        return {
            "state": "needsgrading", "fraction": None,
            "answer_saved": True, "feedback": "",
        }
    ratio, correct, feedback = result
    state = _graded_state(ratio, correct)
    payload = {
        "state": state,
        "fraction": f"{ratio:.4f}",
        "correct": correct,
        "feedback": feedback,
        "answer_saved": True,
    }
    if behaviour == "adaptive":
        payload["can_retry"] = not correct
        if not correct:
            payload["state"] = "inprogress"
    elif behaviour == "interactive":
        payload["can_retry"] = True
    return payload


def _handle_submit(attempt, version, behaviour, data):
    if behaviour == "manualgraded":
        return {
            "state": "needsgrading", "fraction": None,
            "feedback": "",
        }
    result = evaluate_answer(version, data)
    if result is None:
        return {"state": "needsgrading", "fraction": None, "feedback": ""}
    ratio, correct, feedback = result
    # Adaptive and interactive finalize with the last submitted answer.
    state = _graded_state(ratio, correct)
    return {
        "state": state,
        "fraction": f"{ratio:.4f}",
        "correct": correct,
        "feedback": feedback,
    }


def manual_grade(
    attempt: QuestionAttempt, fraction: Decimal | str | float, *,
    comment: str = "", grader=None, sequence_number: int | None = None,
) -> QuestionAttemptStep:
    return process_step(
        attempt, "manualgrade",
        data={"fraction": fraction, "comment": comment},
        sequence_number=sequence_number, user=grader,
    )


def attempt_summary(attempt: QuestionAttempt) -> dict:
    latest = attempt.steps.order_by("-sequence_number").first()
    return {
        "id": attempt.id,
        "usage": attempt.usage_id,
        "slot": attempt.slot,
        "question_version": attempt.question_version_id,
        "behaviour": attempt.behaviour,
        "state": attempt.current_state,
        "fraction": (
            str(attempt.final_fraction) if attempt.final_fraction is not None else None
        ),
        "max_mark": str(attempt.max_mark),
        "flagged": attempt.flagged,
        "sequence": latest.sequence_number if latest else 0,
        "response": latest.response if latest else {},
    }


def render_question(version, *, include_answers: bool = False) -> dict:
    """Return a client-safe question shape (answers stripped by default)."""
    content = dict(version.content or {})
    question_type = version.question.question_type
    options = []
    for index, option in enumerate(content.get("options", []) or []):
        if include_answers:
            options.append(option)
        else:
            options.append({
                "id": option.get("id", str(index)),
                "text": option.get("text", ""),
            })
    if "options" in content:
        content["options"] = options
    if include_answers:
        content["answers"] = [
            {
                "id": row.id, "answer": row.answer,
                "fraction": str(row.fraction), "feedback": row.feedback,
            }
            for row in version.answers.all()
        ]
    else:
        content.pop("is_correct", None)
        content.pop("acceptable_answers", None)
        content.pop("correct_answer", None)
        content.pop("suggested_answer", None)
    return {
        "id": version.id,
        "question_type": question_type,
        "stem": content.get("stem", content.get("prompt", "")),
        "content": content,
        "points": str(version.points),
        "default_mark": str(version.default_mark) if version.default_mark is not None else None,
        "penalty": str(version.penalty),
        "general_feedback": version.general_feedback,
        "hints": [
            {"order": h.order, "text": h.text}
            for h in version.hints.all()
        ],
    }


def attempt_state(usage: QuestionUsage) -> str:
    states = set(usage.question_attempts.values_list("current_state", flat=True))
    if not states or states == {"todo"}:
        return "todo"
    if states <= {"gradedright", "finished", "complete"}:
        return "finished"
    if "inprogress" in states or "todo" in states:
        return "inprogress"
    return "complete"
