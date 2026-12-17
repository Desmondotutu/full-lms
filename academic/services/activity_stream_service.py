"""
Activity stream (Blackboard Ultra parity, row #1): an up-to-the-minute
feed of the things a user must act on — recent deadlines, grades posted,
announcements, content releases, chat activity — across all their
courses, newest first.

Pure read model: aggregates existing tables, no new state.
"""

from datetime import timedelta

from django.utils import timezone


def activity_stream(user, limit: int = 30) -> dict:
    """
    The requesting user's cross-course activity feed.

    Students see: upcoming deadlines (their courses), recently released
    content, their graded/released assessments, course announcements.
    Staff see: recent submissions, new enrollments, recent chat activity
    in their offerings.
    """
    from academic.models import (
        Announcement,
        CalendarEvent,
        ContentProgress,
        Enrollment,
    )
    from assessment.models import Assessment, AssessmentAttempt

    now = timezone.now()
    window = now - timedelta(days=30)
    items = []

    is_staff = getattr(user, "role", "") in ("instructor", "institution_admin")

    if is_staff:
        from academic.models import CourseOffering

        offerings = CourseOffering.objects.filter(
            instructor=user,
            status__in=["open", "closed"],
        ).select_related("course")
        offering_ids = list(offerings.values_list("id", flat=True))

        # Recent submissions to grade
        recent_attempts = (
            AssessmentAttempt.objects.filter(
                assessment__course_offering_id__in=offering_ids,
                status="submitted",
                submitted_at__gte=window,
            )
            .select_related("assessment", "student")
            .order_by("-submitted_at")[:limit]
        )
        for attempt in recent_attempts:
            items.append(
                {
                    "kind": "submission",
                    "title": (
                        f"{attempt.student.get_full_name()} submitted {attempt.assessment.title}"
                    ),
                    "course": attempt.assessment.course_offering.course.code,
                    "at": attempt.submitted_at,
                    "url": f"/courses?offering={attempt.assessment.course_offering_id}",
                }
            )
    else:
        enrollments = Enrollment.objects.filter(
            student=user,
            status="active",
        ).select_related("course_offering__course")
        offerings = [e.course_offering for e in enrollments]
        offering_ids = [o.id for o in offerings]
        {o.id: o.course.code for o in offerings}

        # Upcoming deadlines within 14 days
        upcoming = (
            Assessment.objects.filter(
                course_offering_id__in=offering_ids,
                status="published",
                deadline__gte=now,
                deadline__lte=now + timedelta(days=14),
            )
            .select_related("course_offering__course")
            .order_by("deadline")[:limit]
        )
        for assessment in upcoming:
            submitted = AssessmentAttempt.objects.filter(
                assessment=assessment,
                student=user,
                status__in=["submitted", "timed_out"],
            ).exists()
            items.append(
                {
                    "kind": "deadline",
                    "title": f"{assessment.title} due",
                    "course": assessment.course_offering.course.code,
                    "at": assessment.deadline,
                    "url": f"/courses?offering={assessment.course_offering_id}",
                    "done": submitted,
                }
            )

        # Recently completed content (their own progress, last 14 days)
        progress = (
            ContentProgress.objects.filter(
                enrollment__student=user,
                completed_at__gte=now - timedelta(days=14),
            )
            .select_related("content_item__module__course")
            .order_by(
                "-completed_at",
            )[:limit]
        )
        for p in progress:
            items.append(
                {
                    "kind": "progress",
                    "title": f"Completed {p.content_item.title}",
                    "course": p.content_item.module.course.code,
                    "at": p.completed_at,
                    "url": None,
                }
            )

    # Announcements (both roles), last 14 days
    announcements = (
        Announcement.objects.filter(
            course_offering_id__in=offering_ids or [],
            is_published=True,
        )
        .filter(created_at__gte=now - timedelta(days=14))
        .select_related("course_offering__course")
        .order_by("-created_at")[:limit]
        if offering_ids
        else []
    )
    for announcement in announcements:
        items.append(
            {
                "kind": "announcement",
                "title": announcement.title,
                "course": announcement.course_offering.course.code,
                "at": announcement.created_at,
                "url": None,
            }
        )

    # Calendar events (deadline-type), next 14 days
    events = (
        CalendarEvent.objects.filter(
            course_offering_id__in=offering_ids or [],
            event_type="deadline",
            start_datetime__gte=now,
            start_datetime__lte=now + timedelta(days=14),
        )
        .select_related("course_offering__course")
        .order_by("start_datetime")[:limit]
    )
    for event in events:
        items.append(
            {
                "kind": "calendar_deadline",
                "title": event.title,
                "course": event.course_offering.course.code,
                "at": event.start_datetime,
                "url": None,
            }
        )

    items.sort(key=lambda i: i["at"] or now, reverse=True)
    return {
        "items": [
            {
                "kind": i["kind"],
                "title": i["title"],
                "course": i["course"],
                "at": i["at"],
                "url": i.get("url"),
                **({"done": i["done"]} if "done" in i else {}),
            }
            for i in items[:limit]
        ],
        "generated_at": now,
    }
