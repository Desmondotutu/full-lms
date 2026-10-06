"""
Sprint 27 — group assessment attempts (Mapping §15.1 row #5).

Blackboard ships group *assignments* but its gap-list says the group
version cannot use the quiz engine (no attempts, no timer, no
auto-grading). Here the whole attempt engine is reused: a group
assessment gets exactly one shared ``AssessmentAttempt`` per group,
every member can open, answer and submit it, and the resulting score is
what each member's gradebook row receives (academic.services.
group_service.apply_group_grade does the fan-out).

Design decisions worth stating:

* **Membership comes from the enrollment, not the user.** Course groups
  hold ``GroupMembership`` rows that point at an ``Enrollment`` (the same
  shape attendance uses). A student who is not actively enrolled in the
  offering has no group, so they simply get the normal per-student path.
* **Only members may touch the shared attempt.** Ownership checks in the
  API use :func:`may_use_attempt` instead of ``student_id == user.id``.
* **Failing closed.** An assessment flagged ``group_assignment`` with no
  usable group is an authoring error: :func:`group_for` returns ``None``
  and the API refuses to start rather than silently writing a private
  attempt that no member would ever see.
"""

from __future__ import annotations


def group_for(assessment, user):
    """The CourseGroup ``user`` works ``assessment`` with, or ``None``.

    ``None`` means "not a group assessment, or you are not in a group
    in its set" — callers decide whether that is an error.
    """
    if not getattr(assessment, "group_assignment", False):
        return None
    if not user or not user.is_authenticated:
        return None

    from academic.models import Enrollment, GroupMembership

    set_id = assessment.group_set_id
    enrollment = (
        Enrollment.objects.filter(
            student=user,
            course_offering_id=assessment.course_offering_id,
            status="active",
        ).first()
    )
    if enrollment is None:
        return None

    qs = GroupMembership.objects.filter(enrollment=enrollment).select_related(
        "group", "group__group_set",
    )
    if set_id is not None:
        qs = qs.filter(group__group_set_id=set_id)
    membership = qs.first()
    return membership.group if membership else None


def member_group_ids(user) -> list[int]:
    """Ids of every active group ``user`` belongs to (any offering).

    Used to widen a student's attempt queryset to include shared group
    attempts without a per-row membership test.
    """
    if not user or not user.is_authenticated:
        return []
    from academic.models import GroupMembership

    return list(
        GroupMembership.objects.filter(
            enrollment__student=user,
            enrollment__status="active",
        ).values_list("group_id", flat=True)
    )


def may_use_attempt(attempt, user) -> bool:
    """Can ``user`` read/answer/submit this attempt?

    A shared group attempt belongs to everyone in the group, so
    membership substitutes for the ``student`` FK. Non-group attempts
    keep the original single-owner rule.
    """
    if not user or not user.is_authenticated:
        return False
    if attempt.student_id == user.id:
        return True
    if attempt.group_id is None:
        return False
    from academic.models import GroupMembership

    return GroupMembership.objects.filter(
        group_id=attempt.group_id,
        enrollment__student=user,
        enrollment__status="active",
    ).exists()


def shared_attempt(assessment, group):
    """The group's current attempt, newest first, or ``None``."""
    from assessment.models import AssessmentAttempt

    if group is None:
        return None
    return (
        AssessmentAttempt.objects.filter(
            assessment=assessment, group=group,
        ).order_by("-attempt_number")
        .first()
    )


def group_attempt_limit_reached(assessment, group, attempts_used: int) -> bool:
    """Group-scoped attempt cap.

    ``group_max_attempts`` caps the whole group when set; otherwise the
    assessment's own ``max_attempts`` applies to the group as a unit
    (a group sharing one attempt cannot meaningfully use a per-member
    allowance, so counting the group's attempts is the honest reading).
    """
    limit = assessment.group_max_attempts
    if limit is None:
        limit = assessment.max_attempts
    if limit == 0:
        return False
    return attempts_used >= limit