"""
Sprint 18 — the instructor-side generators: the AI design assistant (I9) and
the assessment generator (I10).

Both produce **structured** content, and that is where the interesting work is.
A free-text generator can be sloppy and still be useful; a generator that is
meant to emit a syllabus or a question bank cannot. So:

**The output is parsed and validated, or it is refused.** :func:`_structured`
extracts a JSON document from the model's reply and checks it against the shape
the caller asked for. A reply that is prose, or JSON with the wrong keys, is a
**409 with the raw reply attached for the instructor to read** — never a
half-applied course outline. A model that returns three modules when twelve were
asked for does not get to decide that the course has three modules.

**Bloom levels and difficulty are vocabulary, not free text.** They are
validated against closed sets. "Bloom level remember-ish" is not a thing that
can be stored in a rubric column and compared across a question bank.

**Everything lands as a draft.** Nothing here writes a module, a question or a
grade. The engine's output is a proposal in
:class:`~ai.ops_models.AIContentDraft` that a human edits, approves and
publishes — the same gate the certificate lifecycle and the tutor summary use.
The generators never call ``drafts.publish``.

**Alignment is explicit.** Questions carry the ``outcome`` they assess. That is
what makes "is this assessment actually aligned to the course outcomes?"
answerable, and it is checked here rather than left to a spreadsheet.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable, Optional

from . import ops
from .drafts import create_draft


# ── Controlled vocabularies ──────────────────────────────────────────────────

BLOOM_LEVELS = [
    "remember", "understand", "apply", "analyse",
    "evaluate", "create",
]

DIFFICULTIES = ["introductory", "intermediate", "advanced"]

QUESTION_KINDS = ["multiple_choice", "short_answer", "long_answer", "problem"]


class GenerationRefused(Exception):
    """
    The model answered, or did not, and the answer is not usable.

    ``status`` is 403 when the *actor* may not do this at all and 409 when the
    request was legitimate but the result was not — the same split as the rest
    of Sprint 18.
    """

    def __init__(self, detail: str, *, code: str = "invalid_generation",
                 remediation=None, raw: str = "", status: int = 409):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status
        self.remediation = remediation or {}
        #: The model's own reply, so an instructor can see *why* it was
        #: rejected instead of being asked to trust a validator.
        self.raw = raw


# ── Prompt templates ─────────────────────────────────────────────────────────

# These are built by plain concatenation rather than ``str.format``. The
# templates *contain* JSON, and JSON is full of braces — ``.format`` would try
# to interpret ``"title": "string"`` as a replacement field and die with
# ``KeyError: '"title"'``. Escaping every brace to survive that is exactly the
# kind of noise that hides a bug, so the braces are left alone and the
# interpolation is done here.

_BLOOM_LIST = " | ".join(BLOOM_LEVELS)
_KIND_LIST = " | ".join(QUESTION_KINDS)
_DIFFICULTY_LIST = " | ".join(DIFFICULTIES)

_COURSE_DESIGN_SCHEMA = """\
{
  "title": "string",
  "summary": "string",
  "outcomes": [
    {"text": "string", "bloom": "one of """ + _BLOOM_LIST + """ "}
  ],
  "modules": [
    {"title": "string", "week": 1, "summary": "string",
     "outcomes": ["an outcome text from the list above"]}
  ]
}"""

_ASSESSMENT_SCHEMA = """\
{
  "rubric": {
    "criteria": [
      {"name": "string", "weight": 0.25, "descriptor": "string"}
    ]
  },
  "questions": [
    {"kind": "one of """ + _KIND_LIST + """",
      "prompt": "string",
      "bloom": "one of """ + _BLOOM_LIST + """",
      "difficulty": "one of """ + _DIFFICULTY_LIST + """",
      "outcome": "the exact text of one of the outcomes below",
      "mark_scheme": "string",
      "marks": 5,
      "options": [{"id": "a", "text": "string"}, {"id": "b", "text": "string"}],
      "correct_option_id": "a"}
  ]
}"""


def course_design_prompt(*, brief: str, weeks: int) -> str:
    return (
        "You are helping an instructor design a course. Read the brief and "
        "produce a course structure as JSON — nothing else, no prose outside "
        "the JSON, no markdown code fences. Start your reply with { and end "
        "it with }.\n\n"
        + _COURSE_DESIGN_SCHEMA + "\n\n"
        + f"Produce exactly {weeks} modules, one per teaching week. Every "
          "module must reference outcomes drawn from the top-level list. Use "
          "only the six Bloom levels listed.\n\nBRIEF\n"
        + brief.strip() + "\n"
    )


def assessment_prompt(*, outcomes: Iterable[str], count: int,
                      difficulty: str, bloom_levels: Iterable[str],
                      kinds: Optional[Iterable[str]] = None) -> str:
    levels = list(bloom_levels or BLOOM_LEVELS)
    prompt = (
        "You are helping an instructor write an assessment, aligned to stated "
        "learning outcomes. Produce JSON — nothing else, no prose outside the "
        "JSON, no markdown code fences. Start your reply with { and end it "
        "with }.\n\n"
        + _ASSESSMENT_SCHEMA + "\n\n"
        + f"Produce exactly {count} questions. Spread them across the Bloom "
          "levels and difficulties given. Every question must name one of the "
          "outcomes below.\n\n"
        + f"Write only questions at '{difficulty}' difficulty, using only these "
          f"Bloom levels: {', '.join(levels)}.\n"
    )
    prompt += (
        "Every multiple_choice question MUST include 'options' (at least two "
        "objects with unique 'id' and non-empty 'text') and "
        "'correct_option_id' naming the id of the one correct option. "
        "Questions of other kinds must omit 'options' and "
        "'correct_option_id'.\n"
    )
    if kinds:
        prompt += f"Use only these question kinds: {', '.join(kinds)}.\n"
    return prompt + "\nOUTCOMES\n" + "\n".join(f"- {o}" for o in outcomes) + "\n"


# ── Structured output ────────────────────────────────────────────────────────

@dataclass
class StructuredResult:
    data: dict
    raw: str
    model_name: str = ""
    provider: str = ""
    degraded: bool = False
    cost: Decimal = Decimal("0")


def _extract_json(text: str) -> Optional[dict]:
    """
    Pull a JSON object out of a reply.

    Delegates to the Sprint-12 helper rather than re-implementing fence
    handling, so "the model wrapped it in ```json" is handled the same way here
    as everywhere else in the app.
    """
    from .services import _extract_json_from_text

    return _extract_json_from_text(text)


def _structured(*, feature: str, prompt: str, actor, course_offering=None,
                model=None, require_keys: Iterable[str] = (),
                require_count: Optional[tuple[str, int]] = None) -> StructuredResult:
    """
    Generate, parse, validate. Refuse rather than return something unusable.

    ``require_keys`` are top-level keys that must be present; ``require_count``
    is ``(key, n)`` for a list that must hold exactly ``n`` items — the check
    that stops a model deciding a 12-week course is a 3-week course.
    """
    result = ops.generate(
        feature=feature, prompt=prompt, input_content=prompt,
        actor=actor, course_offering=course_offering, model=model,
        # Structured drafts are long; a low output cap truncates the JSON
        # mid-object, which reads as not_json. Ask for headroom — providers
        # that cap lower simply stop at their own limit.
        context={"kwargs": {"max_tokens": 8192}},
    )

    def _refuse(message: str, *, code: str, detail: str):
        # A served-but-unusable reply is a provider failure the operator
        # must see on AI Operations. Without this row, empty_reply /
        # not_json refusals left "Nothing has failed" standing while every
        # generation failed (27 Dec 2026). Logging must never mask the
        # refusal itself, so a logging error is swallowed.
        try:
            ops.log_unusable_reply(
                feature=feature,
                provider=getattr(result, "provider", "") or "",
                model_id=getattr(getattr(result, "model", None),
                                 "model_id", "") or "",
                code=code, detail=detail,
                attempted_chain=getattr(result, "trail", None),
                actor=actor,
                course_offering_id=getattr(course_offering, "pk",
                                           course_offering),
            )
        except Exception:
            pass
        raise GenerationRefused(
            message, code=code, raw=result.text,
            remediation={"action": "retry_or_choose_another_model"},
        )

    data = _extract_json(result.text)
    if data is None:
        from .services import _looks_truncated

        if not (result.text or "").strip():
            _refuse(
                "The model returned an empty reply. Nothing has been "
                "saved — check the provider/gateway, then try again.",
                code="empty_reply",
                detail="model returned empty content "
                       f"(output_tokens="
                       f"{getattr(result, 'output_tokens', '?')})",
            )
        if _looks_truncated(result.text):
            _refuse(
                "The model's reply was cut off before the JSON was "
                "complete. Nothing has been saved — ask for less (fewer "
                "weeks/questions) or try again.",
                code="truncated_json",
                detail="reply cut off before the JSON was complete",
            )
        _refuse(
            "The model did not return a structured result. Nothing has been "
            "saved — the raw reply is attached so you can judge it.",
            code="not_json",
            detail="reply contained no extractable JSON object",
        )

    missing = [k for k in require_keys if k not in data]
    if missing:
        _refuse(
            f"The model's result is missing {', '.join(missing)}. Nothing has "
            f"been saved.",
            code="missing_keys",
            detail=f"result missing keys: {', '.join(missing)}",
        )

    if require_count:
        key, expected = require_count
        items = data.get(key)
        if not isinstance(items, list) or len(items) != expected:
            actual = len(items) if isinstance(items, list) else "nothing"
            _refuse(
                f"Asked for {expected} {key}, the model returned {actual}. "
                f"Nothing has been saved.",
                code="wrong_count",
                detail=f"asked for {expected} {key}, got {actual}",
            )

    return StructuredResult(
        data=data, raw=result.text, model_name=result.model_name,
        provider=result.provider, degraded=result.degraded, cost=result.cost,
    )


# ── Validation ───────────────────────────────────────────────────────────────

def _vocabulary_errors(items: list, *, field_name: str,
                       allowed: Iterable[str]) -> list[str]:
    allowed = set(allowed)
    errors = []
    for index, item in enumerate(items, start=1):
        value = item.get(field_name) if isinstance(item, dict) else None
        if value not in allowed:
            errors.append(f"item {index}: {field_name}={value!r} is not one of "
                          f"{sorted(allowed)}")
    return errors


def validate_course_structure(data: dict, *, weeks: int) -> list[str]:
    """Module count, Bloom levels, and that every module cites a real outcome."""
    errors = []

    modules = data.get("modules")
    if not isinstance(modules, list):
        return ["'modules' must be a list"]
    if len(modules) != weeks:
        errors.append(f"expected {weeks} modules, got {len(modules)}")

    outcomes = data.get("outcomes")
    if not isinstance(outcomes, list) or not outcomes:
        return errors + ["'outcomes' must be a non-empty list"]

    errors += _vocabulary_errors(outcomes, field_name="bloom", allowed=BLOOM_LEVELS)

    known = {o.get("text") for o in outcomes if isinstance(o, dict)}
    for index, module in enumerate(modules, start=1):
        if not isinstance(module, dict):
            errors.append(f"module {index} is not an object")
            continue
        cited = module.get("outcomes") or []
        if not isinstance(cited, list) or not cited:
            errors.append(f"module {index} cites no outcomes")
            continue
        for text in cited:
            if text not in known:
                errors.append(f"module {index} cites an outcome that is not in "
                              f"the course list: {text!r}")
    return errors


def _mcq_errors(question: dict, index: int) -> list[str]:
    """
    A multiple-choice question without options (or without a correct
    option) cannot become a question-bank ``mcq_single`` — publishing it
    would create a broken question. Refuse at generation time, where the
    instructor can simply retry, rather than at publish time.
    """
    options = question.get("options")
    if not isinstance(options, list) or len(options) < 2:
        return [f"question {index} is multiple_choice but has fewer than "
                f"two options"]
    errors = []
    ids = []
    for option in options:
        if not isinstance(option, dict):
            errors.append(f"question {index} has an option that is not an object")
            continue
        option_id = option.get("id")
        if option_id is None or not str(option_id).strip():
            errors.append(f"question {index} has an option with no id")
        else:
            ids.append(str(option_id))
        if not str(option.get("text") or "").strip():
            errors.append(f"question {index} has an option with no text")
    if len(ids) != len(set(ids)):
        errors.append(f"question {index} has duplicate option ids")
    correct = question.get("correct_option_id")
    if correct is None or not str(correct).strip():
        errors.append(f"question {index} is multiple_choice but names no "
                      f"correct_option_id")
    elif str(correct) not in ids:
        errors.append(f"question {index} correct_option_id={correct!r} is not "
                      f"one of its option ids {ids}")
    return errors


def validate_assessment(data: dict, *, count: int,
                        outcomes: list[str]) -> list[str]:
    """Question count, vocabulary, mark weights, and alignment to outcomes."""
    errors = []

    questions = data.get("questions")
    if not isinstance(questions, list):
        return ["'questions' must be a list"]
    if len(questions) != count:
        errors.append(f"expected {count} questions, got {len(questions)}")

    errors += _vocabulary_errors(questions, field_name="kind", allowed=QUESTION_KINDS)
    errors += _vocabulary_errors(questions, field_name="bloom", allowed=BLOOM_LEVELS)
    errors += _vocabulary_errors(questions, field_name="difficulty", allowed=DIFFICULTIES)

    known = set(outcomes)
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict):
            errors.append(f"question {index} is not an object")
            continue
        target = question.get("outcome")
        if target not in known:
            errors.append(f"question {index} is aligned to {target!r}, which is not "
                          f"one of the stated outcomes")
        if not str(question.get("prompt") or "").strip():
            errors.append(f"question {index} has no prompt")
        if question.get("kind") == "multiple_choice":
            errors += _mcq_errors(question, index)

    criteria = (data.get("rubric") or {}).get("criteria")
    if not isinstance(criteria, list) or not criteria:
        errors.append("'rubric.criteria' must be a non-empty list")
    else:
        total = sum(float(c.get("weight") or 0) for c in criteria if isinstance(c, dict))
        if abs(total - 1.0) > 0.01:
            errors.append(f"rubric weights sum to {total:.2f}, not 1.00")

    return errors


# ── Access ───────────────────────────────────────────────────────────────────

def _may_design(actor, course_offering) -> bool:
    """
    Who may generate course material.

    Instructors and staff only. A student with access to the tutor must not be
    able to generate and publish a syllabus.
    """
    from academic.models import TeachingAssignment

    if actor is None or not getattr(actor, "is_authenticated", False):
        return False
    if getattr(actor, "is_superuser", False) or getattr(actor, "is_staff", False):
        return True
    role = getattr(actor, "role", "") or ""
    if role in {"admin", "coordinator", "registrar"}:
        return True
    return TeachingAssignment.objects.filter(
        user=actor, offering=course_offering,
    ).exists()


def _require_designer(actor, course_offering) -> None:
    if not _may_design(actor, course_offering):
        raise GenerationRefused(
            "Only this course's staff may generate AI course material.",
            code="not_a_designer", status=403,
        )


# ── I9: the AI design assistant ──────────────────────────────────────────────

def design_course(*, actor, course_offering, brief: str, weeks: int = 6,
                  title: str = "", model=None) -> "AIContentDraftRef":
    """
    Propose a course structure. Returns a draft, never applies it.

    The draft's ``body`` is the validated proposal and is fully editable — the
    instructor's edits go through :func:`ai.drafts.revise`, which is what makes
    "editable output" a real workflow rather than a comment box.
    """
    _require_designer(actor, course_offering)
    if not (brief or "").strip():
        raise GenerationRefused("Describe the course you want designed.",
                                code="brief_required")
    if not 1 <= int(weeks) <= 20:
        raise GenerationRefused("A course can be between 1 and 20 weeks.",
                                code="weeks_out_of_range")

    prompt = course_design_prompt(brief=brief, weeks=int(weeks))
    result = _structured(
        feature="course_design", prompt=prompt, actor=actor,
        course_offering=course_offering, model=model,
        require_keys=("title", "outcomes", "modules"),
        require_count=("modules", int(weeks)),
    )

    errors = validate_course_structure(result.data, weeks=int(weeks))
    if errors:
        raise GenerationRefused(
            "The proposed structure does not meet the course rules "
            f"({'; '.join(errors[:3])}). Nothing has been saved.",
            code="invalid_structure", raw=result.raw,
            remediation={"action": "revise_the_brief_and_retry"},
        )

    draft = create_draft(
        kind="course_design", actor=actor,
        title=title or result.data.get("title") or "Course design",
        feature="course_design", course_offering=course_offering,
        target={"target": "course_structure"},
        body=result.data, model=None, provider=result.provider,
        model_name=result.model_name,
    )
    return AIContentDraftRef(draft=draft, model_name=result.model_name,
                             provider=result.provider, degraded=result.degraded,
                             cost=result.cost, raw=result.raw)


# ── I10: the assessment generator ────────────────────────────────────────────

def _resolve_category(category_id):
    """
    Resolve the target question-bank category, or refuse before any
    model spend. ``None`` (no target bank) is legitimate: the draft
    then publishes status-only, exactly as before Part B.

    No visibility restriction is invented here: question authoring
    (``POST /questions/``) imposes no category-context check, and the
    actor has already passed :func:`_may_design` for the offering.
    The category must merely exist and be active.
    """
    if category_id is None or category_id == "":
        return None
    from assessment.models import QuestionCategory

    try:
        category_pk = int(category_id)
    except (TypeError, ValueError):
        raise GenerationRefused(
            "'category_id' must be a whole number.",
            code="bad_category", status=400,
        )
    category = QuestionCategory.objects.filter(pk=category_pk).first()
    if category is None:
        raise GenerationRefused(
            "That question-bank category does not exist.",
            code="no_such_category", status=404,
        )
    if not category.is_active:
        raise GenerationRefused(
            "That question-bank category is inactive, so questions "
            "cannot be materialised into it.",
            code="category_inactive", status=400,
        )
    return category


def generate_assessment(*, actor, course_offering, outcomes: list[str],
                        count: int = 5, difficulty: str = "intermediate",
                        bloom_levels: Optional[list[str]] = None,
                        kinds: Optional[list[str]] = None, model=None,
                        category_id=None
                        ) -> "AIContentDraftRef":
    """
    Propose questions and a rubric, aligned to the stated outcomes.

    ``difficulty`` and ``bloom_levels`` are **requests**, not constraints the
    generator silently ignores: they are stated in the prompt, and what came
    back is validated against the closed vocabularies. If the model produced a
    question at the wrong difficulty the draft is refused, because a rubric
    column that quietly disagrees with its own filter is worse than no draft.
    """
    _require_designer(actor, course_offering)
    category = _resolve_category(category_id)
    if not outcomes:
        raise GenerationRefused(
            "Name at least one learning outcome — a question aligned to nothing "
            "is a question you cannot report on.", code="no_outcomes",
        )
    if not 1 <= int(count) <= 50:
        raise GenerationRefused("Ask for between 1 and 50 questions.",
                                code="count_out_of_range")

    bad_levels = [b for b in (bloom_levels or BLOOM_LEVELS) if b not in BLOOM_LEVELS]
    if bad_levels:
        raise GenerationRefused(
            f"{', '.join(bad_levels)} is not a Bloom level.", code="bad_bloom_level",
        )
    if difficulty not in DIFFICULTIES:
        raise GenerationRefused(
            f"'{difficulty}' is not a difficulty.", code="bad_difficulty",
        )

    prompt = assessment_prompt(
        outcomes=outcomes, count=int(count), difficulty=difficulty,
        bloom_levels=bloom_levels, kinds=kinds,
    )

    result = _structured(
        feature="assessment_generation", prompt=prompt, actor=actor,
        course_offering=course_offering, model=model,
        require_keys=("questions", "rubric"),
        require_count=("questions", int(count)),
    )

    errors = validate_assessment(result.data, count=int(count), outcomes=list(outcomes))
    if errors:
        raise GenerationRefused(
            "The proposed assessment does not meet the rules "
            f"({'; '.join(errors[:3])}). Nothing has been saved.",
            code="invalid_assessment", raw=result.raw,
            remediation={"action": "revise_and_retry"},
        )

    draft = create_draft(
        kind="assessment", actor=actor,
        title=f"Assessment — {len(outcomes)} outcome(s)",
        feature="assessment_generation", course_offering=course_offering,
        # With a target bank, approve+publish materialises draft
        # questions into it (ai.materialise); without one, publish
        # remains the historical status flip only.
        target=({"target": "question_bank", "category_id": category.pk}
                if category is not None else {"target": "assessment"}),
        body=result.data, model=None, provider=result.provider,
        model_name=result.model_name,
    )
    return AIContentDraftRef(draft=draft, model_name=result.model_name,
                             provider=result.provider, degraded=result.degraded,
                             cost=result.cost, raw=result.raw)


# ── Announcement generator (C11 completion, optional-but-cheap) ─────────────
# Same pipeline as the course designer: structured output or refusal, lands
# as a draft, and publishing materialises an academic.Announcement
# (ai.materialise). Feature route: ``announcement_generation`` — an admin
# must assign a model to it, exactly like every other feature.

_ANNOUNCEMENT_SCHEMA = """\
{
  "title": "string",
  "body": "string"
}"""


def announcement_prompt(*, brief: str) -> str:
    return (
        "You are helping an instructor write a course announcement. "
        "Produce JSON — nothing else, no prose outside the JSON.\n\n"
        + _ANNOUNCEMENT_SCHEMA + "\n\n"
        + "The title is one short line. The body is plain text, two to "
          "four short paragraphs at most, addressed to the students.\n\nBRIEF\n"
        + brief.strip() + "\n"
    )


def generate_announcement(*, actor, course_offering, brief: str,
                          title: str = "", model=None) -> "AIContentDraftRef":
    """Propose a course announcement. Returns a draft, never posts it."""
    _require_designer(actor, course_offering)
    if not (brief or "").strip():
        raise GenerationRefused("Describe what the announcement should say.",
                                code="brief_required")
    result = _structured(
        feature="announcement_generation",
        prompt=announcement_prompt(brief=brief), actor=actor,
        course_offering=course_offering, model=model,
        require_keys=("title", "body"),
    )
    if not str(result.data.get("title") or "").strip() or not str(
        result.data.get("body") or ""
    ).strip():
        raise GenerationRefused(
            "The proposed announcement has no title or no body. "
            "Nothing has been saved.",
            code="invalid_announcement", raw=result.raw,
            remediation={"action": "revise_the_brief_and_retry"},
        )
    draft = create_draft(
        kind="announcement", actor=actor,
        title=title or result.data.get("title") or "Announcement",
        feature="announcement_generation", course_offering=course_offering,
        target={"target": "announcement"},
        body=result.data, model=None, provider=result.provider,
        model_name=result.model_name,
    )
    return AIContentDraftRef(draft=draft, model_name=result.model_name,
                             provider=result.provider, degraded=result.degraded,
                             cost=result.cost, raw=result.raw)


# ── Return value ─────────────────────────────────────────────────────────────

@dataclass
class AIContentDraftRef:
    """
    What a generator returns: the draft **plus** how it was produced.

    The model name and the provider are needed for the student-facing label, and
    ``degraded`` is needed so the UI can say "drafted by the fallback model"
    rather than implying the primary was used.
    """

    draft: Any
    model_name: str = ""
    provider: str = ""
    degraded: bool = False
    cost: Decimal = Decimal("0")
    raw: str = ""

    @property
    def body(self) -> dict:
        return self.draft.body

    @property
    def draft_id(self) -> int:
        return self.draft.pk


# ── I11: the model selector ──────────────────────────────────────────────────

@dataclass
class ModelOption:
    """One admin-approved model an instructor may pick for a task."""

    model: Any
    recommended: bool = False
    reason: str = ""
    estimated_cost: Decimal = Decimal("0")
    priority: int = 1

    @property
    def pk(self):
        return self.model.pk

    @property
    def display_name(self) -> str:
        return self.model.display_name

    @property
    def provider(self) -> str:
        return self.model.provider


def available_models(*, feature: str, estimate_tokens: int = 2000) -> list[ModelOption]:
    """
    The models an instructor may choose from for ``feature``.

    Exactly the models on the feature's route chain — the selector must not
    offer a model the engine would refuse, and the engine must not use a model
    the selector hid. One source of truth for "may this model serve this
    feature".

    The **first** route is the recommendation, and the reason says why: cost and
    latency come from the registry, so the hint is derived rather than
    hand-written and cannot drift from the model card.
    """
    from .ops import route_chain

    chain = route_chain(feature)
    options: list[ModelOption] = []
    for index, route in enumerate(chain):
        reason = ""
        if index == 0:
            reason = "Recommended — primary route for this feature."
        else:
            reason = f"Fallback {index} — used when the primary is unavailable."
        options.append(ModelOption(
            model=route.model, recommended=(index == 0), reason=reason,
            priority=route.priority,
            estimated_cost=estimate_cost_for(route.model, estimate_tokens),
        ))
    return options


def estimate_cost_for(model, tokens: int = 2000) -> Decimal:
    """
    A token-usage preview for the selector.

    Deliberately an **upper** estimate — three quarters input, one quarter
    output — because a preview that under-predicts is worse than no preview: it
    makes the expensive option look cheap. The real figure comes from
    :class:`~ai.ops_models.AIBudget` at call time; this is for choosing.
    """
    tokens = max(0, int(tokens or 0))
    input_tokens = int(tokens * 0.75)
    output_tokens = tokens - input_tokens
    return (
        Decimal(model.cost_per_1k_input_tokens or 0) * input_tokens / 1000
        + Decimal(model.cost_per_1k_output_tokens or 0) * output_tokens / 1000
    ).quantize(Decimal("0.000001"))