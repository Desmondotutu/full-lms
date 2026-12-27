"""Phase 2 quiz delivery service.

Connects Assessment / AssessmentAttempt to the Phase 1 question engine.
Existing attempts and the legacy snapshot flow keep working when no Phase 2
settings are used.
"""
from __future__ import annotations

import random
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from django.db import transaction
from django.utils import timezone

from assessment.models import (
    AssessmentAttempt,
    AssessmentAttemptSlot,
    AssessmentOverride,
    AttemptAnswer,
    AttemptSnapshot,
    ObjectiveAnswerKey,
    QuestionUsage,
    SubmissionReceipt,
)
from assessment.services import question_engine

ZERO = Decimal("0.00")
REVIEW_INFO_TYPES = (
    "thegrade", "correctness", "responses", "correct_answers",
    "feedback", "generalfeedback", "overallfeedback",
)
REVIEW_WINDOWS = ("during", "immediately", "open", "closed")
IMMEDIATE_REVIEW_SECONDS = 300


# ---------------------------------------------------------------------------
# Overrides and access rules
# ---------------------------------------------------------------------------

def resolve_override(assessment, user, now=None):
    """Return the active override for ``user`` (direct user wins over group)."""
    overrides = list(
        AssessmentOverride.objects.filter(assessment=assessment).filter(
            models_q_user_or_group(user)
        ).order_by("-user_id", "id")
    )
    if not overrides:
        return None
    user_over = next((o for o in overrides if o.user_id == user.id), None)
    if user_over is not None:
        return user_over
    for override in overrides:
        if override.group_id and override.group.memberships.filter(
            enrollment__student=user,
        ).exists():
            return override
    return None


def models_q_user_or_group(user):
    from django.db.models import Q

    from assessment.services.group_attempt_service import member_group_ids
    group_ids = list(member_group_ids(user))
    query = Q(user=user)
    if group_ids:
        query |= Q(group_id__in=group_ids)
    return query


def effective_settings(assessment, user, now=None):
    """Merge assessment settings with an override."""
    override = resolve_override(assessment, user, now=now)
    closed = assessment.close_at or assessment.deadline
    settings = {
        "open_at": assessment.open_at,
        "close_at": closed,
        "time_limit_minutes": assessment.time_limit_minutes,
        "max_attempts": assessment.max_attempts,
        "access_code": assessment.access_code,
        "override": override,
    }
    if override is not None:
        if override.open_at is not None:
            settings["open_at"] = override.open_at
        if override.close_at is not None:
            settings["close_at"] = override.close_at
        if override.time_limit_minutes is not None:
            settings["time_limit_minutes"] = override.time_limit_minutes
        if override.max_attempts is not None:
            settings["max_attempts"] = override.max_attempts
        if override.access_code:
            settings["access_code"] = override.access_code
    return settings


def check_access_rules(assessment, user, *, provided_code="", request=None, now=None):
    """Return a list of human-readable lock reasons (empty = allowed)."""
    now = now or timezone.now()
    settings = effective_settings(assessment, user, now=now)
    reasons = []
    if settings["open_at"] and now < settings["open_at"]:
        reasons.append("Assessment is not open yet.")
    if settings["close_at"] and now > settings["close_at"]:
        reasons.append("Assessment is closed.")
    expected_code = (settings["access_code"] or "").strip()
    if expected_code and (provided_code or "").strip() != expected_code:
        reasons.append("Invalid or missing access code.")

    rules = assessment.access_rules.filter(enabled=True).order_by("sort_order", "id")
    for rule in rules:
        reason = rule.reason or f"Access rule failed: {rule.get_rule_type_display()}."
        cfg = rule.config or {}
        if rule.rule_type == "date":
            open_raw = cfg.get("open_at")
            close_raw = cfg.get("close_at")
            if open_raw and now < _parse_dt(open_raw):
                reasons.append(reason)
            if close_raw and now > _parse_dt(close_raw):
                reasons.append(reason)
        elif rule.rule_type == "password":
            code = (cfg.get("access_code") or cfg.get("password") or "").strip()
            if code and (provided_code or "").strip() != code:
                reasons.append(reason)
        elif rule.rule_type == "ip":
            allowed = cfg.get("allowed_ips") or cfg.get("allowed") or []
            if allowed and request is not None:
                ip = request.META.get("REMOTE_ADDR", "")
                if ip not in allowed:
                    reasons.append(reason)
        elif rule.rule_type == "delay":
            minutes = cfg.get("minutes")
            if minutes:
                last = AssessmentAttempt.objects.filter(
                    assessment=assessment, student=user, is_preview=False,
                ).exclude(status="in_progress").order_by("-submitted_at").first()
                if last and last.submitted_at:
                    ready_at = last.submitted_at + timezone.timedelta(minutes=minutes)
                    if now < ready_at:
                        reasons.append(reason)
    # Legacy cooldown_minutes behaves like a delay rule.
    if assessment.cooldown_minutes:
        last = AssessmentAttempt.objects.filter(
            assessment=assessment, student=user, is_preview=False,
        ).exclude(status="in_progress").order_by("-submitted_at").first()
        if last and last.submitted_at:
            ready_at = last.submitted_at + timezone.timedelta(
                minutes=assessment.cooldown_minutes,
            )
            if now < ready_at:
                reasons.append("Please wait before starting another attempt.")
    return reasons


