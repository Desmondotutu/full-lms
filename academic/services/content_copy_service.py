"""
Copy Content between courses (P3 B2 — Blackboard "Copy Content").

Copies *selected* modules and/or content items from a source course into a
target course. Modules/content belong to the Course (not the offering), so
both sides are courses; the offering-to-term rollover stays in
``course_copy_service``.

Semantics (deliberate, and surfaced in the API response):

* **Deep copy, new ids.** Items and their ContentBlocks are duplicated
  (``content_json`` deep-copied); an uploaded ``document`` file is copied to
  a new file so editing/replacing one side never touches the other. The
  LOR link (``learning_object``) and Content Collection provenance are NOT
  carried over — the copy is a materialised, independent item, not a live
  link back to the repository.
* **Visibility is preserved** (``is_published`` copied as-is, release/hide
  windows copied verbatim). The caller is staff on both courses and picked
  the items explicitly; silently unpublishing would surprise them in the
  opposite direction. (The whole-offering copy unpublishes because it
  creates a draft section for a future term — a different act.)
* **Structure/order preserved, appended.** Copied root modules land after
  the target's existing root modules in source order; nested folders keep
  their parent chain (a selected module brings its whole subtree). Items
  selected without their module land in a target module of the same title
  (created at the end if absent), appended after its existing items.
* **Title collisions** (``unique_together (course, title)``) get a
  ``" (copy)"`` / ``" (copy 2)"`` suffix rather than failing the copy.
"""

import copy as _copy
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max

from academic.models import ContentBlock, ContentItem, Course, CourseModule


@dataclass
class ContentCopyResult:
    source_course_id: int
    target_course_id: int
    modules_copied: int = 0
    content_items_copied: int = 0
    blocks_copied: int = 0
    module_id_map: dict = field(default_factory=dict)
    content_item_id_map: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)


def _unique_title(course, title, taken):
    """First free variant of ``title`` in ``course`` (``taken`` = titles
    already claimed by this copy, so two same-titled sources suffix too)."""
    candidate = title
    n = 1
    while candidate in taken or CourseModule.objects.filter(
        course=course, title=candidate
    ).exists():
        n += 1
        candidate = f"{title} (copy)" if n == 2 else f"{title} (copy {n - 1})"
    taken.add(candidate)
    return candidate


def _next_order(qs):
    return (qs.aggregate(m=Max("order"))["m"] or 0) + 1


def _copy_item(item, target_module, order, result):
    """Duplicate one ContentItem (+ blocks) into ``target_module``."""
    document = None
    if item.document:
        try:
            item.document.open("rb")
            try:
                document = ContentFile(item.document.read())
            finally:
                item.document.close()
            document.name = item.document.name.rsplit("/", 1)[-1]
        except Exception:
            # A missing/unreadable source file must not sink the whole copy;
            # share the reference (the pre-existing course-copy behaviour)
            # and say so.
            document = item.document
            result.warnings.append(
                f"Document for '{item.title}' could not be duplicated; "
                "the copy references the original file."
            )
    new_item = ContentItem.objects.create(
        module=target_module,
        title=item.title,
        content_type=item.content_type,
        order=order,
        duration_minutes=item.duration_minutes,
        body=item.body,
        video_url=item.video_url,
        external_url=item.external_url,
        document=document,
        activity_reference=item.activity_reference,
        source_provider=item.source_provider,
        source_mime_type=item.source_mime_type,
        # learning_object / source_collection_file deliberately dropped:
        # the copy is independent, not a live link (see module docstring).
        is_published=item.is_published,
        release_at=item.release_at,
        hide_at=item.hide_at,
        is_formative=item.is_formative,
    )
    result.content_items_copied += 1
    result.content_item_id_map[item.id] = new_item.id
    for block in ContentBlock.objects.filter(content_item=item).order_by("order", "id"):
        ContentBlock.objects.create(
            content_item=new_item,
            block_type=block.block_type,
            order=block.order,
            content_json=_copy.deepcopy(block.content_json),
        )
        result.blocks_copied += 1
    return new_item


