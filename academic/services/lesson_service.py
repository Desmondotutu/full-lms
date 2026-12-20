"""Lesson activity service: jump validation, attempts, scoring and timers."""
from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from academic.models import (
    Enrollment,
    LessonAttempt,
    LessonAttemptAnswer,
    LessonGrade,
    LessonOverride,
    LessonTimer,
)

STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")
ZERO = Decimal("0.00")


def is_lesson_staff(user, lesson) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.role in STAFF_ROLES:
        return True
    offering = lesson.offering
    return offering is not None and offering.instructor_id == user.id


def _require_student_enrollment(lesson, student):
    if not Enrollment.objects.filter(
        student=student, course_offering=lesson.offering, status="active",
    ).exists():
        raise PermissionError("You are not enrolled in this course offering.")


def _ordered_pages(lesson):
    return list(lesson.pages.select_related("next_page", "prev_page").order_by("order", "id"))


def _next_sequential(pages, page):
    for index, row in enumerate(pages):
        if row.id == page.id:
            return pages[index + 1] if index + 1 < len(pages) else None
    return None


def _previous_sequential(pages, page):
    for index, row in enumerate(pages):
        if row.id == page.id:
            return pages[index - 1] if index > 0 else None
    return None


def validate_lesson_graph(lesson):
    """Return a list of graph errors for a lesson (empty = valid)."""
    errors = []
    pages = _ordered_pages(lesson)
    if not pages:
        return ["A lesson needs at least one page."]
    page_map = {p.id: p for p in pages}
    adjacency = {p.id: [] for p in pages}

    for page in pages:
        if page.next_page_id and page.next_page.lesson_id != lesson.id:
            errors.append(f"Page '{page.title or page.id}' has a next page in another lesson.")
        if page.prev_page_id and page.prev_page.lesson_id != lesson.id:
            errors.append(f"Page '{page.title or page.id}' has a previous page in another lesson.")
        if page.page_type == "question":
            answers = list(page.answers.all())
            if not answers:
                errors.append(f"Question page '{page.title or page.id}' has no answers.")
            for answer in answers:
                if answer.jump_type == "page":
                    if answer.jump_to_id is None:
                        errors.append(
                            f"Answer #{answer.id} on page '{page.title or page.id}' needs a target."
                        )
                    elif answer.jump_to.lesson_id != lesson.id:
                        errors.append(
                            f"Answer #{answer.id} on page '{page.title or page.id}' jumps outside the lesson."
                        )
                elif answer.jump_to_id and answer.jump_to.lesson_id != lesson.id:
                    errors.append(
                        f"Answer #{answer.id} on page '{page.title or page.id}' jumps outside the lesson."
                    )
            for answer in answers:
                if answer.jump_type == "page" and answer.jump_to_id in page_map:
                    adjacency[page.id].append(answer.jump_to_id)
                elif answer.jump_type == "next":
                    target = page.next_page or _next_sequential(pages, page)
                    if target is not None:
                        adjacency[page.id].append(target.id)
        elif page.page_type == "content":
            target = page.next_page or _next_sequential(pages, page)
            if target is not None:
                adjacency[page.id].append(target.id)
        elif page.page_type == "cluster":
            target = page.next_page or _next_sequential(pages, page)
            if target is not None:
                adjacency[page.id].append(target.id)

    # Cycle check: question pages may not be in a cycle. Content-only cycles
    # are allowed only when every page in the cycle opts in as a review loop.
    visited = set()
    stack = []
    in_stack = set()
    cycles = []

    def dfs(node):
        visited.add(node)
        in_stack.add(node)
        stack.append(node)
        for nxt in adjacency.get(node, []):
            if nxt not in page_map:
                continue
            if nxt not in visited:
                dfs(nxt)
            elif nxt in in_stack:
                cycles.append(list(stack[stack.index(nxt):]))
        stack.pop()
        in_stack.remove(node)

    for page in pages:
        if page.id not in visited:
            dfs(page.id)

    for cycle in cycles:
        nodes = [page_map[pid] for pid in cycle if pid in page_map]
        has_question = any(p.page_type == "question" for p in nodes)
        review_allowed = nodes and all(
            bool((p.options or {}).get("allow_review_loop")) for p in nodes
        )
        if has_question or not review_allowed:
            errors.append(
                "Lesson jumps contain a cycle that is not an allowed content review loop."
            )
            break
    return errors


