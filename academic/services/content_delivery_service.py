"""
Content delivery service — conditional availability & progress tracking.

Blackboard Learn Ultra parity (docs/compare/blackboard-gap-analysis.md,
matrix rows #16, #21, #48, #49):

- Date release windows on CourseModule / ContentItem (release_at / hide_at).
- Conditional release rules: date / performance / sequence / user / group
  (`ContentAvailabilityRule`; group rules activate with Phase C groups).
- Per-enrollment progress (`ContentProgress`) powering learner checklists
  and the instructor progress matrix.

All learner-facing visibility decisions funnel through
`item_state` / `module_state` / `visible_content_for_user` so the rules
stay unit-testable and the ViewSets thin. Course staff (primary
instructor, TeachingAssignment roles, tenant admins) bypass every rule.
"""

from dataclasses import dataclass, field
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from academic.models import (
    ContentAvailabilityRule,
    ContentItem,
    ContentProgress,
    CourseModule,
    Enrollment,
)

# ---------------------------------------------------------------------------
# Staff resolution
# ---------------------------------------------------------------------------

def is_course_staff(user, course) -> bool:
    """Primary instructors, teaching staff, and tenant admins bypass rules."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "role", "") in ("institution_admin", "platform_admin"):
        return True
    if user.courses_taught.filter(course=course).exists():
        return True
    from academic.models.teaching import TeachingAssignment
    return TeachingAssignment.objects.filter(
        offering__course=course,
        user=user,
        role__in=["instructor", "course_builder", "ta", "assistant", "examiner"],
    ).exists()


def _active_enrollment(user, course):
    """The user's active enrollment in an offering of this course, if any."""
    return (
        Enrollment.objects
        .filter(
            student=user,
            course_offering__course=course,
            status="active",
        )
        .select_related("course_offering")
        .first()
    )


# ---------------------------------------------------------------------------
# Rule evaluation
# ---------------------------------------------------------------------------

@dataclass
class AvailabilityState:
    available: bool
    reasons: list = field(default_factory=list)

    def add_reason(self, reason: str):
        self.reasons.append(reason)
        self.available = False


def _is_date_open(obj, at: datetime) -> bool:
    release_at = getattr(obj, "release_at", None)
    hide_at = getattr(obj, "hide_at", None)
    if release_at and at < release_at:
        return False
    if hide_at and at >= hide_at:
        return False
    return True


