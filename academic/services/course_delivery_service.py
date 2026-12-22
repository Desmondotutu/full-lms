"""Helpers for Moodle-style course sections and unified activity placement."""
from academic.models import Activity, CourseSection


def ensure_default_section(course):
    """Return the course's first section, creating a General section if none."""
    section = CourseSection.objects.filter(course=course).order_by("order", "id").first()
    if section is None:
        section = CourseSection.objects.create(
            course=course, title="General", order=0, is_visible=True,
        )
    return section


def ensure_activity_for_content_item(item):
    """Create or refresh the Activity placement for a ContentItem."""
    section = None
    activity = Activity.objects.filter(content_item=item).first()
    if activity is not None:
        changed = []
        if activity.course_id != item.module.course_id:
            activity.course = item.module.course
            changed.append("course")
        if item.title and activity.title != item.title:
            activity.title = item.title
            changed.append("title")
        if activity.release_at != item.release_at:
            activity.release_at = item.release_at
            changed.append("release_at")
        if activity.hide_at != item.hide_at:
            activity.hide_at = item.hide_at
            changed.append("hide_at")
        if changed:
            activity.save(update_fields=changed + ["updated_at"])
        return activity
    section = ensure_default_section(item.module.course)
    return Activity.objects.create(
        course=item.module.course,
        section=section,
        activity_type="content_item",
        content_item=item,
        title=item.title,
        order=item.order,
        is_visible=item.is_published,
        release_at=item.release_at,
        hide_at=item.hide_at,
        completion_mode="manual",
    )


def ensure_activity_for_assignment(assignment):
    """Create or refresh the Activity placement for an Assignment."""
    course = assignment.offering.course
    activity = Activity.objects.filter(assignment=assignment).first()
    if activity is not None:
        changed = []
        if activity.course_id != course.id:
            activity.course = course
            changed.append("course")
        if assignment.title and activity.title != assignment.title:
            activity.title = assignment.title
            changed.append("title")
        if activity.is_visible != assignment.is_published:
            activity.is_visible = assignment.is_published
            changed.append("is_visible")
        if changed:
            activity.save(update_fields=changed + ["updated_at"])
        return activity
    section = ensure_default_section(course)
    return Activity.objects.create(
        course=course,
        section=section,
        activity_type="assignment",
        assignment=assignment,
        title=assignment.title,
        order=0,
        is_visible=assignment.is_published,
        completion_mode="manual",
    )


def ensure_activity_for_lesson(lesson):
    """Create or refresh the Activity placement for a Lesson."""
    course = lesson.offering.course
    visible = lesson.status == "published"
    activity = Activity.objects.filter(lesson=lesson).first()
    if activity is not None:
        changed = []
        if activity.course_id != course.id:
            activity.course = course
            changed.append("course")
        if lesson.title and activity.title != lesson.title:
            activity.title = lesson.title
            changed.append("title")
        if activity.is_visible != visible:
            activity.is_visible = visible
            changed.append("is_visible")
        if changed:
            activity.save(update_fields=changed + ["updated_at"])
        return activity
    section = ensure_default_section(course)
    return Activity.objects.create(
        course=course,
        section=section,
        activity_type="lesson",
        lesson=lesson,
        title=lesson.title,
        order=0,
        is_visible=visible,
        completion_mode="manual",
    )


def ensure_activity_for_choice(choice):
    """Create or refresh the Activity placement for a Choice."""
    course = choice.offering.course
    activity = Activity.objects.filter(choice=choice).first()
    if activity is not None:
        changed = []
        if activity.course_id != course.id:
            activity.course = course
            changed.append("course")
        if choice.title and activity.title != choice.title:
            activity.title = choice.title
            changed.append("title")
        if activity.is_visible != choice.is_published:
            activity.is_visible = choice.is_published
            changed.append("is_visible")
        if changed:
            activity.save(update_fields=changed + ["updated_at"])
        return activity
    section = ensure_default_section(course)
    return Activity.objects.create(
        course=course,
        section=section,
        activity_type="choice",
        choice=choice,
        title=choice.title,
        order=0,
        is_visible=choice.is_published,
        completion_mode="auto" if choice.completion_submit else "manual",
    )


