"""
Publishing materialises (P2 item 8, audit C11).

Before this module, ``ai.drafts.publish`` only flipped a status: an
approved course design never became modules/content a student could
open, and the audit called that out. Now publishing is still the same
human gate (approve, then publish — unchanged), but the publish act
writes the thing:

* ``course_design`` -> ``CourseModule`` + ``ContentItem`` rows in the
  target offering's course;
* ``announcement`` -> an ``academic.Announcement`` on the offering,
  published (and notified) through the announcement service;
* ``assessment`` **with a target question bank**
  (``target={"target": "question_bank", "category_id": …}``, set by the
  generator API) -> real *draft* questions in that bank category:
  ``Question`` + ``QuestionBankEntry`` + ``QuestionVersion`` (+
  ``ObjectiveAnswerKey``), mirroring the ``POST /questions/`` authoring
  shapes exactly, plus a ``Rubric``/``RubricCriterion`` set. Draft
  status on purpose: publish is the AI gate, but a question still goes
  through the bank's own publish step before a student can be served it.

Assessment drafts *without* a target category, and all other kinds,
keep the old behaviour (status flip only).

Mapping (course design body, as validated by ``ai.design``)::

    {title, summary, outcomes: [{text, bloom}],
     modules: [{title, week, summary, outcomes: [text, ...],
                items?: [{title, body|summary, url?}]}]}

* one ``CourseModule`` per design module (title, summary as
  description, week as order), published — publish is the gate, so
  what it creates is student-visible, still AI-labelled via the draft;
* a "Course overview & outcomes" rich-text item in the first module
  carrying the course summary and every outcome with its Bloom level
  (the course's own ``learning_objectives`` is never overwritten);
* an "Overview" rich-text item per module carrying its summary and
  the outcomes it cites;
* optional nested ``items`` (an instructor may add them while revising
  the draft) become rich-text items, or external-link items when they
  carry a ``url``.

Idempotent / republish-safe: every created item is stamped
``activity_reference="ai-draft:<draft_id>:<slot>"`` and modules are
matched on the model's own ``(course, title)`` uniqueness, so running
materialisation twice — or publishing a revised draft whose modules
already exist — creates no duplicates. The result (module/item/
announcement ids) is recorded on ``draft.target["materialised"]`` and
returned to the caller; a second run returns the recorded ids.

Assessment questions carry the same idea on the bank entry:
``idnumber="ai-draft:<root_draft_id>:<slot>"`` (root = the head of the
revision chain), so a revised draft publishing after an earlier
version materialised reuses those questions instead of duplicating
them. Reuse is by slot: revised wording at an already-materialised
slot does **not** rewrite the bank question — the instructor edits the
draft question in the bank, where versioning already handles it.
"""

from __future__ import annotations

import html
import re
from decimal import Decimal, InvalidOperation

from django.db import transaction


class MaterialiseRefused(Exception):
    """The draft cannot be materialised; publish must not proceed."""

    def __init__(self, detail: str, *, code: str = "not_materialisable"):
        super().__init__(detail)
        self.detail = detail
        self.code = code


MATERIALISED_KINDS = ("course_design", "announcement", "assessment")


def _target_category_id(draft):
    target = draft.target if isinstance(draft.target, dict) else {}
    category_id = target.get("category_id")
    return category_id if category_id not in (None, "") else None


def _validate_assessment(draft) -> None:
    # No target bank: historical status-only publish, nothing to check.
    if _target_category_id(draft) is None:
        return
    from assessment.models import QuestionCategory

    try:
        category_pk = int(_target_category_id(draft))
    except (TypeError, ValueError):
        raise MaterialiseRefused(
            "The draft's target question-bank category is not a valid id.",
            code="bad_target_category",
        )
    category = QuestionCategory.objects.filter(pk=category_pk).first()
    if category is None:
        raise MaterialiseRefused(
            "The target question-bank category no longer exists, so "
            "there is nowhere to materialise these questions.",
            code="target_category_missing",
        )
    if not category.is_active:
        raise MaterialiseRefused(
            "The target question-bank category is inactive, so "
            "questions cannot be materialised into it.",
            code="target_category_inactive",
        )
    body = draft.body if isinstance(draft.body, dict) else {}
    questions = body.get("questions")
    if not isinstance(questions, list) or not questions:
        raise MaterialiseRefused(
            "The assessment draft has no questions to create. Revise "
            "the draft so its body carries a non-empty 'questions' list.",
            code="no_questions",
        )
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict) or not str(
            question.get("prompt") or ""
        ).strip():
            raise MaterialiseRefused(
                f"Question {index} in the assessment draft has no prompt.",
                code="question_without_prompt",
            )