def _parse_dt(value):
    if hasattr(value, "tzinfo"):
        return value
    from django.utils.dateparse import parse_datetime
    parsed = parse_datetime(str(value))
    return parsed or timezone.now()


# ---------------------------------------------------------------------------
# Layout and attempt creation
# ---------------------------------------------------------------------------

def attempt_seed(attempt) -> str:
    """The per-attempt randomization seed every delivery surface uses.

    The snapshot froze it at attempt start; layout/review calls derive
    the same question/option order from it, so a resumed attempt shows
    exactly the paper the student started. Legacy attempts without a
    snapshot fall back to a seed derived from the attempt id — still
    stable for that attempt, still different across attempts.
    """
    snapshot = getattr(attempt, "snapshot", None)
    seed = getattr(snapshot, "randomization_seed", None)
    return seed or f"attempt:{attempt.id}"


def _question_entry(version, points, *, seed=None, shuffle_options=False):
    # P0b: freeze the sanitized content projection, not just stem/options
    # — matching pairs, ordering items, passages and fill-blank stems
    # live only in content, and the raw blob carries answer keys.
    from assessment.services.question_engine import render_question

    rendered = render_question(
        version, seed=seed, shuffle_options=shuffle_options)
    return {
        "id": version.id,
        "stem": rendered["stem"],
        "options": rendered["content"].get("options", []),
        "content": rendered["content"],
        "question_type": version.question.question_type,
        "points": str(points),
    }


def build_snapshot_data(assessment, *, seed=None, include_answers=True):
    """Freeze the quiz paper.  Random pools are resolved once here.

    P1 (E2): ``shuffle_questions`` / ``shuffle_options`` are honoured
    here, driven by the per-attempt ``seed`` (a fresh uuid per attempt
    start, frozen on the snapshot). The same seed reproduces the same
    paper — resume/layout derive the identical order — while different
    attempts get different papers. Question order is shuffled within
    each section (sections carry their own instructions/timing, so
    they stay structural); for slot-configured quizzes the questions
    shuffle globally and page sizes are preserved by reassigning the
    original page sequence onto the shuffled order.
    """
    rng = random.Random(seed or "fixed")
    shuffle_q = bool(assessment.shuffle_questions)
    shuffle_o = bool(assessment.shuffle_options)
    snapshot = {"title": assessment.title, "sections": []}
    configured = list(assessment.slots.all().order_by("page", "sort_order", "slot_number"))
    if configured:
        section = {"title": "Quiz", "instructions": "", "page_breaks": 0, "questions": []}
        for slot in configured:
            versions = _resolve_slot_versions(slot, rng)
            for version in versions:
                points = slot.max_mark if slot.max_mark is not None else (
                    version.default_mark or version.points
                )
                question = _question_entry(
                    version, points, seed=seed, shuffle_options=shuffle_o)
                question["page"] = slot.page
                question["slot_number"] = slot.slot_number
                section["questions"].append(question)
        if shuffle_q and len(section["questions"]) > 1:
            pages = [q["page"] for q in section["questions"]]
            rng.shuffle(section["questions"])
            for position, question in enumerate(section["questions"], start=1):
                question["page"] = pages[position - 1]
                question["slot_number"] = position
        snapshot["sections"].append(section)
        return snapshot

    for section in assessment.sections.all().order_by("order", "id"):
        assigned = list(
            section.assigned_questions.select_related(
                "question_version__question",
            ).order_by("order", "id")
        )
        pool_count = section.pool_count
        if pool_count and pool_count < len(assigned):
            assigned = rng.sample(assigned, pool_count)
        if section.randomize_questions or shuffle_q:
            assigned = list(assigned)
            rng.shuffle(assigned)
        sec_data = {
            "title": section.title,
            "instructions": section.instructions,
            "page_breaks": section.page_breaks,
            "questions": [],
        }
        for sq in assigned:
            qv = sq.question_version
            q = _question_entry(
                qv, sq.effective_points, seed=seed,
                shuffle_options=shuffle_o)
            q["section_order"] = section.order
            q["question_order"] = sq.order
            sec_data["questions"].append(q)
        snapshot["sections"].append(sec_data)
    return snapshot