def evaluate_rule(rule: ContentAvailabilityRule, user, enrollment) -> tuple[bool, str]:
    """Evaluate a single rule → (satisfied, failure_reason)."""
    params = rule.params or {}

    if rule.rule_type == "date":
        at = timezone.now()
        release_at = params.get("release_at")
        hide_at = params.get("hide_at")
        if release_at:
            if _parse_dt(release_at) is None:
                return False, "Release date is misconfigured."
            if at < _parse_dt(release_at):
                return False, "Not available yet."
        if hide_at:
            if _parse_dt(hide_at) is None:
                return False, "Hide date is misconfigured."
            if at >= _parse_dt(hide_at):
                return False, "No longer available."
        return True, ""

    if rule.rule_type == "sequence":
        prereq_id = params.get("prerequisite_item_id")
        if not enrollment:
            return False, "Complete the previous item first."
        prereq_done = ContentProgress.objects.filter(
            enrollment=enrollment,
            content_item_id=prereq_id,
            completed_at__isnull=False,
        ).exists()
        if not prereq_done:
            return False, "Complete the previous item first."
        return True, ""

    if rule.rule_type == "performance":
        component_ref = params.get("component") or params.get("activity_reference")
        if not enrollment:
            return False, "Requires an assessment score."
        from academic.models.gradebook import AssessmentComponent, ScoreEntry
        offering = enrollment.course_offering
        component = (
            AssessmentComponent.objects.filter(
                course_offering=offering, name=component_ref,
            ).first()
            or AssessmentComponent.objects.filter(
                course_offering__course=offering.course, name=component_ref,
            ).first()
        )
        if component is None:
            return False, "Requires an assessment score."
        entry = ScoreEntry.objects.filter(
            student_id=enrollment.student_id,
            component=component,
            status__in=["graded", "late"],
        ).order_by("-graded_at").first()
        if entry is None or entry.earned_score is None:
            return False, "Requires an assessment score."
        min_score = params.get("min_score")
        max_score = params.get("max_score")
        if min_score is not None and entry.earned_score < float(min_score):
            return False, "Score requirement not met."
        if max_score is not None and entry.earned_score > float(max_score):
            return False, "Score above allowed range (see instructor)."
        return True, ""

    if rule.rule_type == "user":
        if enrollment and user.id in set(params.get("user_ids") or []):
            return True, ""
        return False, "Not released to you."

    if rule.rule_type == "group":
        # Phase C course groups: satisfied when the student's enrollment is
        # a member of one of the listed groups.
        group_ids = set(params.get("group_ids") or [])
        if not enrollment:
            return False, "Not released to your group."
        from academic.models.course_groups import GroupMembership
        if GroupMembership.objects.filter(
            enrollment=enrollment, group_id__in=group_ids,
        ).exists():
            return True, ""
        return False, "Not released to your group."

    if rule.rule_type == "certificate":
        # Certificate-gated content (Blackboard mapping High #16): the
        # learner must hold a released, non-revoked certificate — either
        # the named number, or any certificate for a course whose code
        # matches. This is the "complete the prerequisite course with a
        # pass" release Blackboard cannot express.
        params_cert = rule.params or {}
        if not user or not user.is_authenticated:
            return False, "Complete the prerequisite course first."
        from aviation.certificate_models import Certificate

        held = Certificate.objects.filter(
            run__enrollment__student_id=user.id,
            revoked_at__isnull=True,
        )
        number = params_cert.get("certificate_number")
        code = params_cert.get("course_code")
        if number:
            satisfied = held.filter(certificate_number=number).exists()
            requirement = f"Requires certificate {number}."
        elif code:
            satisfied = held.filter(
                run__enrollment__course_offering__course__code=code,
            ).exists()
            requirement = f"Requires a {code} certificate."
        else:
            # Fail closed on a broken rule — and say it is broken, so the
            # instructor sees their own misconfiguration, not a mystery.
            return False, "Certificate requirement is misconfigured."
        if not satisfied:
            return False, params_cert.get("reason") or requirement
        return True, ""

    if rule.rule_type == "regulatory":
        # Regulatory access restriction (Blackboard mapping High #15):
        # medical / licence / type rating must be in date before the
        # content opens. Expiry-aware, with an optional margin so an
        # instructor can lock content to pilots with N valid days left.
        params_reg = rule.params or {}
        if not user or not user.is_authenticated:
            return False, "Requires a current credential."
        from aviation.services.licensing import BLOCKING_STATES, currency_items

        credential = params_reg.get("credential", "medical")
        labels = {
            "medical": "medical certificate",
            "licence": "licence",
            "type_rating": "type rating",
            "proficiency_check": "proficiency check",
        }
        label = labels.get(credential, credential)
        items = [i for i in currency_items(user, 0)
                 if i["kind"] == credential]
        if not items:
            return False, params_reg.get("reason") or (
                f"Requires a current {label}.")
        try:
            margin = int(params_reg.get("require_days_valid") or 0)
        except (TypeError, ValueError):
            margin = 0

        def _usable(item) -> bool:
            if item["state"] in BLOCKING_STATES:
                return False
            days = item.get("days_until_expiry")
            if margin and days is not None and days < margin:
                return False
            return True

        if not any(_usable(item) for item in items):
            worst = min(items, key=lambda i: i.get("days_until_expiry") or 0)
            if worst["state"] == "expired":
                detail = f"Your {label} has expired."
            elif margin and (worst.get("days_until_expiry") or 0) < margin:
                detail = (
                    f"Your {label} needs at least {margin} valid days left.")
            else:
                detail = f"Requires a current {label}."
            return False, params_reg.get("reason") or detail
        return True, ""

    # Unknown rule type: fail closed.
    return False, "Unavailable."


