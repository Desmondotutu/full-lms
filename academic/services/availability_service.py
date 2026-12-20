"""
Availability tree evaluation for sections, activities and content items.

Phase 0 Moodle spec. Legacy ContentAvailabilityRule rules on ContentItem still
run through content_delivery_service; this service adds boolean trees stored in
AvailabilityNode and base visibility/date checks for sections and activities.
"""
from types import SimpleNamespace

from django.utils import timezone

from academic.models import (
    Activity,
    AvailabilityNode,
    ContentItem,
    CourseSection,
)

_LEGACY_TYPES = {
    "performance": "performance",
    "grade": "performance",
    "sequence": "sequence",
    "user": "user",
    "group": "group",
    "certificate": "certificate",
    "regulatory": "regulatory",
}


def _state(available=False, reasons=None):
    from academic.services.content_delivery_service import AvailabilityState
    return AvailabilityState(available=available, reasons=list(reasons or []))


def _owner_course(owner_type, owner_id):
    if owner_type == "section":
        section = CourseSection.objects.select_related("course").filter(pk=owner_id).first()
        return section.course if section else None
    if owner_type == "activity":
        activity = Activity.objects.select_related("course").filter(pk=owner_id).first()
        return activity.course if activity else None
    if owner_type == "content_item":
        item = ContentItem.objects.select_related("module__course").filter(pk=owner_id).first()
        return item.module.course if item else None
    return None


def _parse_dt(value):
    from academic.services.content_delivery_service import _parse_dt as parse
    return parse(value)


def _eval_condition(node, user, enrollment, course, at=None):
    params = node.params or {}
    ctype = node.condition_type
    now = at or timezone.now()

    if ctype == "date":
        release_at = params.get("release_at")
        hide_at = params.get("hide_at")
        if release_at:
            dt = _parse_dt(release_at)
            if dt is None:
                return False, "Release date is misconfigured."
            if now < dt:
                return False, "Not available yet."
        if hide_at:
            dt = _parse_dt(hide_at)
            if dt is None:
                return False, "Hide date is misconfigured."
            if now >= dt:
                return False, "No longer available."
        return True, ""

    if ctype == "completion":
        activity_id = params.get("activity_id")
        item_id = params.get("content_item_id")
        required = params.get("state", "complete")
        if activity_id:
            from academic.models import ActivityCompletion
            completion = ActivityCompletion.objects.filter(
                activity_id=activity_id, user=user,
            ).first()
            if completion is None:
                return False, node.description or "Complete the required activity first."
            if required == "pass":
                ok = completion.is_passed
            elif required == "incomplete":
                ok = not completion.is_complete
            else:
                ok = completion.is_complete
            if not ok:
                return False, node.description or "Complete the required activity first."
            return True, ""
        if item_id:
            if not enrollment:
                return False, node.description or "Complete the required item first."
            from academic.models import ContentProgress
            done = ContentProgress.objects.filter(
                enrollment=enrollment, content_item_id=item_id,
                completed_at__isnull=False,
            ).exists()
            if required == "incomplete":
                return (not done), ("" if not done else (node.description or "Already completed."))
            if not done:
                return False, node.description or "Complete the required item first."
            return True, ""
        return False, "Completion requirement is misconfigured."

    if ctype == "grouping":
        group_set_id = params.get("group_set_id")
        if not enrollment:
            return False, node.description or "Not released to your group."
        from academic.models.course_groups import GroupMembership
        if GroupMembership.objects.filter(
            enrollment=enrollment, group__group_set_id=group_set_id,
        ).exists():
            return True, ""
        return False, node.description or "Not released to your group."

    if ctype == "role":
        role = params.get("role")
        if getattr(user, "role", "") == role:
            return True, ""
        return False, node.description or f"Requires role {role}."

    if ctype == "profile":
        field = params.get("field")
        expected = params.get("value")
        actual = getattr(user, field, None)
        if params.get("contains"):
            ok = str(expected) in str(actual or "")
        else:
            ok = str(actual) == str(expected)
        if ok:
            return True, ""
        return False, node.description or "Profile requirement not met."

    legacy = _LEGACY_TYPES.get(ctype)
    if legacy:
        from academic.services.content_delivery_service import evaluate_rule
        fake_rule = SimpleNamespace(rule_type=legacy, params=params)
        satisfied, reason = evaluate_rule(fake_rule, user, enrollment)
        if not satisfied:
            return False, node.description or reason or "Unavailable."
        return True, ""

    return False, "Availability condition is misconfigured."