def _resolve_slot_versions(slot, rng):
    mode = slot.reference_mode
    if mode == "specific":
        return [slot.question_version] if slot.question_version_id else []
    if mode == "latest":
        versions = []
        if slot.bank_entry_id:
            version = slot.bank_entry.versions.filter(status="ready").order_by(
                "-version_number",
            ).first() or slot.bank_entry.versions.order_by("-version_number").first()
            if version is not None:
                versions.append(version)
        elif slot.question_version_id:
            versions.append(slot.question_version)
        return versions
    if mode == "random" and slot.set_reference_id:
        ref = slot.set_reference
        entries = list(ref.matching_entries().order_by("id"))
        count = slot.random_count or ref.count or 1
        if count < len(entries):
            entries = rng.sample(entries, count)
        versions = []
        for entry in entries:
            version = entry.versions.filter(status="ready").order_by(
                "-version_number",
            ).first() or entry.versions.order_by("-version_number").first()
            if version is not None:
                versions.append(version)
        return versions
    return []


def attach_engine(attempt, assessment, snapshot_data, *, seed=None, user=None):
    """Create frozen attempt slots and question engine rows for an attempt."""
    from assessment.models import AssessmentAttemptSlot as Slot

    existing = attempt.attempt_slots.exists()
    if existing:
        return list(attempt.attempt_slots.select_related("question_attempt"))
    usage, _ = QuestionUsage.objects.get_or_create(
        context_type="assessment_attempt", context_id=attempt.id,
        component="mod_quiz",
        defaults={
            "behaviour": assessment.question_behaviour,
            "created_by": attempt.student,
        },
    )
    slot_rows = []
    slot_number = 0
    default_per_page = assessment.questions_per_page or 0
    page = 1
    count_on_page = 0
    for section_index, section in enumerate(snapshot_data.get("sections", [])):
        for q_index, question in enumerate(section.get("questions", [])):
            slot_number += 1
            if "page" in question:
                page = question["page"]
            elif default_per_page and count_on_page >= default_per_page:
                page += 1
                count_on_page = 0
            count_on_page += 1
            from assessment.models import QuestionVersion
            version = QuestionVersion.objects.select_related("question").get(
                id=question["id"],
            )
            q_attempt = question_engine.start_question_attempt(
                usage, slot_number, version,
                behaviour=assessment.question_behaviour,
                max_mark=Decimal(str(question.get("points") or 1)),
            )
            row = Slot.objects.create(
                attempt=attempt,
                slot_number=slot_number,
                page=int(page),
                question_version=version,
                max_mark=Decimal(str(question.get("points") or 1)),
                question_attempt=q_attempt,
                sort_order=slot_number,
            )
            slot_rows.append(row)
    return slot_rows


def create_preview_attempt(assessment, user):
    """Create a preview attempt flagged and excluded from reports/limits."""
    if not is_staff_user(user, assessment):
        raise PermissionError("Only staff can start a preview attempt.")
    now = timezone.now()
    settings = effective_settings(assessment, user, now=now)
    minutes = settings["time_limit_minutes"] or 120
    seed = uuid4().hex
    data = build_snapshot_data(assessment, seed=seed)
    with transaction.atomic():
        attempt = AssessmentAttempt.objects.create(
            assessment=assessment, student=user,
            attempt_number=0, deadline_at=now + timezone.timedelta(minutes=minutes),
            status="in_progress", is_preview=True,
        )
        AttemptSnapshot.objects.create(
            attempt=attempt, assessment_data=data, randomization_seed=seed,
        )
        attach_engine(attempt, assessment, data, seed=seed, user=user)
    return attempt


# ---------------------------------------------------------------------------
# Attempt actions (engine-backed)
# ---------------------------------------------------------------------------

def current_slot(attempt, slot_number):
    try:
        return attempt.attempt_slots.select_related(
            "question_attempt", "question_version__question",
        ).get(slot_number=slot_number)
    except AssessmentAttemptSlot.DoesNotExist:
        return None


