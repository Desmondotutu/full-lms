"""Notification hooks for Phase 4 grade and completion events."""
import logging

logger = logging.getLogger(__name__)


def notify_grade_released(grade):
    """Send an in-app notification when an assignment grade is released."""
    from core_platform.notifications import NotificationChannel, NotificationService

    assignment = grade.assignment
    course = assignment.offering.course
    try:
        return NotificationService().send(
            template_key="grade_posted",
            recipient=grade.student,
            channels=[NotificationChannel.IN_APP],
            variables={
                "course_name": course.title,
                "assessment_name": assignment.title,
                "gradebook_url": f"/api/offerings/{assignment.offering_id}/gradebook/report/",
            },
        )
    except Exception:  # notification must not break grading
        logger.exception("Could not send grade notification for grade %s", grade.pk)
        return None


def notify_course_completed(course, user):
    """Send an in-app notification when a course becomes complete."""
    from core_platform.notifications import NotificationChannel, NotificationService

    try:
        return NotificationService().send(
            template_key="course_completed",
            recipient=user,
            channels=[NotificationChannel.IN_APP],
            variables={
                "course_name": course.title,
                "course_url": f"/api/courses/{course.pk}/completion/",
            },
        )
    except Exception:  # notification must not break completion
        logger.exception("Could not send completion notification for %s", course.pk)
        return None