def assert_valid_lesson_graph(lesson):
    errors = validate_lesson_graph(lesson)
    if errors:
        raise ValidationError({"graph": errors})


def publish_lesson(lesson, actor=None):
    if actor is not None and not is_lesson_staff(actor, lesson):
        raise PermissionError("Only staff can publish lessons.")
    assert_valid_lesson_graph(lesson)
    lesson.status = "published"
    lesson.save(update_fields=["status", "updated_at"])
    return lesson


def override_for(lesson, student):
    return LessonOverride.objects.filter(lesson=lesson, user=student).first()


def effective_time_limit(lesson, student):
    override = override_for(lesson, student)
    if override and override.time_limit_minutes is not None:
        return override.time_limit_minutes
    return lesson.time_limit_minutes


def effective_max_attempts(lesson, student):
    override = override_for(lesson, student)
    if override and override.max_attempts is not None:
        return override.max_attempts
    return lesson.max_attempts


def start_lesson_attempt(lesson, student, password=None, now=None):
    _require_student_enrollment(lesson, student)
    from academic.models import Activity
    from academic.services import availability_service
    activity = Activity.objects.filter(lesson=lesson).first()
    availability_service.check_activity_access(activity, student)
    now = now or timezone.now()
    if lesson.status != "published":
        raise ValueError("Lesson is not published.")
    if lesson.available_at and now < lesson.available_at:
        raise ValueError("Lesson is not available yet.")
    if lesson.deadline_at and now > lesson.deadline_at:
        raise ValueError("Lesson deadline has passed.")
    if lesson.depends_on_id:
        done = LessonAttempt.objects.filter(
            lesson=lesson.depends_on, student=student, status="completed",
        ).exists()
        if not done:
            raise ValueError("Complete the prerequisite lesson first.")
    if lesson.password and (password or "") != lesson.password:
        raise PermissionError("Invalid lesson password.")
    existing_attempts = LessonAttempt.objects.filter(lesson=lesson, student=student)
    live = existing_attempts.filter(status="in_progress").order_by("-id").first()
    if live is not None and not check_lesson_timeout(live, now=now):
        return live, True
    max_attempts = effective_max_attempts(lesson, student)
    if max_attempts and existing_attempts.count() >= max_attempts:
        raise ValueError("Maximum lesson attempts reached.")

    pages = _ordered_pages(lesson)
    if not pages:
        raise ValueError("This lesson has no pages.")
    attempt_number = existing_attempts.count() + 1
    minutes = effective_time_limit(lesson, student)
    deadline = now + timedelta(minutes=minutes) if minutes else None
    if deadline and lesson.deadline_at and deadline > lesson.deadline_at:
        deadline = lesson.deadline_at
    attempt = LessonAttempt.objects.create(
        lesson=lesson, student=student, attempt_number=attempt_number,
        current_page=pages[0], started_at=now, deadline_at=deadline,
    )
    LessonTimer.objects.create(
        attempt=attempt, started_at=now, last_activity_at=now,
        time_limit_seconds=minutes * 60 if minutes else None,
    )
    return attempt, False


def _projected_elapsed(attempt, now):
    timer = attempt.timer
    delta = max(0, int((now - timer.last_activity_at).total_seconds()))
    return timer.elapsed_seconds + delta


def _touch_timer(attempt, now):
    timer = attempt.timer
    elapsed = _projected_elapsed(attempt, now)
    timer.elapsed_seconds = elapsed
    timer.last_activity_at = now
    timer.save(update_fields=["elapsed_seconds", "last_activity_at", "updated_at"])
    attempt.time_spent_seconds = elapsed
    attempt.save(update_fields=["time_spent_seconds", "current_page"])
    return elapsed


def check_lesson_timeout(attempt, now=None):
    if attempt.status != "in_progress":
        return True
    now = now or timezone.now()
    timer = attempt.timer
    elapsed = _projected_elapsed(attempt, now)
    expired = bool(attempt.deadline_at and now > attempt.deadline_at)
    if timer.time_limit_seconds is not None and elapsed >= timer.time_limit_seconds:
        expired = True
    if expired:
        finish_lesson_attempt(attempt, now=now)
        return True
    return False