def _evaluate_nodes(owner_type, owner_id, user, enrollment, course, at=None):
    nodes = list(
        AvailabilityNode.objects.filter(
            owner_type=owner_type, owner_id=owner_id, parent__isnull=True,
        ).order_by("order", "id")
    )
    if not nodes:
        return True, []
    all_nodes = list(
        AvailabilityNode.objects.filter(
            owner_type=owner_type, owner_id=owner_id,
        ).order_by("order", "id")
    )
    children = {}
    for node in all_nodes:
        children.setdefault(node.parent_id, []).append(node)

    def eval_node(node):
        if node.node_type == "group":
            results = [eval_node(child) for child in children.get(node.pk, [])]
            passed_list = [p for p, _ in results]
            if node.operator == "or":
                passed = any(passed_list) if passed_list else False
            else:
                passed = all(passed_list) if passed_list else True
            reasons = []
            if not passed:
                reasons = [r for _, r in results if r] or [
                    "Not all availability conditions are met."
                ]
            if node.negate:
                passed = not passed
                reasons = [] if passed else ["Condition is inverted."]
            return passed, ("" if passed else (node.description or "; ".join(reasons)))
        passed, reason = _eval_condition(node, user, enrollment, course, at=at)
        if node.negate:
            passed = not passed
            reason = "" if passed else (node.description or "Condition is inverted.")
        return passed, ("" if passed else (node.description or reason))

    root_results = [eval_node(node) for node in nodes]
    failures = [reason for passed, reason in root_results if not passed]
    return (not failures), failures


def evaluate_availability(owner_type, owner_id, user, enrollment=None, at=None):
    """Evaluate one owner and return {available, hidden, reasons}."""
    from academic.services.content_delivery_service import (
        AvailabilityState,
        _active_enrollment,
        is_course_staff,
        item_state,
    )
    state = AvailabilityState(available=False)
    course = _owner_course(owner_type, owner_id)
    if course is None:
        state.add_reason("Availability target not found.")
        return state

    staff = is_course_staff(user, course)
    if staff:
        state.available = True
        return state

    if enrollment is None:
        enrollment = _active_enrollment(user, course)
    if enrollment is None:
        state.add_reason("Not enrolled in this course.")
        return state

    if owner_type == "section":
        section = CourseSection.objects.filter(pk=owner_id).first()
        if section is None:
            state.add_reason("Section not found.")
            return state
        if not section.is_visible:
            state.add_reason("Section is hidden.")
            return state
    elif owner_type == "activity":
        activity = Activity.objects.select_related("content_item").filter(pk=owner_id).first()
        if activity is None:
            state.add_reason("Activity not found.")
            return state
        if not activity.is_visible:
            state.add_reason("Activity is hidden.")
            return state
        now = at or timezone.now()
        if activity.release_at and now < activity.release_at:
            state.add_reason("Not available yet.")
            return state
        if activity.hide_at and now >= activity.hide_at:
            state.add_reason("No longer available.")
            return state
        if activity.content_item_id:
            item = activity.content_item
            item_availability = item_state(item, user, enrollment, at=at)
            if not item_availability.available:
                for reason in item_availability.reasons:
                    state.add_reason(reason)
                return state
        if activity.assessment_id:
            assessment = activity.assessment
            if assessment.status != "published":
                state.add_reason("Assessment is not published.")
                return state
    elif owner_type == "content_item":
        item = ContentItem.objects.select_related("module__course").filter(pk=owner_id).first()
        if item is None:
            state.add_reason("Content item not found.")
            return state
        item_availability = item_state(item, user, enrollment, at=at)
        if not item_availability.available:
            for reason in item_availability.reasons:
                state.add_reason(reason)
            return state

    passed, failures = _evaluate_nodes(owner_type, owner_id, user, enrollment, course, at=at)
    if not passed:
        for reason in failures:
            state.add_reason(reason)
        return state

    # An activity linked to a ContentItem also evaluates a tree attached to the
    # ContentItem itself, so both owners can carry rules.
    if owner_type == "activity":
        activity = Activity.objects.filter(pk=owner_id).first()
        if activity and activity.content_item_id:
            child_passed, child_failures = _evaluate_nodes(
                "content_item", activity.content_item_id, user, enrollment, course, at=at,
            )
            if not child_passed:
                for reason in child_failures:
                    state.add_reason(reason)
                return state

    state.available = True
    return state


def check_activity_access(activity, user):
    """Raise PermissionError when the activity is locked for this user."""
    if activity is None:
        return
    state = evaluate_availability("activity", activity.id, user)
    if not state.available:
        raise PermissionError("; ".join(state.reasons) or "Activity is locked.")
