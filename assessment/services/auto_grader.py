"""
Sprint 27 — objective auto-grading (the scoring engine the attempt model
always promised: ``total_score`` is documented as "populated after
objective scoring" and nothing ever populated it).

Design decisions, in order of how much argument they save:

* **The snapshot is the paper.** Points come from the attempt's immutable
  ``AttemptSnapshot`` — the same numbers the student was shown — never
  from the live question bank. An instructor editing points mid-attempt
  changes the bank, not this attempt.
* **The key is the truth, the options are the fallback.** ``ObjectiveAnswerKey``
  is authoritative; if a question predates keys, the ``is_correct`` flags
  inside the snapshot's options grade it. Either way the authority is
  server-side — the client never held it.
* **Manual types stay manual.** Essay and passage-based answers get no
  invented score: ``score``/``is_correct`` stay null and the attempt's
  totals stay null until a human marker posts. An exam is not "0 out of
  50" because nobody has marked it yet.
* **Grading is idempotent.** Re-running (regrade after a key fix)
  overwrites the previous numbers from scratch — no double counting.

Answer shapes (mirrored between key and answer, per attempt.py docs):
  mcq_single / scenario types: {"selected_option_id": "..."}
  mcq_multi:                   {"selected_option_ids": [...]}
  true_false:                  {"answer": true|false}
  fill_blank:                  {"answers": [{"blank_index": 0, "text": "…"}]}
  ordering:                    {"ordered_item_ids": [...]}
  matching:                    {"pairs": [{"left_id":…, "right_id":…}]}
  calculated_numeric/formula:  {"value": number}
  hotspot:                     {"x": pct, "y": pct}
  jumbled_sentence:            {"selections": {blank_name: option_id}}

Calculated-formula expected answers depend on the per-attempt variable
values, so ``score_answer`` takes them explicitly (``variable_values``);
callers that know the attempt seed generate them deterministically
(see question_types.generate_variable_values).
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

ZERO = Decimal("0.00")

#: Types this engine scores. Everything else (essay, passage_based) is a
#: human's job and is reported as ``pending_manual``.
AUTOGRADABLE_TYPES = frozenset({
    "mcq_single", "mcq_multi", "true_false", "fill_blank",
    "ordering", "matching",
    # The three aviation types (Sprint 27) are single-correct by design.
    "flight_scenario", "simulator_scenario", "regulatory_interpretation",
    # P2 Blackboard parity types (audit E4/E5).
    "calculated_formula", "calculated_numeric",
    "hotspot", "jumbled_sentence",
})

SINGLE_SELECT_TYPES = frozenset({
    "mcq_single", "flight_scenario", "simulator_scenario",
    "regulatory_interpretation",
})


def _norm_text(value: str) -> str:
    """Casefold, collapse whitespace, and shed trailing punctuation so
    'Paris.' and 'paris' are the same answer to a fill-in-the-blank."""
    text = str(value or "").casefold().strip()
    while text and text[-1] in ".,;:!?)\"'":
        text = text[:-1]
    return " ".join(text.split())


def _accepted_blanks(key: dict) -> dict[int, set[str]]:
    """Group the key's accepted variants by blank index."""
    accepted: dict[int, set[str]] = {}
    for entry in key.get("answers", []) or []:
        index = int(entry.get("blank_index", 0))
        accepted.setdefault(index, set()).add(_norm_text(entry.get("text", "")))
    return accepted


def _ratio_single_select(answer: dict | None, key: dict) -> tuple[Decimal, bool]:
    expected = key.get("selected_option_id")
    given = (answer or {}).get("selected_option_id")
    if expected is None or given is None:
        return ZERO, False
    ok = str(given) == str(expected)
    return (Decimal(1) if ok else ZERO), ok


def _ratio_multi_select(answer: dict | None, key: dict,
                        *, proportional: bool) -> tuple[Decimal, bool]:
    expected = {str(v) for v in key.get("selected_option_ids", []) or []}
    given = {str(v) for v in (answer or {}).get("selected_option_ids", []) or []}
    if not expected:
        # A key with no required options scores everything — but that is
        # a broken key, not a full score. Refuse it loudly instead.
        return ZERO, False
    exact = given == expected
    if exact:
        return Decimal(1), True
    if not proportional:
        return ZERO, False
    wrong = len(given - expected)
    ratio = (len(given & expected) - wrong) / len(expected)
    ratio = max(ratio, 0.0)
    return Decimal(str(round(ratio, 4))), False


def _ratio_true_false(answer: dict | None, key: dict) -> tuple[Decimal, bool]:
    expected = key.get("answer")
    given = (answer or {}).get("answer")
    if expected is None or given is None:
        return ZERO, False
    ok = bool(expected) == bool(given)
    return (Decimal(1) if ok else ZERO), ok


