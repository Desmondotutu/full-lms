"""
Course copy service (TG-6.2).

Duplicates a course's teaching structure — modules, content items and
assessment components — into a new offering of the same course (typically a
new term/section). Enrollments, grades and chat history are never copied:
those belong to the source offering's students, not the course design.

Used by POST /api/course-copy/ (CourseCopyViewSet) and unit-testable directly.
"""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction

from academic.models import (
    AssessmentComponent,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    Term,
)


@dataclass
class CopyResult:
    source_offering_id: int
    target_offering_id: int
    modules_copied: int = 0
    content_items_copied: int = 0
    assessment_components_copied: int = 0
    dates_shifted: int = 0
    warnings: list[str] = field(default_factory=list)


def compute_date_shift(
    *,
    source_term: Term,
    target_term: Term,
) -> int:
    """Suggested-feature 4.2: smart date-shift offset in days.

    Aligns the source term's first day with the target term's first day, so
    module release dates and other dated content land in the same week of the
    new term automatically.
    """
    return (target_term.start_date - source_term.start_date).days


def copy_course(
    *,
    source_offering: CourseOffering,
    target_term: Term,
    section: str = "",
    target_course: Course | None = None,
    actor=None,
    shift_dates: bool = True,
    shift_days: int | None = None,
) -> tuple[CourseOffering, CopyResult]:
    """
    Copy `source_offering` into a new offering in `target_term`.

    Args:
        source_offering: The offering to duplicate.
        target_term: Term the new offering is scheduled in.
        section: Section code; defaults to the source's section.
        target_course: Defaults to the source course (copy within course).
        actor: User performing the copy (for audit metadata).
        shift_dates: When True (default), dated content is shifted by the
            offset between the two terms' start dates (suggested-feature 4.2
            smart date shifting). Content dates are copied verbatim only when
            False.
        shift_days: Explicit override for the shift offset in days; when None
            the offset is computed from the terms.

    Returns:
        (new CourseOffering, CopyResult summary).

    Raises:
        DjangoValidationError: If the (course, term, section) combination
            already exists.
    """
    course = target_course or source_offering.course
    section = section or source_offering.section

    if CourseOffering.objects.filter(
        course=course, term=target_term, section=section
    ).exists():
        raise DjangoValidationError(
            f"{course.code} section {section} already exists in "
            f"{target_term.code}. Choose a different section."
        )

    # Suggested-feature 4.2: date-shift offset (explicit override wins).
    offset_days = (
        shift_days
        if shift_days is not None
        else compute_date_shift(
            source_term=source_offering.term, target_term=target_term,
        )
    )
    if not shift_dates:
        offset_days = 0

    def _shift(value):
        """Shift a date/datetime by offset_days; None passes through."""
        from datetime import timedelta
        from django.utils import timezone as dj_tz

        if value is None or offset_days == 0:
            return value
        result = value + timedelta(days=offset_days)
        # DateTimeFields are aware; a shifted aware datetime must stay aware.
        if dj_tz.is_aware(value) and hasattr(result, "tzinfo") and result.tzinfo is None:
            result = dj_tz.make_aware(result)
        return result

    with transaction.atomic():
        new_offering = CourseOffering.objects.create(
            course=course,
            term=target_term,
            section=section,
            instructor=(
                actor
                if actor is not None
                and actor.role in ("instructor", "institution_admin")
                else source_offering.instructor
            ),
            status="draft",
            capacity=source_offering.capacity,
            waitlist_capacity=source_offering.waitlist_capacity,
            schedule_days=source_offering.schedule_days,
            schedule_start_time=source_offering.schedule_start_time,
            schedule_end_time=source_offering.schedule_end_time,
            location=source_offering.location,
        )

        result = CopyResult(
            source_offering_id=source_offering.id,
            target_offering_id=new_offering.id,
        )

        # Modules & content belong to the COURSE, not the offering. When
        # copying within the same course (term rollover) the content is
        # already shared — only offering-scoped data is duplicated. Modules
        # are only copied when the target is a different course.
        if target_course is not None and target_course.id != source_offering.course_id:
            # Parents are remapped after all modules exist: a child may be
            # copied before its parent, and "unlimited nesting" means the
            # copy cannot assume parents sort before children by ``order``.
            old_to_new = {}
            for module in CourseModule.objects.filter(
                course=source_offering.course
            ).order_by("order"):
                new_module = CourseModule.objects.create(
                    course=target_course,
                    title=module.title,
                    description=module.description,
                    order=module.order,
                    is_published=False,  # copied modules start unpublished
                    is_required=module.is_required,
                )
                old_to_new[module.pk] = new_module.pk
                result.modules_copied += 1
                for item in ContentItem.objects.filter(module=module).order_by("order"):
                    release = _shift(item.release_at)
                    hide = _shift(item.hide_at)
                    ContentItem.objects.create(
                        module=new_module,
                        title=item.title,
                        content_type=item.content_type,
                        order=item.order,
                        duration_minutes=item.duration_minutes,
                        body=item.body,
                        video_url=item.video_url,
                        external_url=item.external_url,
                        document=item.document,
                        activity_reference=item.activity_reference,
                        release_at=release,
                        hide_at=hide,
                        is_published=False,
                    )
                    result.content_items_copied += 1
                    result.dates_shifted += 1 if (release or hide) else 0

            for old_module_id, new_module_id in old_to_new.items():
                old_module = CourseModule.objects.filter(pk=old_module_id).first()
                if old_module is None or old_module.parent_id is None:
                    continue
                new_parent_id = old_to_new.get(old_module.parent_id)
                if new_parent_id is None:
                    continue
                CourseModule.objects.filter(pk=new_module_id).update(
                    parent_id=new_parent_id,
                )

        # Assessment components belong to the offering, not the course.
        for comp in AssessmentComponent.objects.filter(
            course_offering=source_offering
        ).order_by("order"):
            AssessmentComponent.objects.create(
                course_offering=new_offering,
                name=comp.name,
                description=comp.description,
                max_score=comp.max_score,
                weight=comp.weight,
                order=comp.order,
            )
            result.assessment_components_copied += 1

        if target_course is None or target_course.id == source_offering.course_id:
            result.warnings.append(
                "Same-course copy: modules and content items are shared at the "
                "course level and were not duplicated. Only the offering shell "
                "and assessment components were copied."
            )
        elif not result.modules_copied:
            result.warnings.append(
                "Source course has no modules; nothing but the offering shell was copied."
            )

    return new_offering, result