def copy_content(
    *,
    source_course: Course,
    target_course: Course,
    module_ids=(),
    content_item_ids=(),
) -> ContentCopyResult:
    """Copy the selected modules/items from ``source_course`` to ``target_course``.

    Raises ValidationError when nothing is selected or an id does not belong
    to the source course (a foreign id is a caller error, never silently
    dropped — the summary must account for everything they ticked).
    """
    module_ids = list(dict.fromkeys(int(i) for i in (module_ids or [])))
    content_item_ids = list(dict.fromkeys(int(i) for i in (content_item_ids or [])))
    if not module_ids and not content_item_ids:
        raise ValidationError("Select at least one module or content item to copy.")

    source_modules = {
        m.id: m
        for m in CourseModule.objects.filter(course=source_course).order_by("order", "id")
    }
    unknown_modules = [i for i in module_ids if i not in source_modules]
    if unknown_modules:
        raise ValidationError(
            f"Modules {unknown_modules} do not belong to the source course."
        )
    selected_items = list(
        ContentItem.objects.filter(pk__in=content_item_ids)
        .select_related("module")
        .order_by("module__order", "order", "id")
    )
    found_item_ids = {i.id for i in selected_items}
    unknown_items = [i for i in content_item_ids if i not in found_item_ids]
    foreign_items = [
        i.id for i in selected_items if i.module.course_id != source_course.id
    ]
    if unknown_items or foreign_items:
        raise ValidationError(
            f"Content items {unknown_items + foreign_items} do not belong "
            "to the source course."
        )

    # A selected module brings its subtree (folders nest via parent).
    children = {}
    for m in source_modules.values():
        if m.parent_id:
            children.setdefault(m.parent_id, []).append(m)
    to_copy = {}  # id -> module, insertion order = copy order
    stack = [source_modules[i] for i in module_ids]
    # Process roots in source order, parents before children.
    stack.sort(key=lambda m: (m.order, m.id))
    queue = list(stack)
    while queue:
        module = queue.pop(0)
        if module.id in to_copy:
            continue
        to_copy[module.id] = module
        queue.extend(sorted(children.get(module.id, []), key=lambda m: (m.order, m.id)))

    result = ContentCopyResult(
        source_course_id=source_course.id, target_course_id=target_course.id,
    )

    with transaction.atomic():
        taken_titles = set()
        # Root copies append after the target's existing roots; nested
        # copies keep their relative order under the copied parent.
        root_order = _next_order(
            CourseModule.objects.filter(course=target_course, parent__isnull=True)
        )
        # Sibling order counters keyed by new parent id (None = root).
        sibling_order = {}
        new_modules = {}
        for module in to_copy.values():
            new_parent = new_modules.get(module.parent_id)
            if new_parent is not None:
                if new_parent.id not in sibling_order:
                    sibling_order[new_parent.id] = _next_order(
                        CourseModule.objects.filter(parent=new_parent)
                    )
                order = sibling_order[new_parent.id]
                sibling_order[new_parent.id] += 1
            else:
                order = root_order
                root_order += 1
            thumbnail = module.thumbnail or None
            new_module = CourseModule.objects.create(
                course=target_course,
                parent=new_parent,
                title=_unique_title(target_course, module.title, taken_titles),
                description=module.description,
                order=order,
                is_published=module.is_published,
                release_at=module.release_at,
                hide_at=module.hide_at,
                appearance=module.appearance,
                container_type=module.container_type,
                thumbnail=thumbnail,
                forced_sequence=module.forced_sequence,
                progress_tracking_enabled=module.progress_tracking_enabled,
                is_required=module.is_required,
            )
            new_modules[module.id] = new_module
            result.modules_copied += 1
            result.module_id_map[module.id] = new_module.id
            item_order = 1
            for item in ContentItem.objects.filter(module=module).order_by("order", "id"):
                _copy_item(item, new_module, item_order, result)
                item_order += 1

        # Items picked without (or outside) a copied module: land in a
        # same-titled target module, appended after its existing items.
        loose = [i for i in selected_items if i.module_id not in new_modules]
        by_source_module = {}
        for item in loose:
            by_source_module.setdefault(item.module_id, []).append(item)
        for source_module_id, items in by_source_module.items():
            source_module = source_modules[source_module_id]
            target_module = CourseModule.objects.filter(
                course=target_course, title=source_module.title,
            ).first()
            if target_module is None:
                target_module = CourseModule.objects.create(
                    course=target_course,
                    title=_unique_title(
                        target_course, source_module.title, taken_titles,
                    ),
                    description=source_module.description,
                    order=root_order,
                    is_published=source_module.is_published,
                    container_type=source_module.container_type,
                    is_required=source_module.is_required,
                )
                root_order += 1
                result.modules_copied += 1
                result.module_id_map[source_module_id] = target_module.id
            item_order = _next_order(
                ContentItem.objects.filter(module=target_module)
            )
            for item in items:
                _copy_item(item, target_module, item_order, result)
                item_order += 1

    return result