def can_access_attempt(attempt, user):
    """True when ``user`` owns the attempt, shares its group, or is staff."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if is_staff_user(user, attempt.assessment):
        return True
    if attempt.student_id == user.id:
        return True
    if attempt.group_id and attempt.group.memberships.filter(
        enrollment__student=user,
    ).exists():
        return True
    return False


def save_slot_answer(attempt, slot_number, answer_data, *, action="save",
                     sequence_number=None, user=None):
    """Save one slot answer through the question engine and sync legacy rows."""
    if user is not None and not can_access_attempt(attempt, user):
        raise PermissionError("You do not have access to this attempt.")
    if attempt.status != "in_progress":
        raise ValueError("Attempt is not in progress.")
    if attempt.is_timed_out and attempt.assessment.overdue_handling != "graceperiod":
        raise ValueError("Attempt is overdue.")
    slot = current_slot(attempt, slot_number)
    if slot is None or slot.question_attempt is None:
        raise ValueError("Slot not found for this attempt.")
    step = question_engine.process_step(
        slot.question_attempt, action, data=answer_data,
        sequence_number=sequence_number, user=user,
    )
    q_attempt = slot.question_attempt
    q_attempt.refresh_from_db()
    fraction = q_attempt.final_fraction
    score = None
    if fraction is not None:
        score = (fraction * slot.max_mark).quantize(ZERO, rounding=ROUND_HALF_UP)
    existing_answer = AttemptAnswer.objects.filter(
        attempt=attempt, question_version=slot.question_version,
    ).first()
    attempt_answer, _ = AttemptAnswer.objects.update_or_create(
        attempt=attempt, question_version=slot.question_version,
        defaults={
            # Flagging must not erase the saved answer it annotates.
            "answer_data": (
                existing_answer.answer_data
                if action == "flag" and existing_answer is not None
                else answer_data
            ),
            "status": "saved" if action in ("save", "flag") else "submitted",
            "section_order": slot.page,
            "question_order": slot.slot_number,
            "score": score,
            "is_correct": (
                fraction >= Decimal("0.9999") if fraction is not None else None
            ),
        },
    )
    attempt.record_activity()
    return step, attempt_answer


def grade_attempt_engine(attempt, *, regrade=False):
    """Grade engine slots and sync AttemptAnswer / attempt totals."""
    slots = list(
        attempt.attempt_slots.select_related(
            "question_attempt", "question_version__question",
        ).order_by("slot_number")
    )
    if not slots:
        from assessment.services.auto_grader import grade_attempt
        return grade_attempt(attempt)

    earned = ZERO
    possible = ZERO
    graded = pending_manual = unanswered = 0
    for slot in slots:
        qa = slot.question_attempt
        version = slot.question_version
        question_type = version.question.question_type
        possible += slot.max_mark
        answer_row = AttemptAnswer.objects.filter(
            attempt=attempt, question_version=version,
        ).first()
        if qa is None:
            continue
        steps = list(qa.steps.order_by("sequence_number"))
        latest = steps[-1] if steps else None
        answer_data = None
        if latest is not None:
            answer_data = latest.response.get("answer")
            if answer_data is None:
                for step_data in latest.data.all():
                    if step_data.name == "answer":
                        answer_data = step_data.value
        if answer_data is None and answer_row is not None:
            # Legacy autosave writes AttemptAnswer only; use it as fallback.
            answer_data = answer_row.answer_data
        if answer_row is None and answer_data is None:
            unanswered += 1
            continue
        if question_type in question_engine.MANUAL_TYPES:
            # A marker's final fraction counts even for a blank answer
            # (grading a blank script is a decision, not an absence);
            # without one, a blank is unanswered and an answered essay
            # is pending manual grading — including parallel grading
            # awaiting its second mark or a moderation decision (E20),
            # where the fraction is deliberately withheld.
            if qa.final_fraction is None and answer_data is None and (
                    answer_row is None or not answer_row.answer_data):
                unanswered += 1
                continue
            if qa.final_fraction is None:
                pending_manual += 1
                continue
        if qa.final_fraction is None and qa.current_state == "needsgrading":
            pending_manual += 1
            continue
        if qa.final_fraction is None and answer_data is not None:
            # Deferred feedback stores the answer on save and grades here.
            result = question_engine.evaluate_answer(
                version, answer_data, seed=attempt_seed(attempt))
            if result is None:
                pending_manual += 1
                continue
            ratio, correct, feedback = result
            qa.current_state = question_engine._graded_state(ratio, correct)
            qa.final_fraction = ratio.quantize(Decimal("0.0001"))
            qa.save(update_fields=["current_state", "final_fraction", "updated_at"])
        if regrade and answer_data is not None:
            result = question_engine.evaluate_answer(
                version, answer_data, seed=attempt_seed(attempt))
            if result is None:
                pending_manual += 1
                continue
            ratio, correct, feedback = result
            qa.current_state = question_engine._graded_state(ratio, correct)
            qa.final_fraction = ratio.quantize(Decimal("0.0001"))
            qa.save(update_fields=["current_state", "final_fraction", "updated_at"])
        fraction = qa.final_fraction
        if fraction is None:
            if qa.current_state == "todo":
                unanswered += 1
                continue
            pending_manual += 1
            continue
        score = (fraction * slot.max_mark).quantize(ZERO, rounding=ROUND_HALF_UP)
        if answer_row is None:
            answer_row = AttemptAnswer.objects.create(
                attempt=attempt, question_version=version,
                section_order=slot.page, question_order=slot.slot_number,
                answer_data=answer_data if isinstance(answer_data, dict) else {},
                status="submitted",
            )
        answer_row.score = score
        answer_row.is_correct = fraction >= Decimal("0.9999")
        answer_row.save(update_fields=["score", "is_correct"])
        earned += score
        graded += 1

    report = {
        "graded": graded, "pending_manual": pending_manual,
        "unanswered": unanswered, "possible": str(possible),
        "total_score": None, "percentage": None, "passed": None,
    }
    if pending_manual == 0 and possible > 0:
        percentage = (earned * 100 / possible).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP,
        )
        passing = attempt.assessment.passing_score_pct
        attempt.total_score = earned.quantize(ZERO, rounding=ROUND_HALF_UP)
        attempt.percentage = percentage
        attempt.passed = percentage >= passing if passing is not None else None
        attempt.save(update_fields=["total_score", "percentage", "passed"])
        report.update({
            "total_score": str(attempt.total_score),
            "percentage": str(attempt.percentage),
            "passed": attempt.passed,
        })
    elif pending_manual > 0 and attempt.total_score is not None:
        # Totals are not final while manual grading is pending (e.g.
        # parallel grading awaiting the second mark / moderation):
        # withdraw any earlier total rather than present it as final.
        attempt.total_score = None
        attempt.percentage = None
        attempt.passed = None
        attempt.save(update_fields=["total_score", "percentage", "passed"])
    from assessment.services.gradebook_sync import sync_attempt_to_gradebook
    sync_attempt_to_gradebook(attempt)
    return report


def regrade_attempt(attempt):
    """Re-evaluate a submitted attempt after keys or question rows change."""
    if attempt.attempt_slots.exists():
        for slot in attempt.attempt_slots.select_related(
            "question_attempt", "question_version__question",
        ):
            qa = slot.question_attempt
            if qa is None or qa.current_state == "needsgrading":
                continue
            answer_row = AttemptAnswer.objects.filter(
                attempt=attempt, question_version=slot.question_version,
            ).first()
            answer_data = answer_row.answer_data if answer_row else None
            if answer_data is None:
                steps = list(qa.steps.order_by("sequence_number"))
                if steps:
                    answer_data = steps[-1].response.get("answer")
            if answer_data is None:
                continue
            result = question_engine.evaluate_answer(
                slot.question_version, answer_data,
                seed=attempt_seed(attempt))
            if result is None:
                continue
            ratio, correct, _ = result
            qa.current_state = question_engine._graded_state(ratio, correct)
            qa.final_fraction = ratio.quantize(Decimal("0.0001"))
            qa.save(update_fields=["current_state", "final_fraction", "updated_at"])
        return grade_attempt_engine(attempt, regrade=True)
    from assessment.services.auto_grader import grade_attempt
    return grade_attempt(attempt)


def manual_grade_slot(attempt, slot_number, fraction, *, comment="", grader=None,
                      sequence_number=None):
    """Grade one slot by hand.

    P1 (E18/E20): the mark is also recorded as a ``ManualMarking`` so
    blind/parallel state exists for the results UI. In ``double`` mode
    the grader's fraction is *their* mark, not the final grade: the
    final grade is applied only when the pair reconciles (average
    within tolerance) or a moderator decides — until then the slot
    stays ``needsgrading`` and attempt totals stay pending. In
    ``none``/``blind`` mode behaviour is unchanged (the mark applies
    immediately), with ``is_blind`` recorded under blind grading.
    """
    if grader is not None and not is_staff_user(grader, attempt.assessment):
        raise PermissionError("Only staff can grade attempts.")
    slot = current_slot(attempt, slot_number)
    if slot is None or slot.question_attempt is None:
        raise ValueError("Slot not found for this attempt.")
    assessment = attempt.assessment
    mode = assessment.anonymous_grading
    frac_in = Decimal(str(fraction))
    if frac_in < 0 or frac_in > 1:
        raise ValueError("Fraction must be between 0 and 1.")
    answer_row, _ = AttemptAnswer.objects.get_or_create(
        attempt=attempt, question_version=slot.question_version,
        defaults={
            "section_order": slot.page,
            "question_order": slot.slot_number,
            "status": "submitted",
        },
    )

    if mode == "double" and grader is not None:
        from assessment.services.grading_modes import record_manual_mark

        score = (frac_in * slot.max_mark).quantize(
            ZERO, rounding=ROUND_HALF_UP)
        marking, reconciliation = record_manual_mark(
            answer_row, grader, score, slot.max_mark, comment=comment)
        # Record the grader's step for the audit trail without letting
        # it set the final fraction: reconciliation owns that. The
        # engine step is written, then the fraction is restored to
        # whatever reconciliation decided (final, or None while the
        # pair is incomplete / in moderation).
        step = question_engine.manual_grade(
            slot.question_attempt, frac_in, comment=comment, grader=grader,
            sequence_number=sequence_number,
        )
        q_attempt = slot.question_attempt
        q_attempt.refresh_from_db()
        final = reconciliation["final_score"] if reconciliation else None
        if final is not None:
            # The step above overwrote the fraction with this grader's
            # own mark; put the reconciled final back.
            from assessment.services.grading_modes import _apply_final

            answer_row.refresh_from_db()
            _apply_final(answer_row, final, slot.max_mark)
        if final is None:
            if q_attempt.final_fraction is not None:
                q_attempt.final_fraction = None
                q_attempt.current_state = "needsgrading"
                q_attempt.save(update_fields=[
                    "final_fraction", "current_state", "updated_at"])
            answer_row.refresh_from_db()
            if answer_row.score is not None:
                answer_row.score = None
                answer_row.is_correct = None
                answer_row.save(update_fields=["score", "is_correct"])
        grading = grade_attempt_engine(attempt)
        grading["parallel"] = {
            "reconciliation_status": reconciliation["reconciliation_status"],
            "final_score": str(final) if final is not None else None,
            "discrepancy_flagged": reconciliation["discrepancy_flagged"],
            "marking": marking.id,
            "is_secondary": marking.is_secondary,
        }
        return step, grading

    step = question_engine.manual_grade(
        slot.question_attempt, fraction, comment=comment, grader=grader,
        sequence_number=sequence_number,
    )
    q_attempt = slot.question_attempt
    q_attempt.refresh_from_db()
    frac = q_attempt.final_fraction
    score = (frac * slot.max_mark).quantize(ZERO, rounding=ROUND_HALF_UP)
    AttemptAnswer.objects.update_or_create(
        attempt=attempt, question_version=slot.question_version,
        defaults={
            "score": score,
            "is_correct": frac >= Decimal("0.9999"),
            "status": "submitted",
        },
    )
    if grader is not None:
        from assessment.services.grading_modes import record_manual_mark

        answer_row.refresh_from_db()
        record_manual_mark(
            answer_row, grader, score, slot.max_mark, comment=comment)
    grading = grade_attempt_engine(attempt)
    return step, grading


def check_overdue(attempt, now=None):
    """Apply overdue handling: autosubmit, graceperiod or abandon."""
    now = now or timezone.now()
    if attempt.status != "in_progress" or attempt.is_preview:
        return {"status": attempt.status}
    deadline = attempt.deadline_at
    assessment = attempt.assessment
    grace_until = deadline + timezone.timedelta(
        minutes=assessment.overdue_grace_minutes or 0,
    )
    if now <= deadline:
        return {"status": "in_progress", "remaining_seconds": attempt.remaining_seconds}
    if assessment.overdue_handling == "graceperiod" and now <= grace_until:
        return {
            "status": "in_progress", "grace": True,
            "grace_until": grace_until, "remaining_seconds": 0,
        }
    with transaction.atomic():
        attempt.refresh_from_db()
        if attempt.status != "in_progress":
            return {"status": attempt.status}
        if assessment.overdue_handling == "abandon":
            attempt.status = "abandoned"
            attempt.submitted_at = now
            attempt.save(update_fields=["status", "submitted_at", "updated_at"])
            return {"status": "abandoned"}
        attempt.status = "timed_out"
        attempt.submitted_at = now
        if not attempt.idempotency_key:
            attempt.idempotency_key = uuid4().hex
        attempt.save(update_fields=["status", "submitted_at", "idempotency_key", "updated_at"])
        if not hasattr(attempt, "receipt"):
            answers = attempt.answers.all()
            SubmissionReceipt.objects.create(
                attempt=attempt,
                receipt_id=uuid4().hex,
                sections_completed=assessment.sections.count(),
                total_questions=answers.count(),
                questions_answered=answers.filter(
                    status__in=["saved", "submitted", "flagged"],
                ).count(),
                questions_flagged=answers.filter(status="flagged").count(),
                time_spent_total_seconds=attempt.accumulated_time_seconds,
            )
        grading = grade_attempt_engine(attempt)
        attempt.refresh_from_db()
        return {"status": attempt.status, "grading": grading}


# ---------------------------------------------------------------------------
# Review matrix
# ---------------------------------------------------------------------------

def review_window(attempt, now=None):
    now = now or timezone.now()
    if attempt.status == "in_progress":
        return "during"
    assessment = attempt.assessment
    override = resolve_override(assessment, attempt.student, now=now)
    close = (
        (override.close_at if override and override.close_at else None)
        or assessment.close_at
        or assessment.deadline
    )
    if close is not None and now > close:
        return "closed"
    submitted = attempt.submitted_at or now
    if now <= submitted + timezone.timedelta(seconds=IMMEDIATE_REVIEW_SECONDS):
        return "immediately"
    return "open"


def _default_review_matrix(assessment):
    show = bool(assessment.show_results_after)
    return {
        "thegrade": {"during": False, "immediately": show, "open": show, "closed": show},
        "correctness": {"during": False, "immediately": show, "open": show, "closed": show},
        "responses": {"during": False, "immediately": True, "open": True, "closed": True},
        "correct_answers": {
            "during": False, "immediately": False, "open": False,
            "closed": bool(assessment.show_correct_answers),
        },
        "feedback": {"during": False, "immediately": show, "open": show, "closed": show},
        "generalfeedback": {
            "during": False, "immediately": show, "open": show, "closed": show,
        },
        "overallfeedback": {
            "during": False, "immediately": show, "open": show, "closed": show,
        },
    }


def review_allowed(assessment, info_type, window):
    matrix = _default_review_matrix(assessment)
    raw = assessment.review_options or {}
    if info_type in raw:
        row = raw[info_type]
        if isinstance(row, bool):
            return row
        if isinstance(row, dict):
            return bool(row.get(window, False))
    return bool(matrix.get(info_type, {}).get(window, False))


def is_staff_user(user, assessment):
    """Staff roles or the offering instructor may grade and inspect attempts."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.role in ("instructor", "institution_admin", "platform_admin"):
        return True
    offering = assessment.course_offering
    return offering is not None and offering.instructor_id == user.id