def _ratio_fill_blank(answer: dict | None, key: dict) -> tuple[Decimal, bool]:
    accepted = _accepted_blanks(key)
    if not accepted:
        return ZERO, False
    given: dict[int, str] = {}
    for entry in (answer or {}).get("answers", []) or []:
        given[int(entry.get("blank_index", 0))] = _norm_text(entry.get("text", ""))
    hits = sum(
        1 for index, variants in accepted.items()
        if given.get(index, "") in variants and given.get(index, "") != ""
    )
    ratio = Decimal(hits) / Decimal(len(accepted))
    return ratio, hits == len(accepted)


def _ratio_ordering(answer: dict | None, key: dict) -> tuple[Decimal, bool]:
    expected = [str(v) for v in key.get("ordered_item_ids", []) or []]
    given = [str(v) for v in (answer or {}).get("ordered_item_ids", []) or []]
    if not expected:
        return ZERO, False
    ok = expected == given
    return (Decimal(1) if ok else ZERO), ok


def _ratio_matching(answer: dict | None, key: dict) -> tuple[Decimal, bool]:
    def pairs(raw) -> set[tuple[str, str]]:
        return {(str(p.get("left_id")), str(p.get("right_id"))) for p in raw or []}

    expected = pairs(key.get("pairs"))
    given = pairs((answer or {}).get("pairs"))
    if not expected:
        return ZERO, False
    ok = expected == given
    return (Decimal(1) if ok else ZERO), ok


def _ratio_calculated_numeric(answer, key):
    from assessment.services.question_types import within_tolerance

    ok = within_tolerance(
        (answer or {}).get("value"), key.get("value"),
        key.get("tolerance"), key.get("tolerance_type", "absolute"))
    return (Decimal(1) if ok else ZERO), ok


def _ratio_calculated_formula(answer, key, variable_values):
    from assessment.services.question_types import (
        FormulaError,
        evaluate_formula,
        within_tolerance,
    )

    # Without the attempt's generated values there is no expected
    # answer to grade against; every real caller passes them.
    if not variable_values:
        return ZERO, False
    try:
        expected = evaluate_formula(key.get("formula") or "", variable_values)
    except FormulaError:
        # A formula that cannot evaluate for this attempt's values is
        # a broken key; like the other broken keys above it scores
        # zero rather than inventing a manual mark.
        return ZERO, False
    ok = within_tolerance(
        (answer or {}).get("value"), expected,
        key.get("tolerance"), key.get("tolerance_type", "absolute"))
    return (Decimal(1) if ok else ZERO), ok


def _ratio_hotspot(answer, key):
    from assessment.services.question_types import to_float

    x = to_float((answer or {}).get("x"))
    y = to_float((answer or {}).get("y"))
    if x is None or y is None:
        return ZERO, False
    for region in key.get("regions", []) or []:
        if not isinstance(region, dict) or not region.get("is_correct"):
            continue
        rx, ry = to_float(region.get("x")), to_float(region.get("y"))
        width = to_float(region.get("width"))
        height = to_float(region.get("height"))
        if None in (rx, ry, width, height):
            continue
        if rx <= x <= rx + width and ry <= y <= ry + height:
            return Decimal(1), True
    return ZERO, False


def _ratio_jumbled_sentence(answer, key):
    expected = key.get("selections") or {}
    if not isinstance(expected, dict) or not expected:
        return ZERO, False
    given = (answer or {}).get("selections") or {}
    if not isinstance(given, dict):
        given = {}
    # Partial credit per blank, like fill_blank.
    hits = sum(
        1 for name, option_id in expected.items()
        if given.get(name) is not None
        and str(given[name]) == str(option_id)
    )
    ratio = Decimal(hits) / Decimal(len(expected))
    return ratio, hits == len(expected)