def place_choice(choice, section):
    """Move a Choice placement into ``section`` (same course) at the end."""
    if section.course_id != choice.offering.course_id:
        raise ValueError("The section must belong to the choice's course.")
    activity = ensure_activity_for_choice(choice)
    if activity.section_id == section.id:
        return activity
    last = (
        Activity.objects.filter(course_id=activity.course_id, section=section)
        .exclude(pk=activity.pk)
        .order_by("-order")
        .first()
    )
    activity.section = section
    activity.order = (last.order + 1) if last else 0
    activity.save(update_fields=["section", "order", "updated_at"])
    return activity


def ensure_activity_for_feedback(feedback):
    """Create or refresh the Activity placement for a Feedback."""
    course = feedback.offering.course
    activity = Activity.objects.filter(feedback=feedback).first()
    if activity is not None:
        changed = []
        if activity.course_id != course.id:
            activity.course = course
            changed.append("course")
        if feedback.title and activity.title != feedback.title:
            activity.title = feedback.title
            changed.append("title")
        if activity.is_visible != feedback.is_published:
            activity.is_visible = feedback.is_published
            changed.append("is_visible")
        if changed:
            activity.save(update_fields=changed + ["updated_at"])
        return activity
    section = ensure_default_section(course)
    return Activity.objects.create(
        course=course,
        section=section,
        activity_type="feedback",
        feedback=feedback,
        title=feedback.title,
        order=0,
        is_visible=feedback.is_published,
        completion_mode="auto" if feedback.completion_submit else "manual",
    )


def place_feedback(feedback, section):
    """Move a Feedback placement into ``section`` (same course) at the end."""
    if section.course_id != feedback.offering.course_id:
        raise ValueError("The section must belong to the feedback's course.")
    activity = ensure_activity_for_feedback(feedback)
    if activity.section_id == section.id:
        return activity
    last = (
        Activity.objects.filter(course_id=activity.course_id, section=section)
        .exclude(pk=activity.pk)
        .order_by("-order")
        .first()
    )
    activity.section = section
    activity.order = (last.order + 1) if last else 0
    activity.save(update_fields=["section", "order", "updated_at"])
    return activity


def ensure_activity_for_content_resource(instance, activity_type):
    """Create or refresh the Activity placement for page/label/folder/book."""
    course = instance.course
    title = getattr(instance, "title", "") or activity_type.title()
    filter_kwargs = {activity_type: instance}
    activity = Activity.objects.filter(**filter_kwargs).first()
    if activity is not None:
        changed = []
        if activity.course_id != course.id:
            activity.course = course
            changed.append("course")
        if title and activity.title != title:
            activity.title = title
            changed.append("title")
        if changed:
            activity.save(update_fields=changed + ["updated_at"])
        return activity
    section = ensure_default_section(course)
    return Activity.objects.create(
        course=course,
        section=section,
        activity_type=activity_type,
        title=title,
        order=0,
        completion_mode="manual",
        **filter_kwargs,
    )


def ensure_activity_for_assessment(assessment):
    """Create or refresh the Activity placement for an Assessment."""
    offering = assessment.course_offering
    course = offering.course
    activity = Activity.objects.filter(assessment=assessment).first()
    if activity is not None:
        changed = []
        if activity.course_id != course.id:
            activity.course = course
            changed.append("course")
        if assessment.title and activity.title != assessment.title:
            activity.title = assessment.title
            changed.append("title")
        visible = assessment.status == "published"
        if activity.is_visible != visible:
            activity.is_visible = visible
            changed.append("is_visible")
        if changed:
            activity.save(update_fields=changed + ["updated_at"])
        return activity
    section = ensure_default_section(course)
    return Activity.objects.create(
        course=course,
        section=section,
        activity_type="assessment",
        assessment=assessment,
        title=assessment.title,
        order=0,
        is_visible=assessment.status == "published",
        completion_mode="manual",
    )
