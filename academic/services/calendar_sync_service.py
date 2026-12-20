"""Sync activity deadlines to CalendarEvent rows (Phase 4)."""
from academic.models import CalendarEvent


def sync_deadline(*, source_key, offering, title, description,
                  deadline, created_by=None):
    """Create, update or remove the deadline event for one activity."""
    event = CalendarEvent.objects.filter(source_key=source_key).first()
    if not deadline:
        if event is not None:
            event.delete()
        return None
    values = {
        "tenant_wide": False,
        "course_offering": offering,
        "title": f"Deadline: {title}",
        "description": description or "",
        "event_type": "deadline",
        "color": "#ef4444",
        "start_datetime": deadline,
        "end_datetime": deadline,
        "source_key": source_key,
        "created_by": created_by,
    }
    if event is not None:
        for field, value in values.items():
            setattr(event, field, value)
        event.save()
        return event
    return CalendarEvent.objects.create(**values)


def remove_deadline(source_key):
    CalendarEvent.objects.filter(source_key=source_key).delete()


def sync_assignment_deadline(assignment):
    return sync_deadline(
        source_key=f"assignment:{assignment.pk}",
        offering=assignment.offering,
        title=assignment.title,
        description=assignment.intro,
        deadline=assignment.due_at,
        created_by=assignment.created_by,
    )


def sync_lesson_deadline(lesson):
    return sync_deadline(
        source_key=f"lesson:{lesson.pk}",
        offering=lesson.offering,
        title=lesson.title,
        description=lesson.intro,
        deadline=lesson.deadline_at,
        created_by=lesson.created_by,
    )
