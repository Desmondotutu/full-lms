"""Assignment activity service: submissions, groups, grades and workflow."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from academic.models import (
    AssignmentGrade,
    AssignmentSubmission,
    AssignmentSubmissionMember,
    Enrollment,
    GroupMembership,
    ScoreEntry,
)

STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")
ZERO = Decimal("0.00")


def is_assignment_staff(user, assignment) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.role in STAFF_ROLES:
        return True
    offering = assignment.offering
    return offering is not None and offering.instructor_id == user.id


def assignment_identity_masked(assignment, submission, viewer) -> bool:
    """Whether ``viewer`` must not see this submission's student identity.

    Blind marking hides the student from assignment staff until a
    grade for the submission is released. The student themselves
    (and any non-staff viewer, who only ever sees their own work)
    is never masked. One definition for every surface — submission
    and grade payloads, submission receipts, receipt PDFs — so a
    side table cannot de-anonymize what the grading view hides.
    """
    if not assignment.blind_marking:
        return False
    if not viewer or not getattr(viewer, "is_authenticated", False):
        return False
    if viewer.role == "student" or not is_assignment_staff(viewer, assignment):
        return False
    return not assignment.grades.filter(
        submission=submission, workflow_state="released",
    ).exists()


def _require_student_enrollment(assignment, student):
    if not Enrollment.objects.filter(
        student=student, course_offering=assignment.offering, status="active",
    ).exists():
        raise PermissionError("You are not enrolled in this course offering.")


def group_for_assignment(assignment, student):
    if not assignment.group_submission:
        return None
    if assignment.group_set_id is None:
        raise ValueError("This assignment has no group set.")
    membership = GroupMembership.objects.filter(
        group__group_set=assignment.group_set,
        enrollment__student=student,
        enrollment__course_offering=assignment.offering,
        enrollment__status="active",
    ).select_related("group").first()
    return membership.group if membership else None


def _group_member_students(group):
    return [
        m.enrollment.student
        for m in group.memberships.select_related("enrollment__student").all()
    ]


def effective_due_at(assignment, student):
    extension = assignment.extensions.filter(student=student).first()
    return extension.new_due_at if extension else assignment.due_at


def effective_cutoff_at(assignment, student):
    extension = assignment.extensions.filter(student=student).first()
    cutoff = assignment.cutoff_at
    if extension:
        if cutoff is None:
            return None
        return max(cutoff, extension.new_due_at)
    return cutoff


def latest_submission(assignment, student):
    group = group_for_assignment(assignment, student) if assignment.group_submission else None
    qs = AssignmentSubmission.objects.filter(assignment=assignment)
    if assignment.group_submission:
        if group is None:
            return None
        return qs.filter(group=group, is_latest=True).order_by("-id").first()
    return qs.filter(student=student, group__isnull=True, is_latest=True).order_by("-id").first()


def _check_window(assignment, student, now=None, *, check_cutoff=True):
    now = now or timezone.now()
    if assignment.open_at and now < assignment.open_at:
        raise ValueError("Assignment is not open yet.")
    if check_cutoff:
        cutoff = effective_cutoff_at(assignment, student)
        if cutoff and now > cutoff:
            raise ValueError("Submission cutoff has passed.")


def _create_submission(assignment, student, group, now):
    qs = AssignmentSubmission.objects.filter(assignment=assignment)
    if assignment.group_submission:
        if group is None:
            raise PermissionError("You are not in a group for this assignment.")
        count = qs.filter(group=group).count()
    else:
        count = qs.filter(student=student).count()
    attempt_number = count + 1
    if assignment.max_attempts and attempt_number > assignment.max_attempts:
        raise ValueError("Maximum submission attempts reached.")
    submission = AssignmentSubmission.objects.create(
        assignment=assignment,
        student=student,
        group=group,
        attempt_number=attempt_number,
        status="new",
        is_latest=True,
    )
    if group is not None:
        for member in _group_member_students(group):
            AssignmentSubmissionMember.objects.get_or_create(
                submission=submission, student=member,
            )
    return submission


def _prepare_draft(assignment, student, text_content=None, files=None, now=None):
    now = now or timezone.now()
    group = group_for_assignment(assignment, student) if assignment.group_submission else None
    latest = latest_submission(assignment, student)
    if latest is not None and latest.status == "submitted":
        if assignment.allow_reopen:
            latest.is_latest = False
            latest.save(update_fields=["is_latest", "updated_at"])
            latest = None
        else:
            raise ValueError("Submission already submitted.")
    if latest is None:
        latest = _create_submission(assignment, student, group, now)
    if text_content is not None:
        latest.text_content = text_content
    if files is not None:
        latest.files = files
    latest.status = "draft"
    latest.save(update_fields=["text_content", "files", "status", "updated_at"])
    return latest


def save_draft(assignment, student, text_content=None, files=None, now=None,
               upload=None):
    _require_student_enrollment(assignment, student)
    if not assignment.submission_drafts_allowed:
        raise ValueError("Drafts are not allowed for this assignment.")
    _check_window(assignment, student, now=now)
    now = now or timezone.now()
    submission = _prepare_draft(assignment, student, text_content, files, now=now)
    if upload is not None:
        from academic.services import assignment_file_service
        assignment_file_service.upload_submission_file(submission, student, upload)
    return submission


def submit_assignment(assignment, student, text_content=None, files=None,
                      statement_ack=False, now=None, upload=None):
    _require_student_enrollment(assignment, student)
    from academic.models import Activity
    from academic.services import availability_service
    activity = Activity.objects.filter(assignment=assignment).first()
    availability_service.check_activity_access(activity, student)
    now = now or timezone.now()
    _check_window(assignment, student, now=now)
    if assignment.submission_statement_enabled and not statement_ack:
        raise ValueError("You must accept the submission statement.")
    latest = latest_submission(assignment, student)
    if latest is not None and latest.status == "submitted":
        raise ValueError("Submission already submitted.")
    submission = _prepare_draft(assignment, student, text_content, files, now=now)
    if upload is not None:
        from academic.services import assignment_file_service
        assignment_file_service.upload_submission_file(submission, student, upload)
    group = submission.group
    if group is not None:
        member, _ = AssignmentSubmissionMember.objects.get_or_create(
            submission=submission, student=student,
        )
        member.submitted = True
        member.submitted_at = now
        member.save(update_fields=["submitted", "submitted_at"])
        pending = submission.members.filter(submitted=False)
        if assignment.require_all_members_submit and pending.exists():
            submission.status = "draft"
            submission.save(update_fields=["status", "updated_at"])
            return submission
    submission.status = "submitted"
    submission.submitted_at = now
    due = effective_due_at(assignment, student)
    submission.is_late = bool(due and now > due)
    submission.save(update_fields=["status", "submitted_at", "is_late", "updated_at"])
    # P0a: issue (or refresh, after a reopen/resubmit) the submission
    # receipt — the student's confirmation number for this submission.
    from assessment.models import SubmissionReceipt
    receipt, _created = SubmissionReceipt.objects.get_or_create(
        assignment_submission=submission,
        defaults={"submitted_at": now},
    )
    if not _created and receipt.submitted_at != now:
        receipt.submitted_at = now
        receipt.save(update_fields=["submitted_at"])
    from academic.services import completion_service
    completion_service.sync_assignment_submission(submission)
    # P0c: auto originality check when the assignment enables it. Guarded:
    # a failed check must never break the student's submission.
    if assignment.originality_check_enabled:
        try:
            from academic.services.originality_service import (
                check_assignment_submission,
            )
            check_assignment_submission(submission)
        except Exception:
            import logging
            logging.getLogger(__name__).exception(
                "auto originality check failed for submission %s",
                submission.id,
            )
    return submission


def reopen_submission(submission, actor):
    if not is_assignment_staff(actor, submission.assignment):
        raise PermissionError("Only staff can reopen submissions.")
    if submission.status != "submitted":
        raise ValueError("Only submitted work can be reopened.")
    submission.status = "reopened"
    submission.reopened_at = timezone.now()
    submission.reopened_by = actor
    submission.save(update_fields=["status", "reopened_at", "reopened_by", "updated_at"])
    return submission


def _grade_subjects(submission):
    if submission.group_id:
        members = list(submission.members.select_related("student"))
        if members:
            return [m.student for m in members]
        return _group_member_students(submission.group)
    return [submission.student]


def _validate_rubric_scores(rubric_scores):
    """Normalise rubric_scores to [{criterion_id, level_label, points}].

    Points must be numeric and >= 0. Returns (normalised, total).
    """
    if rubric_scores is None:
        return [], None
    if not isinstance(rubric_scores, list):
        raise ValueError("rubric_scores must be a list.")
    normalised = []
    total = Decimal("0")
    for item in rubric_scores:
        if not isinstance(item, dict):
            raise ValueError("Each rubric score must be an object.")
        points = item.get("points")
        if isinstance(points, bool) or points is None:
            raise ValueError("Each rubric score needs numeric points.")
        try:
            points_dec = Decimal(str(points))
        except Exception:
            raise ValueError("Rubric points must be numeric.")
        if points_dec < 0:
            raise ValueError("Rubric points cannot be negative.")
        total += points_dec
        normalised.append({
            "criterion_id": item.get("criterion_id"),
            "level_label": item.get("level_label", ""),
            # Keep ints as ints in the stored JSON for a clean payload.
            "points": int(points_dec) if points_dec == points_dec.to_integral_value()
                      else float(points_dec),
        })
    return normalised, total


def ensure_grade_component(assignment):
    """The assignment's gradebook column, created/linked on first use."""
    from academic.services.gradebook_link import ensure_named_component, sync_component

    if assignment.grade_component_id:
        # A manually linked column may deliberately scale to a
        # different max (e.g. assignment /50 into a /100 column);
        # only the due date follows the assignment.
        return sync_component(
            assignment.grade_component, due_at=assignment.due_at,
        )
    component = ensure_named_component(
        assignment.offering,
        name=assignment.title,
        description=f"Assignment: {assignment.title}",
        max_score=assignment.max_grade,
        due_at=assignment.due_at,
        suffix=f"assignment #{assignment.pk}",
        hidden=not assignment.is_published,
    )
    assignment.grade_component = component
    assignment.save(update_fields=["grade_component", "updated_at"])
    return component


