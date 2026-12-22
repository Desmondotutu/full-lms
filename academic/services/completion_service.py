"""
Activity and course completion services (Phase 0 Moodle spec).

Completion is recorded per Activity placement and user. Course completion is
aggregated from active CourseCompletionCriteria using CourseCompletionSettings.
"""
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from academic.models import (
    Activity,
    ActivityCompletion,
    ActivityCompletionRule,
    CourseCompletion,
    CourseCompletionCriteria,
    CourseCompletionSettings,
    Enrollment,
)


def get_rule(activity):
    return ActivityCompletionRule.objects.filter(activity=activity).first()


def get_completion(activity, user):
    completion, _ = ActivityCompletion.objects.get_or_create(
        activity=activity, user=user,
    )
    return completion


def record_view(activity, user):
    completion = get_completion(activity, user)
    if completion.viewed_at is None:
        completion.viewed_at = timezone.now()
        completion.save(update_fields=["viewed_at", "updated_at"])
    return evaluate_activity_completion(activity, user)


def set_manual_complete(activity, user, *, source="manual"):
    rule = get_rule(activity)
    if rule is not None and rule.mode == "none":
        raise ValueError("This activity does not track completion.")
    completion = get_completion(activity, user)
    if not completion.is_complete:
        completion.state = "complete"
        completion.completed_at = timezone.now()
        completion.source = source
        completion.save(update_fields=[
            "state", "completed_at", "source", "updated_at",
        ])
    return completion


def override_completion(activity, user, state, actor, reason=""):
    valid = {choice[0] for choice in ActivityCompletion.STATE_CHOICES}
    if state not in valid:
        raise ValueError(f"Invalid state. Choose one of: {', '.join(sorted(valid))}.")
    completion = get_completion(activity, user)
    completion.state = state
    if state == "incomplete":
        completion.completed_at = None
    elif completion.completed_at is None:
        completion.completed_at = timezone.now()
    completion.override_by = actor
    completion.override_reason = reason or ""
    completion.source = "override"
    completion.save()
    return completion


def _assessment_attempt_stats(activity, user):
    if not activity.assessment_id:
        return None
    from assessment.models import AssessmentAttempt
    attempts = AssessmentAttempt.objects.filter(
        assessment=activity.assessment, student=user,
    )
    finished = attempts.filter(
        status__in=["submitted", "timed_out"],
    )
    return {
        "total": attempts.count(),
        "finished": finished.count(),
        "passed": finished.filter(passed=True).exists(),
        "graded": finished.filter(total_score__isnull=False).exists(),
        "max_attempts": activity.assessment.max_attempts,
    }


def _content_progress_complete(activity, user, enrollment):
    if not activity.content_item_id:
        return None
    from academic.models import ContentProgress
    from academic.services.content_delivery_service import _active_enrollment
    if enrollment is None:
        enrollment = _active_enrollment(user, activity.course)
    if enrollment is None:
        return False
    return ContentProgress.objects.filter(
        enrollment=enrollment,
        content_item=activity.content_item,
        completed_at__isnull=False,
    ).exists()