def _parse_dt(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


# ---------------------------------------------------------------------------
# Visibility states (learner view)
# ---------------------------------------------------------------------------

def _rule_state(item: ContentItem, user, enrollment) -> tuple[bool, list]:
    failures = []
    for rule in item.availability_rules.all():
        satisfied, reason = evaluate_rule(rule, user, enrollment)
        if not satisfied:
            failures.append(rule.description or reason or "Unavailable.")
    return (not failures), failures


def item_state(item: ContentItem, user, enrollment, at=None) -> AvailabilityState:
    """
    Learner-facing availability of one content item.

    Staff always see items; students see published items within their
    date window whose conditional rules all pass.
    """
    state = AvailabilityState(available=False)
    course = item.module.course
    if is_course_staff(user, course):
        state.available = True
        return state
    if not item.is_published:
        state.add_reason("Not published.")
        return state
    if not _is_date_open(item, at or timezone.now()):
        state.add_reason("Not available yet." if item.release_at else "No longer available.")
        return state
    satisfied, failures = _rule_state(item, user, enrollment)
    if not satisfied:
        for reason in failures:
            state.add_reason(reason)
        return state
    # Forced sequence (B9): in a learning module with the toggle on, an item
    # unlocks only once every earlier published item is marked complete.
    if item.module.forced_sequence and enrollment is not None:
        earlier = ContentItem.objects.filter(
            module=item.module, is_published=True,
        ).exclude(pk=item.pk).filter(
            Q(order__lt=item.order) | Q(order=item.order, id__lt=item.id)
        )
        completed_ids = set(ContentProgress.objects.filter(
            enrollment=enrollment, completed_at__isnull=False,
        ).values_list("content_item_id", flat=True))
        if any(e.id not in completed_ids for e in earlier):
            state.add_reason(
                "Complete the earlier items in this module first "
                "(forced sequence).")
            return state
    state.available = True
    return state


def module_state(mod: CourseModule, user, enrollment, at=None) -> AvailabilityState:
    """Learner-facing availability of a module (staff bypass everything)."""
    state = AvailabilityState(available=False)
    course = mod.course
    if is_course_staff(user, course):
        state.available = True
        return state
    if not mod.is_published:
        state.add_reason("Not published.")
        return state
    if not _is_date_open(mod, at or timezone.now()):
        state.add_reason("Not available yet." if mod.release_at else "No longer available.")
        return state
    state.available = True
    return state


def visible_content_for_user(course, user) -> dict:
    """
    Modules + items a learner can actually see in one course, with
    availability annotations and lock reasons.

    Returns:
        {
          "modules": [
            {
              "id", "title", "order", "description", "appearance", "is_required",
              "locked": bool, "lock_reason": str|"",
              "content_items": [
                {"id", "title", "content_type", "order", "is_formative",
                 "locked": bool, "lock_reason": str, "progress_status": str}
              ],
            }
          ],
          "is_staff": bool,
        }
    """
    staff = is_course_staff(user, course)
    enrollment = None
    if not staff:
        enrollment = _active_enrollment(user, course)
        if enrollment is None:
            return {"modules": [], "is_staff": False}

    progress_map = {}
    if enrollment:
        progress_map = {
            p.content_item_id: p.status
            for p in ContentProgress.objects.filter(enrollment=enrollment)
        }

    modules_out = []
    for mod in CourseModule.objects.filter(course=course).order_by("order"):
        m_state = module_state(mod, user, enrollment)
        if not m_state.available:
            continue  # modules are never shown locked, matching is_published UX
        items_out = []
        for item in mod.content_items.order_by("order"):
            i_state = item_state(item, user, enrollment)
            if not i_state.available:
                # Students see locked items inline (Blackboard behaviour)
                # with the reason; staff see everything.
                items_out.append({
                    "id": item.id,
                    "title": item.title,
                    "content_type": item.content_type,
                    "order": item.order,
                    "is_formative": item.is_formative,
                    "locked": True,
                    "lock_reason": "; ".join(i_state.reasons) or "Unavailable.",
                    "progress_status": progress_map.get(item.id, "not_started"),
                })
                continue
            items_out.append({
                "id": item.id,
                "title": item.title,
                "content_type": item.content_type,
                "order": item.order,
                "is_formative": item.is_formative,
                "locked": False,
                "lock_reason": "",
                "progress_status": progress_map.get(item.id, "not_started"),
            })
        modules_out.append({
            "id": mod.id,
            "title": mod.title,
            "order": mod.order,
            "description": mod.description,
            "parent": mod.parent_id,
            "container_type": mod.container_type,
            "forced_sequence": mod.forced_sequence,
            "progress_tracking_enabled": mod.progress_tracking_enabled,
            "appearance": mod.appearance or "",
            "is_required": mod.is_required,
            "locked": False,
            "lock_reason": "",
            "content_items": items_out,
        })
    return {"modules": modules_out, "is_staff": staff}


# ---------------------------------------------------------------------------
# Progress tracking
# ---------------------------------------------------------------------------

def mark_started(*, item: ContentItem, user) -> ContentProgress:
    enrollment = _require_learner_enrollment(item, user)
    progress, _ = ContentProgress.objects.get_or_create(
        enrollment=enrollment, content_item=item,
    )
    if progress.started_at is None:
        progress.started_at = timezone.now()
        progress.save(update_fields=["started_at", "updated_at"])
    from academic.services import completion_service
    completion_service.sync_content_item_started(item, user)
    return progress


def mark_completed(*, item: ContentItem, user) -> ContentProgress:
    enrollment = _require_learner_enrollment(item, user)
    progress, _ = ContentProgress.objects.get_or_create(
        enrollment=enrollment, content_item=item,
    )
    now = timezone.now()
    changed = False
    if progress.started_at is None:
        progress.started_at = now
        changed = True
    newly_completed = progress.completed_at is None
    if newly_completed:
        progress.completed_at = now
        changed = True
    if changed:
        progress.save(update_fields=["started_at", "completed_at", "updated_at"])
    if newly_completed:
        # Finishing an item is what a CONTENT_COMPLETION / COURSE_COMPLETED
        # achievement measures, so this learner's awards are recomputed once
        # the write commits. Re-marking an already-complete item is not an
        # event and does not trigger a pass.
        from academic.services.achievements_service import after_learning_event

        after_learning_event(
            offering_id=enrollment.course_offering_id,
            student_ids=[enrollment.student_id],
            reason="content.completed",
        )
        from academic.services import completion_service
        completion_service.sync_content_item_completed(item, user)
    return progress


def _require_learner_enrollment(item: ContentItem, user) -> Enrollment:
    enrollment = _active_enrollment(user, item.module.course)
    if enrollment is None:
        raise ValidationError(
            "Progress can only be tracked for actively enrolled students."
        )
    return enrollment


# ---------------------------------------------------------------------------
# Instructor reports
# ---------------------------------------------------------------------------

def progress_matrix(offering) -> dict:
    """
    Student × content-item progress grid for one offering
    (Blackboard "Student progress" tab, row #49).
    """

    course = offering.course
    enrollments = list(
        Enrollment.objects.filter(
            course_offering=offering, status="active",
        ).select_related("student").order_by("student__last_name")
    )
    items = list(
        ContentItem.objects.filter(
            module__course=course, module__is_published=True, is_published=True,
        ).select_related("module").order_by("module__order", "order")
    )
    progress = {
        (p.enrollment_id, p.content_item_id): p.status
        for p in ContentProgress.objects.filter(
            enrollment__course_offering=offering,
        )
    }
    rows = []
    for e in enrollments:
        cells = [
            progress.get((e.id, item.id), "not_started")
            for item in items
        ]
        completed = sum(1 for c in cells if c == "completed")
        rows.append({
            "enrollment_id": e.id,
            "student_id": e.student_id,
            "student_name": e.student.get_full_name(),
            "cells": cells,
            "completed": completed,
            "total": len(items),
        })
    return {
        "offering_id": offering.id,
        "items": [
            {"id": i.id, "title": i.title, "module": i.module.title}
            for i in items
        ],
        "rows": rows,
    }