def grade_submission(submission, grader, raw_grade=None, *, penalty_pct=0,
                     feedback_comment="", feedback_files=None, release=False,
                     rubric_scores=None):
    assignment = submission.assignment
    if not is_assignment_staff(grader, assignment):
        raise PermissionError("Only staff can grade submissions.")
    if submission.status != "submitted":
        raise ValueError("Only submitted work can be graded.")
    normalised_scores, rubric_total = _validate_rubric_scores(rubric_scores)
    if raw_grade is None:
        if rubric_total is None:
            raise ValueError("raw_grade or rubric_scores is required.")
        # Rubric drives the grade when no explicit raw grade is given.
        raw_grade = rubric_total
    raw = Decimal(str(raw_grade))
    if raw < 0 or raw > assignment.max_grade:
        raise ValueError(f"Grade must be between 0 and {assignment.max_grade}.")
    penalty = Decimal(str(penalty_pct or 0))
    if penalty < 0 or penalty > 100:
        raise ValueError("Penalty must be between 0 and 100 percent.")
    final = (raw * (Decimal("100") - penalty) / Decimal("100")).quantize(
        ZERO, rounding=ROUND_HALF_UP,
    )
    now = timezone.now()
    subjects = _grade_subjects(submission)
    grades = []
    for student in subjects:
        grade, _ = AssignmentGrade.objects.get_or_create(
            assignment=assignment, student=student,
            defaults={"submission": submission},
        )
        grade.submission = submission
        grade.grader = grader
        grade.raw_grade = raw
        grade.penalty_pct = penalty
        grade.final_grade = final
        grade.feedback_comment = feedback_comment
        grade.rubric_scores = normalised_scores
        if feedback_files is not None:
            grade.feedback_files = feedback_files
        grade.marked_at = now
        if assignment.marking_workflow or assignment.blind_marking:
            # Blind marking must not unblind itself on first save: hold
            # at ready-for-release until the instructor releases.
            grade.workflow_state = "released" if release else "readyforrelease"
        else:
            grade.workflow_state = "released"
        if grade.workflow_state == "released":
            grade.released_at = now
            grade.released_by = grader
        else:
            grade.released_at = None
            grade.released_by = None
        grade.save()
        grades.append(grade)
    ensure_grade_component(assignment)
    _sync_gradebook(assignment, grades, submission, grader, now)
    from academic.services.notification_hooks import notify_grade_released
    for grade in grades:
        if grade.workflow_state == "released":
            notify_grade_released(grade)
    return grades