def score_answer(question_type: str, answer_data: dict | None,
                 key: dict | None, *, partial_credit: bool = False,
                 variable_values: dict | None = None,
                 ) -> tuple[Decimal, bool] | None:
    """Score one answer as a (ratio 0..1, correct) pair, or None when the
    type is a human's job or the question has no key."""
    if question_type not in AUTOGRADABLE_TYPES or key is None:
        return None

    if question_type == "mcq_multi":
        ratio, ok = _ratio_multi_select(
            answer_data, key, proportional=partial_credit)
    elif question_type == "true_false":
        ratio, ok = _ratio_true_false(answer_data, key)
    elif question_type == "fill_blank":
        ratio, ok = _ratio_fill_blank(answer_data, key)
    elif question_type == "ordering":
        ratio, ok = _ratio_ordering(answer_data, key)
    elif question_type == "matching":
        ratio, ok = _ratio_matching(answer_data, key)
    elif question_type == "calculated_numeric":
        ratio, ok = _ratio_calculated_numeric(answer_data, key)
    elif question_type == "calculated_formula":
        ratio, ok = _ratio_calculated_formula(
            answer_data, key, variable_values)
    elif question_type == "hotspot":
        ratio, ok = _ratio_hotspot(answer_data, key)
    elif question_type == "jumbled_sentence":
        ratio, ok = _ratio_jumbled_sentence(answer_data, key)
    else:  # SINGLE_SELECT_TYPES
        ratio, ok = _ratio_single_select(answer_data, key)

    return ratio, ok


def _snapshot_questions(attempt) -> list[dict]:
    """The attempt's own paper: questions and points as shown at start."""
    snapshot = getattr(attempt, "snapshot", None)
    if snapshot is None or not isinstance(snapshot.assessment_data, dict):
        return []
    questions = []
    for section in snapshot.assessment_data.get("sections", []) or []:
        questions.extend(section.get("questions", []) or [])
    return questions


def grade_attempt(attempt) -> dict:
    """
    Score every objective answer on ``attempt`` and, when nothing is
    awaiting a human marker, write the attempt totals.

    Returns a reconciliation report — graded, pending_manual, and the
    totals (or why there are none). Never raises for an individual
    question: a question without a key is a row in the report, not a 500.
    """
    from assessment.models.scoring import ObjectiveAnswerKey
    from assessment.models.scoring import ManualMarking
    from assessment.models.attempt import AttemptAnswer

    questions = _snapshot_questions(attempt)
    if not questions:
        return {"graded": 0, "pending_manual": 0, "unanswered": 0,
                "total_score": None, "percentage": None, "passed": None,
                "reason": "no_snapshot"}

    answers = {
        a.question_version_id: a
        for a in attempt.answers.select_related("question_version__question")
    }
    keys = {
        k.question_version_id: k
        for k in ObjectiveAnswerKey.objects.filter(
            question_version_id__in=[q["id"] for q in questions])
    }
    markings = {
        m.attempt_answer_id: m
        for m in ManualMarking.objects.filter(
            attempt_answer__attempt=attempt, is_secondary=False)
        if m.score is not None
    }

    graded = pending_manual = unanswered = 0
    earned = ZERO
    possible = ZERO
    all_scored = True
    to_save: list[AttemptAnswer] = []

    for question in questions:
        qid = question.get("id")
        qtype = question.get("question_type", "")
        try:
            points = Decimal(str(question.get("points") or 0))
        except Exception:
            points = ZERO
        possible += points

        answer = answers.get(qid)
        version = answer.question_version if answer else None

        if qtype not in AUTOGRADABLE_TYPES:
            # Human's job — counts only if a marker has already posted.
            # P1 (E20): under parallel grading the primary mark alone
            # is not a grade; only the reconciled/moderated final
            # counts, so totals stay pending through moderation.
            pending_manual += 1
            marking = markings.get(answer.id) if answer else None
            if attempt.assessment.anonymous_grading == "double":
                if marking is not None and marking.final_score is not None:
                    earned += marking.final_score
                else:
                    all_scored = False
            elif marking is not None and marking.score is not None:
                earned += marking.score
            else:
                all_scored = False
            continue

        if answer is None or answer.status == "unanswered":
            unanswered += 1
            # A blank objective answer scores zero, on the paper the
            # student actually saw.
            if answer is not None:
                answer.score = ZERO
                answer.is_correct = False
                to_save.append(answer)
            graded += 1
            continue

        key = keys.get(qid)
        if key is None:
            proportional = False
        else:
            rules = key.partial_credit_rules or {}
            proportional = (
                rules.get("multi_select") == "proportional"
                or bool(getattr(version, "partial_credit", False))
            )

        variable_values = None
        if qtype == "calculated_formula" and key is not None:
            # Same seed delivery rendered with (attempt seed + version
            # id), so the expected answer matches the values shown.
            from assessment.services.question_types import (
                generate_variable_values,
            )
            from assessment.services.quiz_delivery_service import attempt_seed

            variable_values = generate_variable_values(
                (key.correct_answer or {}).get("variables"),
                f"{attempt_seed(attempt)}:{qid}",
            )
        result = score_answer(
            qtype, answer.answer_data,
            key.correct_answer if key is not None else None,
            partial_credit=proportional,
            variable_values=variable_values,
        )
        if result is None:
            # Gradable type but no key yet — a human must decide.
            # Parallel grading: only the reconciled final counts (E20).
            pending_manual += 1
            marking = markings.get(answer.id)
            if attempt.assessment.anonymous_grading == "double":
                if marking is not None and marking.final_score is not None:
                    earned += marking.final_score
                else:
                    all_scored = False
            elif marking is not None and marking.score is not None:
                earned += marking.score
            else:
                all_scored = False
            continue

        ratio, is_correct = result
        answer.score = (points * ratio).quantize(
            ZERO, rounding=ROUND_HALF_UP)
        answer.is_correct = is_correct
        to_save.append(answer)
        earned += answer.score
        graded += 1

    if to_save:
        AttemptAnswer.objects.bulk_update(
            to_save, ["score", "is_correct"])

    totals = {"total_score": None, "percentage": None, "passed": None}
    if all_scored and possible > 0:
        percentage = (earned * 100 / possible).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        passing = getattr(attempt.assessment, "passing_score_pct", None)
        attempt.total_score = earned.quantize(ZERO, rounding=ROUND_HALF_UP)
        attempt.percentage = percentage
        attempt.passed = (
            percentage >= passing if passing is not None else None)
        attempt.save(update_fields=["total_score", "percentage", "passed"])
        totals = {
            "total_score": str(attempt.total_score),
            "percentage": str(attempt.percentage),
            "passed": attempt.passed,
        }

    from assessment.services.gradebook_sync import sync_attempt_to_gradebook
    sync_attempt_to_gradebook(attempt)
    return {
        "graded": graded,
        "pending_manual": pending_manual,
        "unanswered": unanswered,
        "possible": str(possible),
        **totals,
    }


