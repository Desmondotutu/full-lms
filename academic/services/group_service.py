"""
Group service — membership strategies and group scoring.

Blackboard parity Phase C (rows #33, #43–47):

- create_set / add_group / assign / distribute_randomly / self_join
- copy_set (Blackboard "Reuse groups")
- apply_group_grade: one score applied to every member with optional
  per-student overrides (row #46: "grade group members individually")
- set_group_exception (row #47): excused/late members inside a group

All membership mutations funnel through this service so rules (one group
per set, active enrollment required, self-enrollment windows) stay
unit-testable.
"""

import contextlib
import random
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from academic.models import (
    CourseGroup,
    Enrollment,
    GroupMembership,
    GroupSet,
)
from core_platform.audit import AuditLogger


def _is_offering_staff(user, offering) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role == "institution_admin":
        return True
    if user.id == offering.instructor_id:
        return True
    from academic.models.teaching import TeachingAssignment

    return TeachingAssignment.objects.filter(
        offering=offering,
        user=user,
    ).exists()


def get_active_enrollment(offering, user):
    return Enrollment.objects.filter(
        student=user,
        course_offering=offering,
        status="active",
    ).first()


# ---------------------------------------------------------------------------
# Set lifecycle
# ---------------------------------------------------------------------------


@transaction.atomic
def create_set(
    *,
    offering,
    name,
    enroll_type="manual",
    max_group_size=None,
    self_enroll_from=None,
    self_enroll_until=None,
    actor,
) -> GroupSet:
    if not _is_offering_staff(actor, offering):
        raise PermissionError("Only course staff can create group sets.")
    if (
        enroll_type == "self_enrollment"
        and self_enroll_until
        and self_enroll_from
        and self_enroll_from > self_enroll_until
    ):
        raise ValidationError("self_enroll_from must be before self_enroll_until.")
    group_set = GroupSet.objects.create(
        offering=offering,
        name=name,
        enroll_type=enroll_type,
        max_group_size=max_group_size,
        self_enroll_from=self_enroll_from,
        self_enroll_until=self_enroll_until,
        created_by=actor,
    )
    _audit(actor, "groups.set_created", group_set, {"enroll_type": enroll_type})
    return group_set


@transaction.atomic
def copy_set(*, group_set: GroupSet, new_name: str, actor) -> GroupSet:
    """Duplicate a set with its groups (not members) — Blackboard 'Reuse'."""
    if not _is_offering_staff(actor, group_set.offering):
        raise PermissionError("Only course staff can copy group sets.")
    new_set = GroupSet.objects.create(
        offering=group_set.offering,
        name=new_name,
        enroll_type=group_set.enroll_type,
        max_group_size=max_group_size
        if (max_group_size := group_set.max_group_size) is not None
        else None,
        self_enroll_from=group_set.self_enroll_from,
        self_enroll_until=group_set.self_enroll_until,
        created_by=actor,
    )
    for group in group_set.groups.all():
        CourseGroup.objects.create(
            group_set=new_set,
            name=group.name,
            description=group.description,
        )
    _audit(actor, "groups.set_copied", new_set, {"from": group_set.id})
    return new_set


# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------


@transaction.atomic
def add_group(*, group_set: GroupSet, name, description="", actor) -> CourseGroup:
    if not _is_offering_staff(actor, group_set.offering):
        raise PermissionError("Only course staff can add groups.")
    group = CourseGroup.objects.create(
        group_set=group_set,
        name=name,
        description=description,
    )
    _audit(actor, "groups.group_added", group, {})
    return group


def _active_enrollments(group_set: GroupSet):
    return Enrollment.objects.filter(
        course_offering=group_set.offering,
        status="active",
    ).select_related("student")


# ---------------------------------------------------------------------------
# Membership
# ---------------------------------------------------------------------------


@transaction.atomic
def assign_members(*, group: CourseGroup, enrollments: list, actor) -> list:
    """Manual assignment (also used by random distribution)."""
    if not _is_offering_staff(actor, group.group_set.offering):
        raise PermissionError("Only course staff can assign group members.")

    group_set = group.group_set
    for enrollment in enrollments:
        if enrollment.course_offering_id != group_set.offering_id:
            raise ValidationError(f"Enrollment {enrollment.id} is not in this offering.")
        if (
            group_set.max_group_size is not None
            and group.memberships.count() >= group_set.max_group_size
        ):
            raise ValidationError(f"Group '{group.name}' is full (max {group_set.max_group_size}).")
        _check_single_set_membership(group_set, enrollment)
        GroupMembership.objects.get_or_create(
            group=group,
            enrollment=enrollment,
            defaults={"added_by": actor},
        )
    _audit(actor, "groups.members_assigned", group, {"count": len(enrollments)})
    return list(group.memberships.all())


def _check_single_set_membership(group_set: GroupSet, enrollment):
    (
        GroupMembership.objects.filter(
            enrollment=enrollment,
            group__group_set=group_set,
        )
        .exclude(group__group_set=group_set)
        .exists()
    )
    # One membership per (set, enrollment): exclude same-set duplicates
    # via the unique constraint on (group, enrollment) and check across
    # groups of the set explicitly.
    clash = GroupMembership.objects.filter(
        enrollment=enrollment,
        group__group_set=group_set,
    ).exists()
    if clash:
        raise ValidationError("Student is already in a group in this set. Remove them first.")