def _sync_gradebook(assignment, grades, submission, grader, now):
    """Write final grades to the linked gradebook component, scaled to its max."""
    from academic.services import gradebook_service
    component = assignment.grade_component
    for grade in grades:
        existing = ScoreEntry.objects.filter(
            student=grade.student, component=component,
        ).first()
        if existing is not None and existing.is_locked:
            continue
        old_score = existing.earned_score if existing else None
        old_status = existing.status if existing else ""
        earned = grade.final_grade
        if component.max_score:
            earned = (earned / assignment.max_grade * component.max_score).quantize(
                ZERO, rounding=ROUND_HALF_UP,
            )
        entry, was_created = ScoreEntry.objects.update_or_create(
            student=grade.student,
            component=component,
            defaults={
                "earned_score": earned,
                "status": "late" if submission.is_late else "graded",
                "is_posted": grade.workflow_state == "released",
                "graded_by": grader,
                "graded_at": now,
            },
        )
        gradebook_service.log_grade_change(
            entry, "created" if was_created else "updated",
            actor=grader, reason="assignment grade sync",
            old_score=old_score, old_status=old_status,
        )


WORKFLOW_TRANSITIONS = {
    "notmarked": {"inmarking", "readyforrelease"},
    "inmarking": {"notmarked", "readyforrelease"},
    "readyforrelease": {"inmarking", "released"},
    "released": set(),
}