def evaluate_activity_completion(activity, user, enrollment=None):
    """Recompute automatic completion state for one activity and user."""
    completion = get_completion(activity, user)
    rule = get_rule(activity)
    if rule is None or rule.mode != "auto":
        return completion
    if completion.override_by_id:
        return completion

    ok = True
    passed = True

    if rule.require_view and completion.viewed_at is None:
        ok = False

    stats = _assessment_attempt_stats(activity, user)
    item_complete = _content_progress_complete(activity, user, enrollment)

    if rule.require_submit:
        if activity.assessment_id:
            if not stats or stats["finished"] == 0:
                ok = False
        elif activity.content_item_id:
            if not item_complete:
                ok = False
        elif not completion.is_complete:
            ok = False

    if rule.min_attempts:
        if activity.assessment_id:
            if not stats or stats["finished"] < rule.min_attempts:
                ok = False
        else:
            ok = False

    if rule.require_attempts_exhausted:
        if activity.assessment_id and stats:
            max_attempts = stats["max_attempts"] or 0
            if max_attempts and stats["finished"] < max_attempts:
                ok = False
            elif max_attempts == 0 and stats["finished"] == 0:
                ok = False
        else:
            ok = False

    if rule.require_grade:
        if activity.assessment_id:
            if not stats or not stats["graded"]:
                ok = False
        elif activity.content_item_id:
            if not item_complete:
                ok = False
        elif not completion.is_complete:
            ok = False

    if rule.require_pass_grade:
        if activity.assessment_id:
            passed = bool(stats and stats["passed"])
        else:
            passed = bool(item_complete)

    if rule.min_time_seconds and completion.time_spent_seconds < rule.min_time_seconds:
        ok = False

    if rule.require_end_reached and not completion.is_complete:
        ok = False

    if ok:
        if rule.require_pass_grade:
            new_state = "complete_pass" if passed else "complete_fail"
        else:
            new_state = "complete"
    else:
        new_state = "incomplete"

    changed = completion.state != new_state
    completion.state = new_state
    if new_state != "incomplete":
        if completion.completed_at is None:
            completion.completed_at = timezone.now()
    else:
        completion.completed_at = None
    completion.source = "auto"
    if changed or completion.pk is None:
        completion.save()
    return completion


def sync_content_item_started(item, user):
    activity = Activity.objects.filter(content_item=item).first()
    if activity is None:
        return None
    completion = get_completion(activity, user)
    if completion.viewed_at is None:
        completion.viewed_at = timezone.now()
        completion.save(update_fields=["viewed_at", "updated_at"])
    return evaluate_activity_completion(activity, user)


def sync_content_item_completed(item, user):
    activity = Activity.objects.filter(content_item=item).first()
    if activity is None:
        return None
    completion = get_completion(activity, user)
    if not completion.is_complete:
        completion.state = "complete"
        completion.completed_at = timezone.now()
        completion.source = "content_progress"
        completion.save(update_fields=[
            "state", "completed_at", "source", "updated_at",
        ])
    return evaluate_activity_completion(activity, user)


def _evaluate_criterion(criterion, course, user, enrollment, completion):
    params = criterion.params or {}
    ctype = criterion.criteria_type

    if ctype == "activity":
        ids = params.get("activity_ids") or []
        if not ids:
            return False
        require_pass = bool(params.get("require_pass"))
        rows = list(
            ActivityCompletion.objects.filter(
                activity_id__in=ids, user=user,
            )
        )
        by_id = {row.activity_id: row for row in rows}
        for activity_id in ids:
            row = by_id.get(activity_id)
            if row is None or not row.is_complete:
                return False
            if require_pass and not row.is_passed:
                return False
        return True

    if ctype == "grade":
        from academic.models.gradebook import GradeRecord
        record = GradeRecord.objects.filter(
            student=user, course_offering__course=course,
        ).order_by("-created_at", "-version").first()
        if record is None:
            return False
        if params.get("min_percentage") is not None:
            return record.total_score >= Decimal(str(params["min_percentage"]))
        return record.total_score >= Decimal(str(params.get("min_grade", 0)))

    if ctype == "date":
        from academic.services.content_delivery_service import _parse_dt
        target = _parse_dt(params.get("date"))
        return bool(target and timezone.now() >= target)

    if ctype == "duration":
        days = int(params.get("days", 0))
        enrolled = None
        if enrollment is not None:
            enrolled = enrollment.enrolled_at
        if enrolled is None:
            enrolled = completion.time_enrolled
        if enrolled is None:
            return False
        return timezone.now() >= enrolled + timedelta(days=days)

    if ctype == "role":
        wanted = params.get("role")
        if getattr(user, "role", "") == wanted:
            return True
        from academic.models.teaching import TeachingAssignment
        return TeachingAssignment.objects.filter(
            user=user, offering__course=course, role=wanted,
        ).exists()

    if ctype == "self":
        return bool(params.get("completed"))

    if ctype == "unenrol":
        return bool(enrollment is not None and enrollment.status in ("dropped", "withdrawn"))

    if ctype == "prerequisite":
        course_id = params.get("course_id")
        return CourseCompletion.objects.filter(
            course_id=course_id, user=user, status="complete",
        ).exists()

    return False