def finish_lesson_attempt(attempt, now=None):
    if attempt.status == "completed":
        return attempt
    now = now or timezone.now()
    if hasattr(attempt, "timer") and attempt.timer.last_activity_at != now:
        _touch_timer(attempt, now)
    lesson = attempt.lesson
    question_pages = list(
        attempt.lesson.pages.filter(page_type="question").select_related(),
    )
    max_score = sum((p.points for p in question_pages), ZERO)
    score = ZERO
    for page in question_pages:
        best = ZERO
        for row in LessonAttemptAnswer.objects.filter(attempt=attempt, page=page):
            if row.score > best:
                best = row.score
        score += best
    fraction = (score / max_score) if max_score > 0 else ZERO
    grade = (fraction * lesson.max_grade).quantize(ZERO, rounding=ROUND_HALF_UP)
    passed = grade >= lesson.pass_grade
    attempt.status = "completed"
    attempt.completed_at = now
    attempt.score = score.quantize(ZERO, rounding=ROUND_HALF_UP)
    attempt.max_score = max_score.quantize(ZERO, rounding=ROUND_HALF_UP)
    attempt.passed = passed
    attempt.save(update_fields=[
        "status", "completed_at", "score", "max_score", "passed",
    ])
    if lesson.grade_enabled and not lesson.practice:
        existing = LessonGrade.objects.filter(
            lesson=lesson, student=attempt.student,
        ).first()
        if existing is not None and lesson.use_max_grade and existing.grade >= grade:
            existing.max_grade = lesson.max_grade
            existing.save(update_fields=["max_grade", "updated_at"])
        else:
            LessonGrade.objects.update_or_create(
                lesson=lesson, student=attempt.student,
                defaults={
                    "grade": grade, "max_grade": lesson.max_grade,
                    "passed": passed, "attempt": attempt,
                },
            )
    from academic.services import completion_service
    completion_service.sync_lesson_completed(lesson, attempt.student, passed)
    return attempt


def navigate_lesson(attempt, page_id=None, direction=None, now=None):
    now = now or timezone.now()
    if attempt.status != "in_progress":
        raise ValueError("Lesson attempt is not in progress.")
    if check_lesson_timeout(attempt, now=now):
        raise ValueError("Lesson time limit reached. The attempt is now completed.")
    pages = _ordered_pages(attempt.lesson)
    page_map = {p.id: p for p in pages}
    current = attempt.current_page or pages[0]
    if page_id is not None:
        target = page_map.get(int(page_id))
        if target is None:
            raise ValueError("Page does not belong to this lesson.")
    elif direction == "next":
        target = current.next_page or _next_sequential(pages, current)
    elif direction == "prev":
        target = current.prev_page or _previous_sequential(pages, current)
    else:
        target = current
    if target is None:
        finish_lesson_attempt(attempt, now=now)
        return {"page": None, "finished": True, "attempt": attempt}
    attempt.current_page = target
    _touch_timer(attempt, now)
    return {"page": target, "finished": False, "attempt": attempt}