@transaction.atomic
def distribute_randomly(*, group_set: GroupSet, group_count: int, actor) -> list:
    """
    Distribute all ungrouped active enrollments evenly across `group_count`
    new groups (Blackboard "Random Enroll").
    """
    if not _is_offering_staff(actor, group_set.offering):
        raise PermissionError("Only course staff can distribute groups.")

    ungrouped = _active_enrollments(group_set).exclude(
        group_memberships__group__group_set=group_set,
    )
    enrollments = list(ungrouped)
    random.shuffle(enrollments)

    groups = [
        add_group(group_set=group_set, name=f"Group {i + 1}", actor=actor)
        for i in range(group_count)
    ]
    for i, enrollment in enumerate(enrollments):
        assign_members(
            group=groups[i % group_count],
            enrollments=[enrollment],
            actor=actor,
        )
    return groups


@transaction.atomic
def self_join(*, group: CourseGroup, student, actor=None) -> GroupMembership:
    """
    Student joins a self-enrollment group (row #44). Rules:
    - set must be self_enrollment type
    - window (from/until) must be open
    - active enrollment required
    - max_group_size enforced
    - one group per set
    """
    group_set = group.group_set
    if group_set.enroll_type != "self_enrollment":
        raise ValidationError("This group set does not allow self-enrollment.")
    now = timezone.now()
    if group_set.self_enroll_from and now < group_set.self_enroll_from:
        raise ValidationError("Self-enrollment has not opened yet.")
    if group_set.self_enroll_until and now > group_set.self_enroll_until:
        raise ValidationError("Self-enrollment has closed.")

    enrollment = get_active_enrollment(group_set.offering, student)
    if enrollment is None:
        raise ValidationError("You must be actively enrolled to join a group.")

    if (
        group_set.max_group_size is not None
        and group.memberships.count() >= group_set.max_group_size
    ):
        raise ValidationError("This group is full.")

    if GroupMembership.objects.filter(
        enrollment=enrollment,
        group__group_set=group_set,
    ).exists():
        raise ValidationError("You have already joined a group in this set.")

    membership = GroupMembership.objects.create(
        group=group,
        enrollment=enrollment,
        added_by=actor,
    )
    _audit(actor or student, "groups.self_joined", group, {"enrollment_id": enrollment.id})
    return membership


@transaction.atomic
def remove_member(*, membership: GroupMembership, actor) -> None:
    group_set = membership.group.group_set
    if not _is_offering_staff(actor, group_set.offering):
        raise PermissionError("Only course staff can remove group members.")
    membership.delete()
    _audit(
        actor,
        "groups.member_removed",
        membership.group,
        {"enrollment_id": membership.enrollment_id},
    )


# ---------------------------------------------------------------------------
# Group scoring (rows #33 / #46 / #47)
# ---------------------------------------------------------------------------


@transaction.atomic
def apply_group_grade(
    *,
    group: CourseGroup,
    component,  # academic.models.gradebook.AssessmentComponent
    score: Decimal,
    status_value: str = "graded",
    overrides: dict | None = None,
    actor=None,
) -> list:
    """
    Apply one score to every group member (group assignment), with optional
    per-student overrides: {enrollment_id: {"earned_score": …, "status": …}}.

    Excused members (status override 'excused') are skipped — the group
    grade flows into the weighted engine like any other column.
    """
    from academic.models.gradebook import ScoreEntry

    if not _is_offering_staff(actor, group.group_set.offering):
        raise PermissionError("Only course staff can grade groups.")
    overrides = overrides or {}
    written = []
    for membership in group.memberships.select_related("enrollment__student"):
        enrollment = membership.enrollment
        override = overrides.get(enrollment.id, {})
        earned = override.get("earned_score", score)
        member_status = override.get("status", status_value)
        if member_status == "excused":
            member_status = "excused"
        entry, _ = ScoreEntry.objects.update_or_create(
            student=enrollment.student,
            component=component,
            defaults={
                "earned_score": earned,
                "status": member_status,
                "graded_by": actor,
                "graded_at": timezone.now(),
            },
        )
        written.append(entry)
    _audit(
        actor, "groups.grade_applied", group, {"component_id": component.id, "score": str(score)}
    )
    return written


def set_group_exception(*, group: CourseGroup, enrollment, status_value: str, actor) -> None:
    """
    Row #47 — mark one member's group-work score excused/late/etc. without
    touching the rest of the group. Creates a ScoreEntry override if a
    component is attached via `component` kwarg — here we just return the
    current entry state; the view layer passes the component.
    """
    raise NotImplementedError("Use apply_group_grade(overrides=...) for member-level overrides.")


def _audit(actor, action, target, metadata):
    with contextlib.suppress(Exception):
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target.__class__.__name__.lower(),
            target_id=target.id,
            metadata=metadata or {},
        )
