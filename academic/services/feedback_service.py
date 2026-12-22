"""Feedback activity service: surveys and questionnaires (Moodle mod/feedback)."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from academic.models import (
    Activity,
    Enrollment,
    Feedback,
    FeedbackAnswer,
    FeedbackOption,
    FeedbackQuestion,
    FeedbackResponse,
)
from academic.services import availability_service, completion_service

STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")
CHOICE_TYPES = ("multichoice", "dropdown", "checkbox")
TEXT_TYPES = ("text", "textarea")


def is_feedback_staff(user, feedback) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.role in STAFF_ROLES:
        return True
    return (
        feedback.offering_id is not None
        and feedback.offering.instructor_id == user.id
    )


def is_enrolled(feedback, student) -> bool:
    if not student or not getattr(student, "is_authenticated", False):
        return False
    return Enrollment.objects.filter(
        student=student, course_offering=feedback.offering, status="active",
    ).exists()


def is_open(feedback, now=None) -> bool:
    now = now or timezone.now()
    if feedback.time_open and now < feedback.time_open:
        return False
    if feedback.time_close and now > feedback.time_close:
        return False
    return True


def has_submitted(feedback, student) -> bool:
    if not student or not getattr(student, "is_authenticated", False):
        return False
    return FeedbackResponse.objects.filter(
        feedback=feedback, student=student,
    ).exists()


def _student_name(student):
    return student.get_full_name().strip() or student.email


def summary_for(feedback) -> dict:
    """Aggregate staff results for a feedback activity."""
    questions = list(
        feedback.questions.prefetch_related("options")
        .order_by("sort_order", "id")
    )
    responses = list(
        FeedbackResponse.objects.filter(feedback=feedback)
        .select_related("student")
        .order_by("submitted_at", "id")
    )
    total = len(responses)
    answers = list(
        FeedbackAnswer.objects.filter(response__feedback=feedback)
        .select_related("question", "response__student")
        .prefetch_related("selected_options")
    )
    by_question = {}
    for answer in answers:
        by_question.setdefault(answer.question_id, []).append(answer)

    rows = []
    for question in questions:
        q_answers = by_question.get(question.id, [])
        row = {
            "id": question.id,
            "text": question.text,
            "question_type": question.question_type,
            "required": question.required,
            "response_count": len(q_answers),
        }
        if question.question_type in CHOICE_TYPES:
            counts = {}
            for answer in q_answers:
                for option in answer.selected_options.all():
                    counts[option.id] = counts.get(option.id, 0) + 1
            row["options"] = [
                {
                    "option_id": option.id,
                    "text": option.text,
                    "count": counts.get(option.id, 0),
                    "percent": (
                        round(counts.get(option.id, 0) * 100 / total, 1)
                        if total else 0.0
                    ),
                }
                for option in question.options.all().order_by("sort_order", "id")
            ]
        elif question.question_type == "yesno":
            counts = {"yes": 0, "no": 0}
            for answer in q_answers:
                value = (answer.text_value or "").strip().lower()
                if value in counts:
                    counts[value] += 1
            row["options"] = [
                {
                    "option_id": value,
                    "text": "Yes" if value == "yes" else "No",
                    "count": counts[value],
                    "percent": (
                        round(counts[value] * 100 / total, 1) if total else 0.0
                    ),
                }
                for value in ("yes", "no")
            ]
        elif question.question_type == "likert":
            points = question.likert_points or 5
            values = [
                int(answer.number_value) for answer in q_answers
                if answer.number_value is not None
                and 1 <= int(answer.number_value) <= points
            ]
            counts = {point: values.count(point)
                      for point in range(1, points + 1)}
            row["likert"] = {
                "points": points,
                "min_label": question.likert_min_label,
                "max_label": question.likert_max_label,
                "mean": (round(sum(values) / len(values), 2)
                         if values else None),
                "distribution": [
                    {
                        "point": point,
                        "count": counts[point],
                        "percent": (round(counts[point] * 100 / len(values), 1)
                                    if values else 0.0),
                    }
                    for point in range(1, points + 1)
                ],
            }
            # Mirror into options/average so generic result renderers work.
            row["average"] = row["likert"]["mean"]
            row["options"] = [
                {
                    "option_id": d["point"],
                    "text": (
                        f"{d['point']} — {question.likert_min_label}"
                        if d["point"] == 1 else
                        f"{d['point']} — {question.likert_max_label}"
                        if d["point"] == points else str(d["point"])
                    ),
                    "count": d["count"],
                    "percent": d["percent"],
                }
                for d in row["likert"]["distribution"]
            ]
        elif question.question_type == "numeric":
            values = [
                answer.number_value for answer in q_answers
                if answer.number_value is not None
            ]
            row["average"] = (
                round(float(sum(values) / len(values)), 2) if values else None
            )
            row["min"] = float(min(values)) if values else None
            row["max"] = float(max(values)) if values else None
        else:
            row["answers"] = [
                {
                    "value": answer.text_value,
                    "student_name": (
                        None if feedback.anonymous
                        else _student_name(answer.response.student)
                    ),
                }
                for answer in q_answers
                if (answer.text_value or "").strip()
            ]
        rows.append(row)

    return {
        "feedback": feedback.id,
        "total_responses": total,
        "anonymous": feedback.anonymous,
        "questions": rows,
    }


def _check_window(feedback, now):
    if feedback.time_open and now < feedback.time_open:
        raise ValueError("This feedback is not open yet.")
    if feedback.time_close and now > feedback.time_close:
        raise ValueError("This feedback is closed.")


def _normalize_ids(raw):
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    ids = []
    for value in raw:
        try:
            option_id = int(value)
        except (TypeError, ValueError):
            raise ValueError("Option ids must be integers.")
        if option_id not in ids:
            ids.append(option_id)
    return ids


def _validate_answer(question, item):
    """Return (text_value, number_value, option_ids) for one answer."""
    qtype = question.question_type
    if qtype in TEXT_TYPES:
        raw = item.get("text")
        if raw is None:
            raw = item.get("value", "")
        return str(raw or "").strip(), None, []

    if qtype == "numeric":
        raw = item.get("number")
        if raw is None:
            raw = item.get("value")
        if raw is None or str(raw).strip() == "":
            return "", None, []
        try:
            return "", Decimal(str(raw).strip()), []
        except InvalidOperation:
            raise ValueError(f"Enter a number for: {question.text[:60]}")

    if qtype == "likert":
        raw = item.get("number")
        if raw is None:
            raw = item.get("value")
        if raw is None:
            raw = item.get("option")
        if raw is None or str(raw).strip() == "":
            return "", None, []
        try:
            point = int(Decimal(str(raw).strip()))
            if Decimal(str(raw).strip()) != point:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            raise ValueError(
                f"Choose a scale point for: {question.text[:60]}")
        points = question.likert_points or 5
        if not 1 <= point <= points:
            raise ValueError(
                f"Choose a point between 1 and {points} "
                f"for: {question.text[:60]}")
        return "", Decimal(point), []

    if qtype == "yesno":
        raw = item.get("text") or item.get("value") or item.get("option")
        value = str(raw or "").strip().lower()
        if not value:
            return "", None, []
        if value in ("yes", "true", "1"):
            return "yes", None, []
        if value in ("no", "false", "0"):
            return "no", None, []
        raise ValueError(f"Choose Yes or No for: {question.text[:60]}")

    raw_ids = item.get("options")
    if raw_ids is None:
        raw_ids = item.get("option")
    ids = _normalize_ids(raw_ids)
    if not ids:
        return "", None, []
    allowed = {
        option.id: option
        for option in FeedbackOption.objects.filter(question=question, id__in=ids)
    }
    if len(allowed) != len(ids):
        raise ValueError(f"Choose valid options for: {question.text[:60]}")
    if qtype in ("multichoice", "dropdown") and len(ids) > 1:
        raise ValueError(f"Choose one option for: {question.text[:60]}")
    return "", None, ids


def _validate_answers(feedback, raw_answers):
    if not isinstance(raw_answers, list):
        raise ValueError("answers must be a list.")
    questions = {
        question.id: question
        for question in feedback.questions.all()
    }
    if not questions:
        raise ValueError("This feedback has no questions.")
    provided = {}
    for item in raw_answers:
        if not isinstance(item, dict):
            raise ValueError("Each answer must be an object.")
        raw_id = item.get("question")
        try:
            question_id = int(raw_id)
        except (TypeError, ValueError):
            raise ValueError("Each answer needs a question id.")
        if question_id not in questions:
            raise ValueError("One or more questions do not belong to this feedback.")
        if question_id in provided:
            raise ValueError("Each question can be answered once.")
        provided[question_id] = item

    validated = {}
    for question in questions.values():
        item = provided.get(question.id)
        text_value, number_value, option_ids = (
            _validate_answer(question, item) if item is not None
            else ("", None, [])
        )
        is_empty = (
            not (text_value or "").strip()
            and number_value is None
            and not option_ids
        )
        if question.required and is_empty:
            raise ValueError(f"Answer the required question: {question.text[:60]}")
        if not is_empty:
            validated[question.id] = {
                "text": text_value,
                "number": number_value,
                "options": option_ids,
            }
    return validated


def submit_feedback(feedback, student, raw_answers=None, now=None):
    """Record a student's response to a feedback activity."""
    if not is_enrolled(feedback, student):
        raise PermissionError("You are not enrolled in this course offering.")
    if not feedback.is_published:
        raise ValueError("This feedback is not available.")
    availability_service.check_activity_access(
        Activity.objects.filter(feedback=feedback).first(), student,
    )
    now = now or timezone.now()
    _check_window(feedback, now)
    if (
        not feedback.multiple_submissions
        and FeedbackResponse.objects.filter(
            feedback=feedback, student=student,
        ).exists()
    ):
        raise ValueError("You have already submitted this feedback.")

    answers = _validate_answers(feedback, raw_answers or [])
    with transaction.atomic():
        response = FeedbackResponse.objects.create(
            feedback=feedback, student=student, submitted_at=now,
        )
        for question_id, values in answers.items():
            answer = FeedbackAnswer.objects.create(
                response=response,
                question_id=question_id,
                text_value=values["text"],
                number_value=values["number"],
            )
            if values["options"]:
                answer.selected_options.set(values["options"])
        if feedback.completion_submit:
            completion_service.sync_feedback_submission(feedback, student)
    return response