_is_staff = is_staff_user


def review_payload(attempt, user, now=None):
    """Build the review view, filtered by the review option matrix."""
    now = now or timezone.now()
    assessment = attempt.assessment
    if not can_access_attempt(attempt, user):
        raise PermissionError("You do not have access to this attempt.")
    staff = is_staff_user(user, assessment)
    window = review_window(attempt, now=now)
    options = {
        info: (True if staff else review_allowed(assessment, info, window))
        for info in REVIEW_INFO_TYPES
    }
    from assessment.services.grading_modes import parallel_info, student_identity

    identity = student_identity(assessment, user, attempt)
    data = {
        "attempt": attempt.id,
        "status": attempt.status,
        "is_preview": attempt.is_preview,
        "window": window,
        "options": options,
        # P1 (E18): identity is masked for graders under blind/parallel
        # grading until grades are released (see grading_modes).
        "student": identity["student"],
        "student_name": identity["student_name"],
        "anonymous": identity["anonymous"],
        "anonymous_grading": assessment.anonymous_grading,
        "grades_released_at": assessment.grades_released_at,
    }
    if options["thegrade"]:
        data["grade"] = {
            "total_score": (
                str(attempt.total_score) if attempt.total_score is not None else None
            ),
            "percentage": (
                str(attempt.percentage) if attempt.percentage is not None else None
            ),
            "passed": attempt.passed,
            "passing_score_pct": str(assessment.passing_score_pct),
        }
    slots = list(
        attempt.attempt_slots.select_related(
            "question_attempt", "question_version__question",
        ).order_by("slot_number")
    )
    answers = {
        a.question_version_id: a
        for a in attempt.answers.all()
    }
    if options["correctness"] or options["responses"] or options["feedback"]:
        rows = []
        for slot in slots:
            qa = slot.question_attempt
            steps = list(qa.steps.order_by("sequence_number")) if qa else []
            latest = steps[-1] if steps else None
            answer_row = answers.get(slot.question_version_id)
            from assessment.services.question_engine import render_question

            row = {
                "slot_number": slot.slot_number,
                "page": slot.page,
                "question_version": slot.question_version_id,
                "attempt_answer": answer_row.id if answer_row else None,
                "max_mark": str(slot.max_mark),
                "score": (
                    str(answer_row.score)
                    if answer_row is not None and answer_row.score is not None
                    else None
                ),
                "question": render_question(
                    slot.question_version,
                    include_answers=bool(options["correct_answers"]),
                    seed=attempt_seed(attempt),
                    shuffle_options=bool(assessment.shuffle_options),
                ),
            }
            if staff and answer_row is not None:
                # P1 (E20): both marks / discrepancy / reconciliation
                # for the grading UI. Staff-only: a student reviewing
                # their own attempt gets the final grade, not the two
                # graders' individual marks.
                row["parallel"] = parallel_info(answer_row, user)
            if options["responses"]:
                row["answer_data"] = (
                    answer_row.answer_data if answer_row else (
                        latest.response.get("answer") if latest else None
                    )
                )
            if options["correctness"]:
                row["state"] = qa.current_state if qa else "todo"
                row["fraction"] = (
                    str(qa.final_fraction)
                    if qa and qa.final_fraction is not None else None
                )
                row["correct"] = bool(
                    qa and qa.final_fraction is not None
                    and qa.final_fraction >= Decimal("0.9999")
                )
            if options["feedback"]:
                row["feedback"] = (
                    latest.response.get("feedback", "") if latest else ""
                )
            rows.append(row)
        data["questions"] = rows
    if options["generalfeedback"]:
        data["general_feedback"] = [
            {
                "slot_number": slot.slot_number,
                "question_version": slot.question_version_id,
                "feedback": slot.question_version.general_feedback,
            }
            for slot in slots
        ]
    if options["correct_answers"]:
        correct_rows = []
        for slot in slots:
            version = slot.question_version
            key = ObjectiveAnswerKey.objects.filter(question_version=version).first()
            correct_rows.append({
                "slot_number": slot.slot_number,
                "question_version": version.id,
                "correct_answer": key.correct_answer if key else None,
                "answers": [
                    {
                        "answer": a.answer, "fraction": str(a.fraction),
                        "feedback": a.feedback,
                    }
                    for a in version.answers.all()
                ],
            })
        data["correct_answers"] = correct_rows
    if options["overallfeedback"]:
        data["overall_feedback"] = overall_feedback(attempt)
    return data