def transition_grade_workflow(grade, target, actor):
    if not is_assignment_staff(actor, grade.assignment):
        raise PermissionError("Only staff can change grade workflow.")
    allowed = WORKFLOW_TRANSITIONS.get(grade.workflow_state, set())
    if target not in allowed:
        raise ValueError(
            f"Cannot move grade from '{grade.workflow_state}' to '{target}'."
        )
    grade.workflow_state = target
    if target == "released":
        grade.released_at = timezone.now()
        grade.released_by = actor
    else:
        grade.released_at = None
        grade.released_by = None
    grade.save(update_fields=[
        "workflow_state", "released_at", "released_by", "updated_at",
    ])
    if grade.assignment.grade_component_id:
        ScoreEntry.objects.filter(
            student=grade.student,
            component_id=grade.assignment.grade_component_id,
        ).update(is_posted=target == "released")
    if target == "released":
        from academic.services.notification_hooks import notify_grade_released
        notify_grade_released(grade)
    return grade


def allocate_grader(submission, grader, actor):
    assignment = submission.assignment
    if not is_assignment_staff(actor, assignment):
        raise PermissionError("Only staff can allocate graders.")
    if grader is None:
        raise ValueError("A grader is required.")
    now = timezone.now()
    grades = []
    for student in _grade_subjects(submission):
        grade, _ = AssignmentGrade.objects.get_or_create(
            assignment=assignment, student=student,
            defaults={"submission": submission},
        )
        grade.submission = submission
        grade.grader = grader
        if grade.workflow_state == "notmarked":
            grade.workflow_state = "inmarking"
            grade.marked_at = grade.marked_at or now
        grade.save()
        grades.append(grade)
    return grades


def released_grade_for_student(assignment, student):
    return AssignmentGrade.objects.filter(
        assignment=assignment, student=student, workflow_state="released",
    ).select_related("submission", "grader").first()
