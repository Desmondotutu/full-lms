"""Signals that keep unified Activity placement rows in sync."""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from academic.models import (
    Activity,
    Assignment,
    AvailabilityNode,
    Choice,
    ContentItem,
    CourseBook,
    CourseFolder,
    CourseLabel,
    CoursePage,
    CourseSection,
    Feedback,
    Lesson,
)


@receiver(post_save, sender=ContentItem)
def content_item_placement(sender, instance, **kwargs):
    from academic.services.course_delivery_service import ensure_activity_for_content_item
    ensure_activity_for_content_item(instance)


@receiver(post_save, sender=Assignment)
def assignment_placement(sender, instance, **kwargs):
    from academic.services.course_delivery_service import ensure_activity_for_assignment
    ensure_activity_for_assignment(instance)
    # Every assignment owns a gradebook column from creation, so the
    # gradebook shows it before (and after) grading.
    from academic.services.assignment_service import ensure_grade_component
    ensure_grade_component(instance)


@receiver(post_save, sender=Lesson)
def lesson_placement(sender, instance, **kwargs):
    from academic.services.course_delivery_service import ensure_activity_for_lesson
    ensure_activity_for_lesson(instance)


@receiver(post_save, sender=Choice)
def choice_placement(sender, instance, **kwargs):
    from academic.services.course_delivery_service import ensure_activity_for_choice
    ensure_activity_for_choice(instance)


@receiver(post_save, sender=Feedback)
def feedback_placement(sender, instance, **kwargs):
    from academic.services.course_delivery_service import ensure_activity_for_feedback
    ensure_activity_for_feedback(instance)


def _register_content_resource(sender, activity_type):
    def handler(sender, instance, **kwargs):
        from academic.services.course_delivery_service import (
            ensure_activity_for_content_resource,
        )
        ensure_activity_for_content_resource(instance, activity_type)
    post_save.connect(handler, sender=sender, weak=False,
                      dispatch_uid=f"placement-{activity_type}")


for _model, _activity_type in (
    (CoursePage, "page"),
    (CourseLabel, "label"),
    (CourseFolder, "folder"),
    (CourseBook, "book"),
):
    _register_content_resource(_model, _activity_type)


def _assignment_deadline_sync(sender, instance, **kwargs):
    from academic.services.calendar_sync_service import sync_assignment_deadline
    sync_assignment_deadline(instance)


def _lesson_deadline_sync(sender, instance, **kwargs):
    from academic.services.calendar_sync_service import sync_lesson_deadline
    sync_lesson_deadline(instance)


def _assignment_deadline_cleanup(sender, instance, **kwargs):
    from academic.services.calendar_sync_service import remove_deadline
    remove_deadline(f"assignment:{instance.pk}")


def _lesson_deadline_cleanup(sender, instance, **kwargs):
    from academic.services.calendar_sync_service import remove_deadline
    remove_deadline(f"lesson:{instance.pk}")


post_save.connect(_assignment_deadline_sync, sender=Assignment,
                  weak=False, dispatch_uid="deadline-assignment")
post_save.connect(_lesson_deadline_sync, sender=Lesson,
                  weak=False, dispatch_uid="deadline-lesson")
post_delete.connect(_assignment_deadline_cleanup, sender=Assignment,
                    weak=False, dispatch_uid="deadline-assignment-delete")
post_delete.connect(_lesson_deadline_cleanup, sender=Lesson,
                    weak=False, dispatch_uid="deadline-lesson-delete")


@receiver(post_delete, sender=ContentItem)
def content_item_cleanup(sender, instance, **kwargs):
    AvailabilityNode.objects.filter(
        owner_type="content_item", owner_id=instance.pk,
    ).delete()


@receiver(post_delete, sender=Activity)
def activity_cleanup(sender, instance, **kwargs):
    AvailabilityNode.objects.filter(
        owner_type="activity", owner_id=instance.pk,
    ).delete()


@receiver(post_delete, sender=CourseSection)
def section_cleanup(sender, instance, **kwargs):
    AvailabilityNode.objects.filter(
        owner_type="section", owner_id=instance.pk,
    ).delete()


# ── SCORM -> gradebook columns (P2 item 7, audit C6) ─────────────────────────
# A package lives on a Course, columns on its Offerings: whichever side is
# created second ensures the column. Idempotent (see scorm_gradebook_service).

def _scorm_package_gradebook_columns(sender, instance, **kwargs):
    from academic.services.scorm_gradebook_service import (
        ensure_components_for_package,
    )
    ensure_components_for_package(instance)


def _offering_scorm_gradebook_columns(sender, instance, created, **kwargs):
    if not created:
        return
    from academic.services.scorm_gradebook_service import (
        ensure_components_for_offering,
    )
    ensure_components_for_offering(instance)


from academic.models import CourseOffering as _CourseOffering  # noqa: E402
from academic.models.integrations import SCORMPackage as _SCORMPackage  # noqa: E402

post_save.connect(_scorm_package_gradebook_columns, sender=_SCORMPackage,
                  weak=False, dispatch_uid="scorm-gradebook-package")
post_save.connect(_offering_scorm_gradebook_columns, sender=_CourseOffering,
                  weak=False, dispatch_uid="scorm-gradebook-offering")