def overall_feedback(attempt):
    if attempt.percentage is None:
        return []
    pct = attempt.percentage
    bands = attempt.assessment.feedback_bands.all()
    return [
        {"min_grade_pct": str(b.min_grade_pct), "max_grade_pct": str(b.max_grade_pct),
         "feedback": b.feedback}
        for b in bands
        if b.min_grade_pct <= pct <= b.max_grade_pct
    ]


# ---------------------------------------------------------------------------
# Reports and grading method
# ---------------------------------------------------------------------------

def _final_percentage(attempts, method):
    if not attempts:
        return None
    values = [a.percentage for a in attempts if a.percentage is not None]
    if not values:
        return None
    if method == "last":
        ordered = sorted(
            [a for a in attempts if a.percentage is not None],
            key=lambda a: a.submitted_at or a.created_at,
        )
        return ordered[-1].percentage
    if method == "first":
        ordered = sorted(
            [a for a in attempts if a.percentage is not None],
            key=lambda a: a.submitted_at or a.created_at,
        )
        return ordered[0].percentage
    if method == "average":
        return (sum(values) / len(values)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP,
        )
    return max(values)


def reports(assessment, kind, viewer=None):
    from assessment.services.grading_modes import student_identity

    attempts = AssessmentAttempt.objects.filter(
        assessment=assessment, is_preview=False,
    ).exclude(status="in_progress").select_related("student")
    if kind == "attempts":
        rows = []
        for a in attempts.order_by("student_id", "attempt_number"):
            # P1 (E18): reports are a results API — anonymous grading
            # masks identity here too until grades are released.
            identity = student_identity(assessment, viewer, a)
            rows.append({
                "attempt": a.id, "student": identity["student"],
                "student_name": identity["student_name"],
                "anonymous": identity["anonymous"],
                "status": a.status, "attempt_number": a.attempt_number,
                "started_at": a.started_at, "submitted_at": a.submitted_at,
                "total_score": str(a.total_score) if a.total_score is not None else None,
                "percentage": str(a.percentage) if a.percentage is not None else None,
                "passed": a.passed,
            })
        return rows
    if kind == "grades":
        by_student = {}
        for a in attempts:
            by_student.setdefault(a.student_id, []).append(a)
        rows = []
        for student_id, items in by_student.items():
            selected = _final_percentage(items, assessment.grading_method)
            identity = student_identity(assessment, viewer, items[0])
            rows.append({
                "student": identity["student"],
                "student_name": identity["student_name"],
                "anonymous": identity["anonymous"],
                "attempts": len(items),
                "percentage": str(selected) if selected is not None else None,
                "passed": (
                    selected >= assessment.passing_score_pct
                    if selected is not None else None
                ),
                "grading_method": assessment.grading_method,
            })
        return rows
    if kind == "responses":
        rows = []
        slots = assessment.slots.all()
        for slot in slots:
            version_ids = [slot.question_version_id] if slot.question_version_id else []
            answers = AttemptAnswer.objects.filter(
                attempt__assessment=assessment, attempt__is_preview=False,
                question_version_id__in=version_ids,
            ) if version_ids else AttemptAnswer.objects.none()
            rows.append({
                "slot": slot.slot_number,
                "question_version": slot.question_version_id,
                "responses": answers.count(),
                "correct": answers.filter(is_correct=True).count(),
            })
        if not slots:
            # Legacy attempts without configured slots: group by snapshot paper.
            seen = {}
            for a in attempts:
                for ans in a.answers.select_related("question_version"):
                    row = seen.setdefault(ans.question_version_id, {
                        "slot": ans.question_order,
                        "question_version": ans.question_version_id,
                        "responses": 0, "correct": 0,
                    })
                    row["responses"] += 1
                    if ans.is_correct:
                        row["correct"] += 1
            rows = list(seen.values())
        return rows
    if kind == "statistics":
        graded = [a for a in attempts if a.percentage is not None]
        total = len(attempts)
        percentages = [float(a.percentage) for a in graded]
        passed = sum(1 for a in graded if a.passed)
        return {
            "attempts": total,
            "graded": len(graded),
            "average_percentage": round(sum(percentages) / len(percentages), 2) if percentages else None,
            "min_percentage": round(min(percentages), 2) if percentages else None,
            "max_percentage": round(max(percentages), 2) if percentages else None,
            "pass_rate": round(100 * passed / len(graded), 2) if graded else None,
        }
    raise ValueError(f"Unknown report kind: {kind}")