def answer_lesson_question(attempt, page_id, answer_id=None, user_answer="", now=None):
    now = now or timezone.now()
    if attempt.status != "in_progress":
        raise ValueError("Lesson attempt is not in progress.")
    if check_lesson_timeout(attempt, now=now):
        raise ValueError("Lesson time limit reached. The attempt is now completed.")
    page = attempt.lesson.pages.filter(pk=page_id, page_type="question").first()
    if page is None:
        raise ValueError("Question page does not belong to this lesson.")
    answers = list(page.answers.all())
    chosen = None
    if answer_id is not None:
        chosen = next((a for a in answers if a.id == int(answer_id)), None)
        if chosen is None:
            raise ValueError("Answer does not belong to this page.")
    elif answers:
        raise ValueError("Choose one of the page answers.")
    fraction = Decimal(str(chosen.grade_fraction)) if chosen else ZERO
    if fraction < 0:
        fraction = ZERO
    if fraction > 1:
        fraction = Decimal("1")
    is_correct = fraction >= Decimal("0.9999")
    score = (fraction * page.points).quantize(ZERO, rounding=ROUND_HALF_UP)
    retry_count = LessonAttemptAnswer.objects.filter(
        attempt=attempt, page=page,
    ).count() + 1
    attempt_answer = LessonAttemptAnswer.objects.create(
        attempt=attempt, page=page, answer=chosen,
        user_answer=user_answer or (chosen.answer if chosen else ""),
        is_correct=is_correct, score=score, attempt_count=retry_count,
    )
    target = None
    if chosen is not None:
        if chosen.jump_type == "page":
            target = chosen.jump_to
        elif chosen.jump_type == "next":
            pages = _ordered_pages(attempt.lesson)
            target = page.next_page or _next_sequential(pages, page)
        else:
            target = None
    else:
        pages = _ordered_pages(attempt.lesson)
        target = page.next_page or _next_sequential(pages, page)
    finished = target is None
    if finished:
        finish_lesson_attempt(attempt, now=now)
    else:
        attempt.current_page = target
        _touch_timer(attempt, now)
    return {
        "answer": attempt_answer,
        "is_correct": is_correct,
        "score": score,
        "fraction": fraction,
        "feedback": chosen.response if chosen else "",
        "next_page": target.id if target else None,
        "finished": finished,
        "attempt": attempt,
    }


def lesson_attempt_state(attempt, now=None):
    now = now or timezone.now()
    lesson = attempt.lesson
    elapsed = (
        _projected_elapsed(attempt, now)
        if attempt.status == "in_progress" and hasattr(attempt, "timer")
        else attempt.time_spent_seconds
    )
    remaining = None
    if attempt.status == "in_progress":
        if attempt.deadline_at:
            remaining = max(0, int((attempt.deadline_at - now).total_seconds()))
        if hasattr(attempt, "timer") and attempt.timer.time_limit_seconds is not None:
            limit_remaining = max(0, attempt.timer.time_limit_seconds - elapsed)
            remaining = min(remaining, limit_remaining) if remaining is not None else limit_remaining
    grade_row = LessonGrade.objects.filter(lesson=lesson, student=attempt.student).first()
    return {
        "id": attempt.id,
        "lesson": lesson.id,
        "student": attempt.student_id,
        "attempt_number": attempt.attempt_number,
        "status": attempt.status,
        "current_page": attempt.current_page_id,
        "started_at": attempt.started_at,
        "deadline_at": attempt.deadline_at,
        "completed_at": attempt.completed_at,
        "score": str(attempt.score) if attempt.score is not None else None,
        "max_score": str(attempt.max_score) if attempt.max_score is not None else None,
        "passed": attempt.passed,
        "time_spent_seconds": elapsed,
        "remaining_seconds": remaining,
        "grade": str(grade_row.grade) if grade_row else None,
        "max_grade": str(lesson.max_grade),
    }


def review_payload(attempt, user=None):
    lesson = attempt.lesson
    if user is not None and not is_lesson_staff(user, lesson):
        if attempt.student_id != user.id:
            raise PermissionError("You do not have access to this lesson attempt.")
        override = override_for(lesson, attempt.student)
        allow = override.allow_review if override and override.allow_review is not None else lesson.allow_review
        if not allow:
            raise PermissionError("Review is not allowed for this lesson.")
    pages = []
    answer_rows = {
        row.page_id: row
        for row in attempt.answers.order_by("-created_at", "-id")
    }
    for page in _ordered_pages(lesson):
        row = answer_rows.get(page.id)
        page_data = {
            "id": page.id,
            "title": page.title,
            "page_type": page.page_type,
            "content": page.content,
            "order": page.order,
            "selected_answer": row.answer_id if row else None,
            "is_correct": row.is_correct if row else None,
            "score": str(row.score) if row else None,
        }
        if page.page_type == "question":
            page_data["answers"] = [
                {
                    "id": a.id, "answer": a.answer, "response": a.response,
                    "grade_fraction": str(a.grade_fraction),
                    "jump_type": a.jump_type, "jump_to": a.jump_to_id,
                }
                for a in page.answers.all()
            ]
        pages.append(page_data)
    return {
        "attempt": attempt.id,
        "lesson": lesson.id,
        "status": attempt.status,
        "pages": pages,
    }
