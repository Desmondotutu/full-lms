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
  published (and notified) through the announcement service.

Other kinds keep the old behaviour (status flip only) — in particular
assessment drafts are *not* turned into question banks here; that was
not in scope and inventing it would bypass the assessment authoring
rules.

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
"""
from __future__ import annotations

import html

from django.db import transaction


class MaterialiseRefused(Exception):
    """The draft cannot be materialised; publish must not proceed."""

    def __init__(self, detail: str, *, code: str = "not_materialisable"):
        super().__init__(detail)
        self.detail = detail
        self.code = code


MATERIALISED_KINDS = ("course_design", "announcement")


def validate(draft) -> None:
    """Pre-flight, run by ``drafts.publish`` *outside* its transaction
    so a refusal is audited like every other refused transition."""
    if draft.kind not in MATERIALISED_KINDS:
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
    validate(draft)
    existing = (draft.target or {}).get("materialised")
    if isinstance(existing, dict) and existing.get("draft_id") == draft.pk:
        return existing
    if draft.kind == "course_design":
        record = _materialise_course_design(draft)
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