def validate(draft) -> None:
    """Pre-flight, run by ``drafts.publish`` *outside* its transaction
    so a refusal is audited like every other refused transition."""
    if draft.kind not in MATERIALISED_KINDS:
        return
    if draft.kind == "assessment":
        _validate_assessment(draft)
        return
    if draft.course_offering_id is None:
        raise MaterialiseRefused(
            "This draft has no target course offering, so there is "
            "nowhere to publish it into.",
            code="no_target_offering",
        )
    body = draft.body if isinstance(draft.body, dict) else {}
    if draft.kind == "course_design":
        modules = body.get("modules")
        if not isinstance(modules, list) or not modules:
            raise MaterialiseRefused(
                "The course design has no modules to create. Revise "
                "the draft so its body carries a non-empty 'modules' list.",
                code="no_modules",
            )
        for index, module in enumerate(modules, start=1):
            if not isinstance(module, dict) or not str(
                module.get("title") or ""
            ).strip():
                raise MaterialiseRefused(
                    f"Module {index} in the design has no title.",
                    code="module_without_title",
                )
    if draft.kind == "announcement":
        if not str(body.get("title") or "").strip() or not str(
            body.get("body") or ""
        ).strip():
            raise MaterialiseRefused(
                "The announcement draft needs a title and a body.",
                code="announcement_incomplete",
            )


def materialise(*, draft, actor) -> dict | None:
    """
    Write the published thing. Returns the materialised record (also
    stored on ``draft.target``), or ``None`` for kinds that do not
    materialise. Call inside the publish transaction.
    """
    if draft.kind not in MATERIALISED_KINDS:
        return None
    if draft.kind == "assessment" and _target_category_id(draft) is None:
        # No target bank was named at generation time: publish stays
        # the historical status flip, and says so by returning None.
        return None
    validate(draft)
    existing = (draft.target or {}).get("materialised")
    if isinstance(existing, dict) and existing.get("draft_id") == draft.pk:
        return existing
    if draft.kind == "course_design":
        record = _materialise_course_design(draft)
    elif draft.kind == "assessment":
        record = _materialise_assessment(draft, actor)
    else:
        record = _materialise_announcement(draft, actor)
    target = dict(draft.target or {})
    target["materialised"] = record
    draft.target = target
    draft.save(update_fields=["target", "updated_at"])
    return record


# ── Course design ────────────────────────────────────────────────────────────

def _p(text) -> str:
    return f"<p>{html.escape(str(text or '').strip())}</p>" if str(
        text or ""
    ).strip() else ""


def _outcome_list(outcomes) -> str:
    rows = []
    for outcome in outcomes or []:
        if isinstance(outcome, dict):
            text = str(outcome.get("text") or "").strip()
            bloom = str(outcome.get("bloom") or "").strip()
            label = f"{text} ({bloom})" if bloom else text
        else:
            label = str(outcome or "").strip()
        if label:
            rows.append(f"<li>{html.escape(label)}</li>")
    return f"<ul>{''.join(rows)}</ul>" if rows else ""