def evaluate_course_completion(course, user, enrollment=None):
    """Recompute and store course completion from active criteria."""
    settings_obj, _ = CourseCompletionSettings.objects.get_or_create(course=course)
    completion, _ = CourseCompletion.objects.get_or_create(course=course, user=user)
    if enrollment is not None and completion.time_enrolled is None:
        completion.time_enrolled = getattr(enrollment, "enrolled_at", None)

    criteria = list(
        CourseCompletionCriteria.objects.filter(course=course, is_active=True)
    )
    results = {}
    for criterion in criteria:
        results[str(criterion.id)] = _evaluate_criterion(
            criterion, course, user, enrollment, completion,
        )
    completion.criteria_status = results

    if not settings_obj.enabled or not criteria:
        completion.status = "incomplete"
        completion.time_completed = None
        completion.save()
        return completion

    values = list(results.values())
    method = settings_obj.aggregation_method
    if method == "all":
        satisfied = all(values)
    elif method == "any":
        satisfied = any(values)
    else:
        fraction = Decimal(str(settings_obj.aggregation_value or 0))
        satisfied = bool(values) and (
            Decimal(sum(1 for v in values if v)) / Decimal(len(values)) >= fraction
        )
    was_complete = completion.status == "complete"
    if satisfied:
        completion.mark_completed()
    else:
        completion.status = "incomplete"
        completion.time_completed = None
    completion.save()
    if satisfied and not was_complete:
        from academic.services.notification_hooks import notify_course_completed
        notify_course_completed(course, user)
    return completion


def _record_and_recompute(activity, offering, student, state, source):
    """Store a completion state, then recompute activity and course completion."""
    completion = get_completion(activity, student)
    if completion.state != state:
        completion.state = state
        completion.completed_at = completion.completed_at or timezone.now()
        completion.source = source
        completion.save(update_fields=[
            "state", "completed_at", "source", "updated_at",
        ])
    completion = evaluate_activity_completion(activity, student)
    enrollment = Enrollment.objects.filter(
        student=student, course_offering=offering, status="active",
    ).first()
    evaluate_course_completion(activity.course, student, enrollment=enrollment)
    return completion


def _submission_students(submission):
    if not submission.group_id:
        return [submission.student]
    members = list(submission.members.select_related("student"))
    if members:
        return [member.student for member in members]
    return [
        m.enrollment.student
        for m in submission.group.memberships.select_related("enrollment__student")
    ]


def sync_assignment_submission(submission):
    """Mark activity and course completion when an assignment is submitted."""
    if submission.status != "submitted":
        return None
    activity = Activity.objects.filter(assignment=submission.assignment).first()
    if activity is None:
        return None
    offering = submission.assignment.offering
    return [
        _record_and_recompute(
            activity, offering, student, "complete", "assignment_submission",
        )
        for student in _submission_students(submission)
    ]


def sync_choice_submission(choice, student):
    """Mark activity and course completion when a choice is submitted."""
    activity = Activity.objects.filter(choice=choice).first()
    if activity is None:
        return None
    return _record_and_recompute(
        activity, choice.offering, student, "complete", "choice_submission",
    )


def sync_feedback_submission(feedback, student):
    """Mark activity and course completion when feedback is submitted."""
    activity = Activity.objects.filter(feedback=feedback).first()
    if activity is None:
        return None
    return _record_and_recompute(
        activity, feedback.offering, student, "complete", "feedback_submission",
    )


def sync_lesson_completed(lesson, student, passed):
    """Mark activity and course completion when a lesson attempt finishes."""
    activity = Activity.objects.filter(lesson=lesson).first()
    if activity is None:
        return None
    if lesson.grade_enabled:
        state = "complete_pass" if passed else "complete_fail"
    else:
        state = "complete"
    return _record_and_recompute(activity, lesson.offering, student, state, "lesson_attempt")
