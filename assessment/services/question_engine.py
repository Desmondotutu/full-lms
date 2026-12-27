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


def _legacy_fraction(version, answer_data, seed=None) -> tuple[Decimal, bool, str] | None:
    from assessment.services.auto_grader import score_answer

    try:
        key = ObjectiveAnswerKey.objects.get(question_version=version)
    except ObjectiveAnswerKey.DoesNotExist:
        key = None
    if key is None:
        return None
    qtype = version.question.question_type
    variable_values = None
    if qtype == "calculated_formula":
        # Rebuild the exact values delivery substituted into the stem:
        # render_question seeds sanitization with
        # f"{attempt_seed}:{version.id}" (or the version id alone when
        # there is no attempt, e.g. staff preview).
        from assessment.services.question_types import generate_variable_values

        render_seed = f"{seed}:{version.id}" if seed else version.id
        variable_values = generate_variable_values(
            (key.correct_answer or {}).get("variables"), render_seed)
    result = score_answer(
        qtype, answer_data or {}, key.correct_answer or {},
        partial_credit=bool(version.partial_credit),
        variable_values=variable_values,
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


def evaluate_answer(version, answer_data, seed=None) -> tuple[Decimal, bool, str] | None:
    """Return (fraction 0..1, correct, feedback) or None when manual.

    ``seed`` is the per-attempt randomization seed (see
    quiz_delivery_service.attempt_seed); calculated-formula grading
    needs it to regenerate the variable values the student was shown.
    """
    qtype = version.question.question_type
    if qtype == "informationitem":
        return ZERO, True, version.general_feedback or ""
    if qtype in MANUAL_TYPES:
        return None
    if qtype in ("matching", "ordering", "fill_blank",
                 "calculated_formula", "calculated_numeric",
                 "hotspot", "jumbled_sentence"):
        # QuestionAnswer rows cannot express pair/order/multi-blank
        # answers (the row scorer falls through to single-select logic
        # and marks correct work wrong); the ObjectiveAnswerKey shape
        # mirrors the answer shape for these types, so it wins. The
        # P2 types likewise only grade through their key.
        legacy = _legacy_fraction(version, answer_data, seed=seed)
        if legacy is not None:
            return legacy
    rows_result = _answer_rows_ratio(version, answer_data)
    if rows_result is not None:
        return rows_result
    legacy = _legacy_fraction(version, answer_data, seed=seed)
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
            response = _handle_save(
                attempt, version, behaviour, data,
                seed=_attempt_seed_for(attempt))
            state = response["state"]
            fraction = (
                Decimal(response["fraction"])
                if response.get("fraction") not in (None, "") else None
            )
        elif action in ("submit", "finish", "check"):
            response = _handle_submit(
                attempt, version, behaviour, data,
                seed=_attempt_seed_for(attempt))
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


def _attempt_seed_for(question_attempt):
    """The assessment attempt's seed for a question attempt, if any.

    Immediate/adaptive behaviours grade inside process_step, where the
    only link back to the assessment attempt is the usage context.
    Standalone engine use (no assessment attempt) returns None and
    calculated-formula values fall back to the version-seeded sample
    delivery also uses without an attempt.
    """
    usage = question_attempt.usage
    if usage is None or usage.context_type != "assessment_attempt" \
            or not usage.context_id:
        return None
    from assessment.models import AssessmentAttempt
    from assessment.services.quiz_delivery_service import attempt_seed

    attempt = AssessmentAttempt.objects.filter(
        id=usage.context_id).select_related("snapshot").first()
    return attempt_seed(attempt) if attempt is not None else None


def _handle_save(attempt, version, behaviour, data, seed=None):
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
    result = evaluate_answer(version, data, seed=seed)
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


def _handle_submit(attempt, version, behaviour, data, seed=None):
    if behaviour == "manualgraded":
        return {
            "state": "needsgrading", "fraction": None,
            "feedback": "",
        }
    result = evaluate_answer(version, data, seed=seed)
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


def _shuffled(items, seed):
    """Deterministic shuffle so ordering/matching presentation does not
    leak the authored (correct) order, yet is stable across reloads."""
    import random

    result = list(items)
    random.Random(str(seed)).shuffle(result)
    return result


def _sanitize_content(content, question_type, *, seed="",
                      shuffle_options=False):
    """Client-safe projection of question content (P0b).

    The authored content blob carries the key for several types
    (``is_true``, ``acceptable_answers``, matching ``pairs``, ordering
    ``correct_position``); shipping it verbatim — as the layout endpoint
    did — handed students the answers. Each type is projected to only
    what its answer input needs.

    ``shuffle_options`` (P1/E2) presents the options in a per-attempt
    order derived from ``seed``: the same seed always yields the same
    order (stable across autosave/resume/layout calls), a different
    attempt seed yields a different order. Answers reference options
    by id (``selected_option_id``), never by position, so shuffling
    cannot change what a stored answer means or how it grades.
    """
    content = dict(content or {})
    for key in (
        "is_correct", "acceptable_answers", "correct_answer",
        "suggested_answer", "is_true", "answer_key", "explanation",
        # AI-materialised questions carry bloom/outcome/mark scheme
        # here (ai.materialise); the mark scheme is answer material.
        "ai_metadata",
    ):
        content.pop(key, None)
    if "options" in content:
        options = [
            {
                "id": option.get("id", str(index)),
                "text": option.get("text", ""),
                **(
                    {"regulation_ref": option["regulation_ref"]}
                    if option.get("regulation_ref") else {}
                ),
            }
            for index, option in enumerate(content.get("options") or [])
            if isinstance(option, dict)
        ]
        if shuffle_options and len(options) > 1:
            options = _shuffled(options, f"options:{seed}")
        content["options"] = options
    if question_type == "ordering":
        items = [
            {"id": item.get("id", str(index)), "text": item.get("text", "")}
            for index, item in enumerate(content.get("items") or [])
            if isinstance(item, dict)
        ]
        content["items"] = _shuffled(items, f"ordering:{seed}")
    if question_type == "matching":
        pairs = [p for p in (content.get("pairs") or []) if isinstance(p, dict)]
        content.pop("pairs", None)
        content["left_items"] = [
            {
                "id": pair.get("left_id", f"l{index + 1}"),
                "text": pair.get("left", ""),
            }
            for index, pair in enumerate(pairs)
        ]
        content["right_items"] = _shuffled(
            [
                {
                    "id": pair.get("right_id", f"r{index + 1}"),
                    "text": pair.get("right", ""),
                }
                for index, pair in enumerate(pairs)
            ],
            f"matching:{seed}",
        )
    if question_type == "fill_blank":
        stem = content.get("stem_with_blanks") or content.get("stem") or ""
        placeholders = stem.count("{{") or stem.count("____")
        content["blank_count"] = max(placeholders, 1)
    if question_type == "calculated_formula":
        # The formula, ranges and tolerance are the key; the student
        # sees only the stem with this attempt's values substituted
        # (seed already carries attempt seed + version id) plus the
        # values themselves.
        from assessment.services.question_types import (
            generate_variable_values,
            substitute_variables,
        )

        variables = content.get("variables") or []
        values = generate_variable_values(variables, seed)
        stem = content.get("stem", "")
        content = {
            "stem": substitute_variables(stem, variables, values),
            "variable_values": values,
            **({"unit": content["unit"]} if content.get("unit") else {}),
        }
    if question_type == "calculated_numeric":
        # Answer and tolerance live only in the key; keep stem + unit.
        content = {
            "stem": content.get("stem", ""),
            **({"unit": content["unit"]} if content.get("unit") else {}),
        }
    if question_type == "hotspot":
        # Regions (and which are correct) are the key. A stored
        # file_key resolves to a fresh URL at delivery time, so a
        # signed/expiring storage URL frozen at authoring never
        # strands the image mid-attempt.
        image_url = content.get("image_url", "")
        file_key = content.get("image_file_key")
        if file_key:
            try:
                from django.core.files.storage import default_storage

                image_url = default_storage.url(file_key)
            except Exception:
                pass
        content = {
            "stem": content.get("stem", ""),
            "image_url": image_url,
            "image_alt": content.get("image_alt", ""),
        }
    if question_type == "jumbled_sentence":
        blanks = []
        for blank in content.get("blanks") or []:
            if not isinstance(blank, dict):
                continue
            options = [
                {"id": option.get("id", str(index)),
                 "text": option.get("text", "")}
                for index, option in enumerate(blank.get("options") or [])
                if isinstance(option, dict)
            ]
            if shuffle_options and len(options) > 1:
                options = _shuffled(
                    options, f"jumbled:{seed}:{blank.get('name', '')}")
            blanks.append({"name": blank.get("name", ""), "options": options})
        content = {"stem": content.get("stem", ""), "blanks": blanks}
    if question_type == "passage_based":
        content["sub_questions"] = [
            _sanitize_content(
                sub, sub.get("question_type", "essay"),
                seed=f"{seed}:sub{index}",
                shuffle_options=shuffle_options)
            if isinstance(sub, dict) else sub
            for index, sub in enumerate(content.get("sub_questions") or [])
        ]
    return content


def render_question(version, *, include_answers: bool = False,
                    seed=None, shuffle_options: bool = False) -> dict:
    """Return a client-safe question shape (answers stripped by default).

    ``seed`` is the per-attempt randomization seed (the attempt
    snapshot's ``randomization_seed``) when rendering for a specific
    attempt; combined with the question version id it makes option
    order (and ordering/matching presentation) deterministic for that
    attempt and different across attempts. Without a seed the version
    id alone seeds presentation, as before.
    """
    raw_content = dict(version.content or {})
    question_type = version.question.question_type
    if include_answers:
        content = raw_content
        content["answers"] = [
            {
                "id": row.id, "answer": row.answer,
                "fraction": str(row.fraction), "feedback": row.feedback,
            }
            for row in version.answers.all()
        ]
    else:
        content = _sanitize_content(
            raw_content, question_type,
            seed=f"{seed}:{version.id}" if seed else version.id,
            shuffle_options=shuffle_options)
    return {
        "id": version.id,
        "question_type": question_type,
        "stem": content.get("stem", content.get("prompt", "")),
        "content": content,
        "points": str(version.points),
        "default_mark": str(version.default_mark) if version.default_mark is not None else None,
        "penalty": str(version.penalty),
        # General feedback explains the answer; only staff / review
        # payloads that opted into answers may carry it.
        "general_feedback": version.general_feedback if include_answers else "",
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