#: Types whose stored answers name options, so a per-option response
#: distribution can be counted from them. Everything else (fill_blank,
#: ordering, matching, essay, passage_based) reports ``None`` rather
#: than an invented breakdown.
DISTRIBUTION_TYPES = SINGLE_SELECT_TYPES | {"mcq_multi", "true_false"}


def _selected_option_ids(question_type: str, answer_data) -> list[str]:
    """Option ids one stored answer chose ([] = no selection)."""
    data = answer_data or {}
    if question_type in SINGLE_SELECT_TYPES:
        value = data.get("selected_option_id")
        return [str(value)] if value is not None and value != "" else []
    if question_type == "mcq_multi":
        return [str(v) for v in data.get("selected_option_ids", []) or []]
    if question_type == "true_false":
        value = data.get("answer")
        if isinstance(value, bool):
            return ["true" if value else "false"]
    return []


def _correct_option_ids(question_type: str, key: dict | None,
                        options: list[dict]) -> set[str] | None:
    """The key's correct option ids, or None when nothing authoritative
    says. Snapshot options are sanitized (no ``is_correct``) in real
    papers, so the key is the source; the flag is only a fallback for
    papers frozen before sanitization."""
    if key:
        if question_type in SINGLE_SELECT_TYPES:
            value = key.get("selected_option_id")
            if value is not None:
                return {str(value)}
        elif question_type == "mcq_multi":
            values = key.get("selected_option_ids") or []
            if values:
                return {str(v) for v in values}
        elif question_type == "true_false":
            value = key.get("answer")
            if isinstance(value, bool):
                return {"true" if value else "false"}
    flagged = {
        str(option["id"]) for option in options
        if isinstance(option, dict) and option.get("is_correct")
        and option.get("id") is not None
    }
    return flagged or None