@transaction.atomic
def _materialise_course_design(draft) -> dict:
    from academic.models import ContentItem, CourseModule

    body = draft.body or {}
    course = draft.course_offering.course
    module_ids: list[int] = []
    item_ids: list[int] = []

    def ensure_item(module, slot: str, *, title: str, order: int,
                    content_type: str = "rich_text", item_body: str = "",
                    external_url: str = ""):
        marker = f"ai-draft:{draft.pk}:{slot}"
        item = ContentItem.objects.filter(
            module=module, activity_reference=marker,
        ).first()
        if item is None:
            item = ContentItem.objects.create(
                module=module, title=title[:255],
                content_type=content_type, order=order,
                body=item_body, external_url=external_url,
                activity_reference=marker, is_published=True,
            )
        item_ids.append(item.pk)
        return item

    for index, spec in enumerate(body.get("modules") or []):
        title = str(spec.get("title") or "").strip()[:255]
        week = spec.get("week")
        order = int(week) if isinstance(week, int) and week > 0 else index + 1
        module, _created = CourseModule.objects.get_or_create(
            course=course, title=title,
            defaults={
                "description": str(spec.get("summary") or ""),
                "order": order,
                "is_published": True,
                "container_type": "learning_module",
            },
        )
        module_ids.append(module.pk)

        item_order = 0
        if index == 0 and (body.get("summary") or body.get("outcomes")):
            ensure_item(
                module, "course-overview",
                title="Course overview & outcomes", order=item_order,
                item_body=(
                    _p(body.get("summary"))
                    + ("<p><strong>Learning outcomes</strong></p>"
                       if body.get("outcomes") else "")
                    + _outcome_list(body.get("outcomes"))
                ),
            )
            item_order += 1
        ensure_item(
            module, f"module-{index}-overview",
            title=f"{title} — overview", order=item_order,
            item_body=(
                _p(spec.get("summary"))
                + ("<p><strong>Outcomes for this module</strong></p>"
                   if spec.get("outcomes") else "")
                + _outcome_list(spec.get("outcomes"))
            ),
        )
        item_order += 1
        for item_index, item_spec in enumerate(
            spec.get("items") or spec.get("lessons")
            or spec.get("content_items") or []
        ):
            if not isinstance(item_spec, dict):
                continue
            item_title = str(item_spec.get("title") or "").strip()
            if not item_title:
                continue
            url = str(item_spec.get("url") or item_spec.get("external_url")
                      or "").strip()
            ensure_item(
                module, f"module-{index}-item-{item_index}",
                title=item_title, order=item_order,
                content_type="link" if url else "rich_text",
                item_body=_p(item_spec.get("body")
                             or item_spec.get("summary") or ""),
                external_url=url,
            )
            item_order += 1

    return {
        "draft_id": draft.pk,
        "kind": "course_design",
        "course_id": course.pk,
        "course_offering_id": draft.course_offering_id,
        "module_ids": module_ids,
        "content_item_ids": item_ids,
    }


# ── Announcement ─────────────────────────────────────────────────────────────

@transaction.atomic
def _materialise_announcement(draft, actor) -> dict:
    from academic.models import Announcement
    from academic.services.announcement_service import publish_now

    body = draft.body or {}
    announcement = Announcement.objects.create(
        tenant_wide=False,
        course_offering=draft.course_offering,
        title=str(body.get("title") or draft.title or "Announcement")[:255],
        body=str(body.get("body") or ""),
        author=actor if getattr(actor, "pk", None) else None,
        is_published=False,
    )
    # Same go-live path as the announcement publish action: stamps the
    # times and notifies enrolled students exactly once.
    publish_now(announcement)
    return {
        "draft_id": draft.pk,
        "kind": "announcement",
        "course_offering_id": draft.course_offering_id,
        "announcement_id": announcement.pk,
    }


# ── Assessment → question bank ──────────────────────────────────────────────
#
# Mapping (assessment body, as validated by ``ai.design``; legacy bodies
# generated before options existed are handled per-question below)::
#
#     {rubric: {criteria: [{name, weight, descriptor}]},
#      questions: [{kind, prompt, bloom, difficulty, outcome,
#                   mark_scheme, marks,
#                   options?: [{id, text}], correct_option_id?}]}
#
# * multiple_choice (valid options + correct id) -> ``mcq_single``,
#   content ``{stem, options: [{id, text, is_correct}], ai_metadata}``
#   and an ``ObjectiveAnswerKey`` ``{selected_option_id}`` with the
#   mark scheme as its explanation — byte-for-byte the shapes the
#   question editor posts to ``POST /questions/``;
# * short_answer / long_answer / problem -> ``essay``, content
#   ``{prompt, ai_metadata}``; the mark scheme rides on an answer-key
#   row with ``correct_answer={}`` (the editor's own convention for
#   manually-marked types), or no key row when there is no scheme;
# * a multiple_choice question whose options/correct id are missing or
#   invalid (a legacy draft, or a hand revision that broke it) is
#   **converted to essay**, never created as a broken ``mcq_single``
#   and never silently dropped; the conversion and its reason are
#   recorded in the materialised record's ``converted`` list and in
#   the version's ``ai_metadata``;
# * the rubric becomes a real ``Rubric`` + ``RubricCriterion`` rows
#   (the model needs no assessment FK), criterion ``max_score`` scaled
#   by weight against the total marks. A body with no usable criteria
#   records ``rubric_id: None`` rather than inventing one.
#
# ``ai_metadata`` (bloom/outcome/mark scheme/provenance) is staff-side
# material: it is stripped by the student-facing question renderers
# alongside ``is_correct``/``explanation``.

