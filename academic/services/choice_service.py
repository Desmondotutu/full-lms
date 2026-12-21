"""Choice activity service: single-question polls (Moodle mod/choice)."""
from __future__ import annotations

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from academic.models import (
    Activity,
    ChoiceAnswer,
    ChoiceOption,
    Enrollment,
)
from academic.services import availability_service, completion_service

STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")


def is_choice_staff(user, choice) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.role in STAFF_ROLES:
        return True
    return choice.offering_id is not None and choice.offering.instructor_id == user.id


def is_enrolled(choice, student) -> bool:
    if not student or not getattr(student, "is_authenticated", False):
        return False
    return Enrollment.objects.filter(
        student=student, course_offering=choice.offering, status="active",
    ).exists()


def is_open(choice, now=None) -> bool:
    now = now or timezone.now()
    if choice.time_open and now < choice.time_open:
        return False
    if choice.time_close and now > choice.time_close:
        return False
    return True


def has_answered(choice, student) -> bool:
    if not student or not getattr(student, "is_authenticated", False):
        return False
    return ChoiceAnswer.objects.filter(choice=choice, student=student).exists()


def my_answer_ids(choice, student) -> list[int]:
    if not student or not getattr(student, "is_authenticated", False):
        return []
    return list(
        ChoiceAnswer.objects.filter(choice=choice, student=student)
        .order_by("option__sort_order", "option_id")
        .values_list("option_id", flat=True)
    )


def results_visible(choice, user=None, now=None) -> bool:
    """True when ``user`` may see the vote counts for ``choice``."""
    now = now or timezone.now()
    if user is not None and getattr(user, "is_authenticated", False):
        if is_choice_staff(user, choice):
            return True
    if choice.results_visibility == "always":
        return True
    if choice.results_visibility == "never":
        return False
    if choice.results_visibility == "after_close":
        return bool(choice.time_close and now > choice.time_close)
    # after_submit: only a student who has answered sees the counts.
    return has_answered(choice, user)


def results_for(choice) -> dict:
    """Return per-option vote counts and percentages for the choice."""
    counts = {
        row["option_id"]: row["votes"]
        for row in ChoiceAnswer.objects.filter(choice=choice)
        .values("option_id")
        .annotate(votes=Count("id"))
    }
    total = sum(counts.values())
    options = ChoiceOption.objects.filter(choice=choice)
    if not choice.include_inactive:
        options = options.filter(is_active=True)
    rows = []
    for option in options.order_by("sort_order", "id"):
        votes = counts.get(option.id, 0)
        rows.append({
            "option_id": option.id,
            "text": option.text,
            "is_active": option.is_active,
            "max_answers": option.max_answers,
            "votes": votes,
            "percent": round(votes * 100 / total, 1) if total else 0.0,
        })
    return {"total_answers": total, "results": rows}


def _normalize_option_ids(choice, raw_ids) -> list[int]:
    if not isinstance(raw_ids, (list, tuple)):
        raw_ids = [raw_ids]
    ids = []
    for raw in raw_ids:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ValueError("Option ids must be integers.")
        if value not in ids:
            ids.append(value)
    if not ids:
        raise ValueError("Select at least one option.")
    if not choice.allow_multiple and len(ids) > 1:
        raise ValueError("Only one option may be selected.")
    return ids


def _check_window(choice, now):
    if choice.time_open and now < choice.time_open:
        raise ValueError("This choice is not open yet.")
    if choice.time_close and now > choice.time_close:
        raise ValueError("This choice is closed.")


def submit_choice(choice, student, option_ids=None, now=None):
    """Record or replace a student's answer for a choice."""
    if not is_enrolled(choice, student):
        raise PermissionError("You are not enrolled in this course offering.")
    if not choice.is_published:
        raise ValueError("This choice is not available.")
    availability_service.check_activity_access(
        Activity.objects.filter(choice=choice).first(), student,
    )
    now = now or timezone.now()
    _check_window(choice, now)

    ids = _normalize_option_ids(choice, option_ids)
    options = {
        option.id: option
        for option in ChoiceOption.objects.filter(choice=choice, id__in=ids)
    }
    if len(options) != len(ids):
        raise ValueError("One or more selected options are invalid.")
    for option in options.values():
        if not option.is_active:
            raise ValueError(f"Option is not available: {option.text}")

    existing = ChoiceAnswer.objects.filter(choice=choice, student=student)
    if existing.exists() and not choice.allow_update:
        raise ValueError("You have already answered this choice.")

    if choice.limit_answers:
        for option in options.values():
            if option.max_answers is None:
                continue
            used = ChoiceAnswer.objects.filter(option=option).exclude(
                student=student,
            ).count()
            if used + 1 > option.max_answers:
                raise ValueError(f"Option is full: {option.text}")

    with transaction.atomic():
        if existing.exists():
            existing.delete()
        ChoiceAnswer.objects.bulk_create([
            ChoiceAnswer(choice=choice, option=options[option_id], student=student)
            for option_id in ids
        ])
        if choice.completion_submit:
            completion_service.sync_choice_submission(choice, student)