def question_analysis(assessment) -> dict:
    """
    Per-question statistics over graded attempts — Blackboard's
    Question Analysis (guide §13.5), which the platform claimed via the
    language app but never had for assessments.

    difficulty:  mean score ratio as a percentage; easy > 80, medium
                 30–80, hard < 30 (the labels a teacher already knows).
    discrimination: Pearson correlation between this question's ratio and
                 the attempt's total percentage — good ≥ 0.3,
                 fair ≥ 0.1, poor below that; fewer than four graded
                 attempts is ``not_enough_data``, not a bad number.
    response_distribution: per-option ``{option_id, text, count, pct,
                 is_correct}`` over the same analysed attempts (``pct``
                 is the share of those attempts selecting the option,
                 so multi-select percentages can sum past 100), plus an
                 ``unanswered`` count. ``None`` for types whose answers
                 do not name options. ``is_correct`` is null when no
                 answer key (or legacy snapshot flag) identifies the
                 correct option.
    """
    from assessment.models.attempt import AssessmentAttempt
    from assessment.models.scoring import ObjectiveAnswerKey

    attempts = list(
        AssessmentAttempt.objects.filter(
            assessment=assessment, total_score__isnull=False,
        ).prefetch_related("answers")
    )
    question_rows: dict[int, dict] = {}

    for attempt in attempts:
        total_pct = float(attempt.percentage or 0)
        for question in _snapshot_questions(attempt):
            qid = question.get("id")
            answer = next(
                (a for a in attempt.answers.all()
                 if a.question_version_id == qid), None)
            points = float(question.get("points") or 0)
            if answer is None or answer.score is None or points <= 0:
                continue
            row = question_rows.setdefault(qid, {
                "question_id": qid,
                "question_type": question.get("question_type", ""),
                "stem": question.get("stem", "")[:200],
                "ratios": [],
                "totals": [],
                "options": [],
                "option_counts": {},
                "unanswered": 0,
            })
            row["ratios"].append(float(answer.score) / points)
            row["totals"].append(total_pct)

            qtype = row["question_type"]
            if qtype in DISTRIBUTION_TYPES:
                options = question.get("options") or (
                    question.get("content") or {}).get("options") or []
                for option in options:
                    if not isinstance(option, dict) \
                            or option.get("id") is None:
                        continue
                    option_id = str(option["id"])
                    if option_id not in row["option_counts"]:
                        row["option_counts"][option_id] = 0
                        row["options"].append({
                            "id": option_id,
                            "text": str(option.get("text", "")),
                            "is_correct": bool(option.get("is_correct")),
                        })
                if qtype == "true_false" and not row["options"]:
                    for option_id, text in (("true", "True"),
                                            ("false", "False")):
                        row["option_counts"][option_id] = 0
                        row["options"].append({
                            "id": option_id, "text": text,
                            "is_correct": False,
                        })
                selected = _selected_option_ids(qtype, answer.answer_data)
                if not selected:
                    row["unanswered"] += 1
                for option_id in selected:
                    if option_id not in row["option_counts"]:
                        # Chosen but not on the frozen paper (option
                        # edited away): count it, labelled by its id,
                        # rather than silently dropping the response.
                        row["option_counts"][option_id] = 0
                        row["options"].append({
                            "id": option_id, "text": option_id,
                            "is_correct": False,
                        })
                    row["option_counts"][option_id] += 1
            elif answer.status == "unanswered" or not answer.answer_data:
                row["unanswered"] += 1

    keys = {
        key.question_version_id: key.correct_answer
        for key in ObjectiveAnswerKey.objects.filter(
            question_version_id__in=list(question_rows))
    }

    rows = []
    for qid, row in question_rows.items():
        ratios, totals = row["ratios"], row["totals"]
        n = len(ratios)
        mean = sum(ratios) / n
        difficulty_pct = round(100 * mean, 1)
        if difficulty_pct > 80:
            difficulty_label = "easy"
        elif difficulty_pct >= 30:
            difficulty_label = "medium"
        else:
            difficulty_label = "hard"

        if n < 4:
            discrimination, label = None, "not_enough_data"
        else:
            discrimination = _pearson(ratios, totals)
            if discrimination is None:
                label = "not_enough_data"
            elif discrimination >= 0.3:
                label = "good"
            elif discrimination >= 0.1:
                label = "fair"
            else:
                label = "poor"

        if row["question_type"] in DISTRIBUTION_TYPES:
            correct_ids = _correct_option_ids(
                row["question_type"], keys.get(qid), row["options"])
            distribution = [{
                "option_id": option["id"],
                "text": option["text"],
                "count": row["option_counts"][option["id"]],
                "pct": round(
                    100 * row["option_counts"][option["id"]] / n, 1),
                "is_correct": (
                    None if correct_ids is None
                    else option["id"] in correct_ids),
            } for option in row["options"]]
        else:
            distribution = None

        rows.append({
            "question_id": qid,
            "question_type": row["question_type"],
            "stem": row["stem"],
            "attempts": n,
            "difficulty_pct": difficulty_pct,
            "difficulty": difficulty_label,
            "discrimination": (
                round(discrimination, 3)
                if discrimination is not None else None),
            "discrimination_label": label,
            "response_distribution": distribution,
            "unanswered": row["unanswered"],
        })

    rows.sort(key=lambda r: r["question_id"])
    return {
        "assessment_id": assessment.id,
        "graded_attempts": len(attempts),
        "questions": rows,
        "status": ("not_enough_data" if len(attempts) < 4
                   else ("no_questions" if not rows else "completed")),
    }


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x <= 0 or var_y <= 0:
        # A question nobody got right (or everyone did) cannot
        # discriminate — say so rather than dividing by zero.
        return None
    return cov / (var_x ** 0.5 * var_y ** 0.5)