_DIFFICULTY_MAP = {
    "introductory": "beginner",
    "intermediate": "intermediate",
    "advanced": "advanced",
}


def _root_draft_id(draft) -> int:
    node = draft
    seen = set()
    while getattr(node, "parent_id", None) and node.parent_id not in seen:
        seen.add(node.pk)
        node = node.parent
    return node.pk


def _marks(value) -> Decimal:
    try:
        marks = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("1")
    if marks <= 0:
        return Decimal("1")
    return min(marks, Decimal("99999.99")).quantize(Decimal("0.01"))


def _title_from_prompt(prompt: str) -> str:
    title = re.sub(r"\s+", " ", str(prompt or "")).strip()
    if len(title) > 200:
        title = title[:197].rstrip() + "…"
    return title or "AI-generated question"


def _valid_mcq(question: dict):
    """(options, correct_id) if this MCQ can become an mcq_single, else
    (None, reason). Mirrors ai.design._mcq_errors without importing the
    generator into the publish path."""
    options = question.get("options")
    if not isinstance(options, list) or len(options) < 2:
        return None, "multiple_choice without at least two options"
    cleaned, ids = [], []
    for option in options:
        if not isinstance(option, dict):
            return None, "multiple_choice with a non-object option"
        option_id = option.get("id")
        text = str(option.get("text") or "").strip()
        if option_id is None or not str(option_id).strip() or not text:
            return None, "multiple_choice with an option missing id or text"
        ids.append(str(option_id))
        cleaned.append({"id": str(option_id), "text": text})
    if len(ids) != len(set(ids)):
        return None, "multiple_choice with duplicate option ids"
    correct = question.get("correct_option_id")
    if correct is None or str(correct) not in ids:
        return None, "multiple_choice without a valid correct_option_id"
    for option in cleaned:
        option["is_correct"] = option["id"] == str(correct)
    return (cleaned, str(correct)), None


@transaction.atomic
def _materialise_assessment(draft, actor) -> dict:
    from assessment.models import (
        ObjectiveAnswerKey,
        Question,
        QuestionBankEntry,
        QuestionCategory,
        QuestionVersion,
        Rubric,
        RubricCriterion,
    )

    body = draft.body if isinstance(draft.body, dict) else {}
    category = QuestionCategory.objects.get(pk=int(_target_category_id(draft)))
    owner = draft.requested_by or (
        actor if getattr(actor, "pk", None) else None)
    root_id = _root_draft_id(draft)

    question_ids: list[int] = []
    version_ids: list[int] = []
    entry_ids: list[int] = []
    reused_question_ids: list[int] = []
    converted: list[dict] = []
    total_marks = Decimal("0")

    for slot, spec in enumerate(body.get("questions") or []):
        prompt = str(spec.get("prompt") or "").strip()
        marks = _marks(spec.get("marks"))
        total_marks += marks
        marker = f"ai-draft:{root_id}:{slot}"

        existing_entry = (
            QuestionBankEntry.objects.filter(idnumber=marker)
            .select_related("question").order_by("id").first()
        )
        if existing_entry is not None and existing_entry.question_id:
            # An earlier version of this draft chain already
            # materialised this slot; reuse, do not duplicate.
            version = existing_entry.versions.order_by(
                "-version_number").first()
            question_ids.append(existing_entry.question_id)
            entry_ids.append(existing_entry.pk)
            if version is not None:
                version_ids.append(version.pk)
            reused_question_ids.append(existing_entry.question_id)
            continue

        kind = str(spec.get("kind") or "")
        mark_scheme = str(spec.get("mark_scheme") or "").strip()
        ai_metadata = {
            "ai_draft_id": draft.pk,
            "ai_root_draft_id": root_id,
            "slot": slot,
            "original_kind": kind,
            "bloom": spec.get("bloom") or "",
            "outcome": spec.get("outcome") or "",
            "mark_scheme": mark_scheme,
        }

        mcq, mcq_reason = (None, None)
        if kind == "multiple_choice":
            mcq, mcq_reason = _valid_mcq(spec)
        if mcq is not None:
            options, correct_id = mcq
            question_type = "mcq_single"
            content = {"stem": prompt, "options": options,
                       "ai_metadata": ai_metadata}
            correct_answer = {"selected_option_id": correct_id}
        else:
            question_type = "essay"
            if kind == "multiple_choice":
                # Legacy/broken MCQ: preserve the question as an essay
                # the instructor can convert in the bank, and say so.
                ai_metadata["converted_from"] = "multiple_choice"
                ai_metadata["conversion_reason"] = mcq_reason
                converted.append({"slot": slot, "from": "multiple_choice",
                                  "to": "essay", "reason": mcq_reason})
            content = {"prompt": prompt, "ai_metadata": ai_metadata}
            # Editor convention for manually-marked types: an empty key
            # object exists only to carry the marking guidance.
            correct_answer = {} if mark_scheme else None

        question = Question.objects.create(
            title=_title_from_prompt(prompt),
            question_type=question_type,
            difficulty=_DIFFICULTY_MAP.get(
                str(spec.get("difficulty") or ""), "intermediate"),
            status="draft",
            owner=owner,
        )
        question.categories.set([category])
        entry = QuestionBankEntry.objects.create(
            category=category, question=question, owner=owner,
            idnumber=marker, status="draft", next_version=2,
        )
        version = QuestionVersion.objects.create(
            question=question, bank_entry=entry, version_number=1,
            content=content, points=marks, status="draft",
            published_by=owner,
            change_summary=(
                f"AI-generated from assessment draft {draft.pk} "
                f"(root draft {root_id})")[:500],
        )
        if correct_answer is not None:
            ObjectiveAnswerKey.objects.create(
                question_version=version,
                correct_answer=correct_answer,
                explanation=mark_scheme,
            )
        question_ids.append(question.pk)
        version_ids.append(version.pk)
        entry_ids.append(entry.pk)

    # Rubric: real rows (no assessment FK required), deduplicated on
    # the root-draft marker in the description for the revised-draft
    # path, exactly like the question slots above.
    rubric_id = None
    rubric_criterion_ids: list[int] = []
    criteria = ((body.get("rubric") or {}).get("criteria")
                if isinstance(body.get("rubric"), dict) else None)
    usable = [c for c in criteria or []
              if isinstance(c, dict) and str(c.get("name") or "").strip()]
    if usable:
        rubric_marker = f"[ai-root-draft:{root_id}]"
        rubric = Rubric.objects.filter(
            description__contains=rubric_marker).order_by("id").first()
        if rubric is None:
            rubric = Rubric.objects.create(
                title=(f"AI assessment rubric — {draft.title or 'draft'}"
                       )[:255],
                description=(
                    f"Generated with AI assessment draft {draft.pk} "
                    f"{rubric_marker}"),
                total_max_score=total_marks,
                created_by=owner,
            )
            for order, criterion in enumerate(usable):
                try:
                    weight = Decimal(str(criterion.get("weight") or 0))
                except (InvalidOperation, TypeError, ValueError):
                    weight = Decimal("0")
                RubricCriterion.objects.create(
                    rubric=rubric,
                    name=str(criterion.get("name")).strip()[:255],
                    description=str(criterion.get("descriptor") or ""),
                    max_score=(total_marks * weight).quantize(
                        Decimal("0.01")),
                    weight=weight,
                    sort_order=order,
                )
        rubric_id = rubric.pk
        rubric_criterion_ids = list(
            rubric.criteria.order_by("sort_order", "id")
            .values_list("id", flat=True))

    return {
        "draft_id": draft.pk,
        "kind": "assessment",
        "category_id": category.pk,
        "course_offering_id": draft.course_offering_id,
        "question_ids": question_ids,
        "question_version_ids": version_ids,
        "bank_entry_ids": entry_ids,
        "reused_question_ids": reused_question_ids,
        "converted": converted,
        "rubric_id": rubric_id,
        "rubric_criterion_ids": rubric_criterion_ids,
        "rubric_materialised": rubric_id is not None,
    }
