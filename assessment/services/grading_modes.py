"""Anonymous (blind) and parallel (double) grading — P1, audit E18/E20.

``Assessment.anonymous_grading`` was stored and serialised but never
read: configuring blind or parallel grading changed nothing. This
module is the one place that reads it, so every grading/results
surface masks and reconciles identically.

Blind (``blind``) and parallel (``double``) both hide the student's
identity from graders: name, email and student id are replaced by a
stable anonymous label until grades are released
(``Assessment.grades_released_at``, set by the release-grades action).
After release, staff holding the release permission
(``gradebook.edit`` — instructors and institution admins, not pure
graders/TAs) see identities again. The student always sees their own
attempt unmasked; masking is about graders, not about hiding a
student's work from themselves.

Parallel (``double``) additionally assigns two *distinct* graders per
attempt (``ParallelGradingAssignment``) and reconciles their two marks
per answer:

* tolerance: the marks agree when they differ by at most
  ``PARALLEL_TOLERANCE_PCT`` percent **of the maximum mark** (10% —
  e.g. 2 marks on a 20-mark question). A percentage of max, not of the
  primary mark, so a primary mark of zero cannot make every secondary
  mark an infinite-percent discrepancy.
* within tolerance → final grade is the average of the two marks,
  applied to the answer (and the attempt totals) immediately.
* beyond tolerance → both markings are discrepancy-flagged and the
  pair sits in ``moderation_required`` with **no** final grade applied
  until a moderator (who must not be either grader) sets one through
  the moderation endpoint.

A grader never sees the other grader's mark before both marks exist
(independent marking), and the same person can never supply both
marks — enforced here, in model validation, and by a database
constraint on the assignment table.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

#: Parallel-grading tolerance, percent of the maximum mark.
PARALLEL_TOLERANCE_PCT = Decimal("10")

#: Roles that may be assigned as parallel graders.
GRADER_ROLES = (
    "instructor", "institution_admin", "platform_admin",
    "grader", "ta", "assistant", "examiner", "chief_flight_instructor",
)

CENT = Decimal("0.01")


# ---------------------------------------------------------------------------
# Identity masking (E18)
# ---------------------------------------------------------------------------

def has_release_permission(user, assessment=None) -> bool:
    """True when ``user`` may release/post grades (and, after release,
    see the identities anonymous grading was hiding)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "role", None) == "platform_admin" and getattr(
        user, "is_global_user", False
    ):
        return True
    from core_platform.rbac import Permission, has_course_permission, has_permission

    offering_id = getattr(assessment, "course_offering_id", None)
    if offering_id:
        return has_course_permission(
            user, Permission.GRADEBOOK_EDIT, offering_id)
    return has_permission(user, Permission.GRADEBOOK_EDIT)


def identity_masked(assessment, viewer, student_id=None) -> bool:
    """Whether ``viewer`` must not see this student's identity.

    Masked when anonymous grading is on (blind or double) and either
    grades have not been released yet, or the viewer lacks the release
    permission. Never masked for the student themselves.
    """
    if assessment is None or assessment.anonymous_grading == "none":
        return False
    if viewer is not None and student_id is not None \
            and getattr(viewer, "id", None) == student_id:
        return False
    if assessment.grades_released_at is None:
        return True
    return not has_release_permission(viewer, assessment)


def anon_label(attempt_id) -> str:
    """Stable anonymous label for an attempt. Derived from the attempt
    id (which graders already need in order to grade), never from the
    student, so it cannot be reversed into an identity."""
    return f"Anonymous #{attempt_id}"


def student_identity(assessment, viewer, attempt) -> dict:
    """The identity triple every grading/results payload should use."""
    if identity_masked(assessment, viewer, attempt.student_id):
        return {
            "student": None,
            "student_name": anon_label(attempt.id),
            "anonymous": True,
        }
    student = attempt.student
    return {
        "student": attempt.student_id,
        "student_name": (
            student.get_full_name() or student.email if student else None
        ),
        "anonymous": False,
    }


# ---------------------------------------------------------------------------
# Parallel grader assignment (E20)
# ---------------------------------------------------------------------------

def assign_parallel_graders(assessment, primary, secondary, *,
                            assigned_by=None, attempt=None):
    """Assign the two distinct graders for one attempt, or for every
    submitted attempt of the assessment when ``attempt`` is None.

    Re-assigning replaces the previous pair for those attempts (the
    distinctness rule is re-validated on every call). Returns the list
    of assignment rows created. Raises ``ValueError`` with a
    client-readable message on any rule violation.
    """
    from assessment.models import AssessmentAttempt, ParallelGradingAssignment

    if assessment.anonymous_grading != "double":
        raise ValueError(
            "Parallel grader assignment only applies when anonymous "
            "grading is set to parallel (double).")
    if primary is None or secondary is None:
        raise ValueError("Both a primary and a secondary grader are required.")
    if primary.id == secondary.id:
        raise ValueError(
            "The primary and secondary graders must be two distinct "
            "people; the same grader cannot mark an attempt twice.")
    for grader in (primary, secondary):
        if grader.role not in GRADER_ROLES:
            raise ValueError(
                f"{grader.get_full_name() or grader.email} cannot be "
                "assigned as a grader (role "
                f"'{grader.role}' does not grade).")

    if attempt is not None:
        if attempt.assessment_id != assessment.id:
            raise ValueError("That attempt belongs to a different assessment.")
        attempts = [attempt]
    else:
        attempts = list(
            AssessmentAttempt.objects.filter(
                assessment=assessment, is_preview=False,
            ).exclude(status="in_progress").order_by("id"))
        if not attempts:
            raise ValueError(
                "No submitted attempts to assign graders to yet.")

    created = []
    with transaction.atomic():
        for target in attempts:
            ParallelGradingAssignment.objects.filter(attempt=target).delete()
            for grader, role in ((primary, "primary"), (secondary, "secondary")):
                row = ParallelGradingAssignment(
                    attempt=target, grader=grader, role=role,
                    assigned_by=assigned_by)
                row.full_clean(exclude=["assigned_by"])
                row.save()
                created.append(row)
    return created


def assignments_for_attempt(attempt):
    from assessment.models import ParallelGradingAssignment

    return list(
        ParallelGradingAssignment.objects.filter(attempt=attempt)
        .select_related("grader").order_by("role"))


# ---------------------------------------------------------------------------
# Recording and reconciling marks (E20)
# ---------------------------------------------------------------------------

def _pair(answer):
    """(primary, secondary) markings for an answer, latest per slot."""
    from assessment.models import ManualMarking

    primary = secondary = None
    for marking in ManualMarking.objects.filter(
        attempt_answer=answer,
    ).select_related("marker").order_by("created_at", "id"):
        if marking.is_secondary:
            secondary = marking
        else:
            primary = marking
    return primary, secondary


def _apply_final(answer, final_score, max_score):
    """Write the reconciled/moderated final grade onto the answer and,
    for engine-backed attempts, the question slot fraction + totals."""
    answer.score = final_score
    answer.is_correct = (
        final_score >= max_score if max_score else None)
    answer.save(update_fields=["score", "is_correct"])

    attempt = answer.attempt
    slot = attempt.attempt_slots.filter(
        question_version_id=answer.question_version_id,
    ).select_related("question_attempt").first()
    if slot is not None and slot.question_attempt is not None:
        fraction = (
            (final_score / max_score).quantize(Decimal("0.0001"))
            if max_score else Decimal("0")
        )
        qa = slot.question_attempt
        qa.final_fraction = fraction
        qa.current_state = (
            "gradedright" if fraction >= Decimal("0.9999")
            else "gradedpartial" if fraction > 0 else "gradedwrong")
        qa.save(update_fields=["final_fraction", "current_state", "updated_at"])
        from assessment.services.quiz_delivery_service import grade_attempt_engine

        return grade_attempt_engine(attempt)
    return None


def _clear_final(answer):
    """Withdraw a previously applied final grade (the pair no longer
    reconciles — e.g. a grader revised their mark into discrepancy)."""
    if answer.score is not None:
        answer.score = None
        answer.is_correct = None
        answer.save(update_fields=["score", "is_correct"])
    attempt = answer.attempt
    slot = attempt.attempt_slots.filter(
        question_version_id=answer.question_version_id,
    ).select_related("question_attempt").first()
    if slot is not None and slot.question_attempt is not None:
        qa = slot.question_attempt
        if qa.final_fraction is not None:
            qa.final_fraction = None
            qa.current_state = "needsgrading"
            qa.save(update_fields=[
                "final_fraction", "current_state", "updated_at"])
        # Totals must not keep counting a withdrawn final grade.
        if attempt.total_score is not None:
            attempt.total_score = None
            attempt.percentage = None
            attempt.passed = None
            attempt.save(update_fields=["total_score", "percentage", "passed"])


def reconcile_pair(answer) -> dict:
    """Reconcile the primary/secondary pair for one answer.

    Returns the reconciliation state; applies (or withdraws) the final
    grade as a side effect. A moderated pair is left alone — only a
    new moderation decision moves it.
    """
    primary, secondary = _pair(answer)
    markings = [m for m in (primary, secondary) if m is not None]
    if not markings:
        return {"reconciliation_status": "awaiting_second",
                "final_score": None, "discrepancy_flagged": False}
    if any(m.reconciliation_status == "moderated" for m in markings):
        final = next(
            (m.final_score for m in markings if m.final_score is not None),
            None)
        return {"reconciliation_status": "moderated",
                "final_score": final, "discrepancy_flagged": True}

    max_score = max(m.max_score for m in markings)
    if primary is None or secondary is None \
            or primary.score is None or secondary.score is None:
        status, final, flagged = "awaiting_second", None, False
    else:
        tolerance = (max_score * PARALLEL_TOLERANCE_PCT / Decimal("100"))
        spread = abs(primary.score - secondary.score)
        if spread <= tolerance:
            status = "reconciled_average"
            final = ((primary.score + secondary.score) / 2).quantize(
                CENT, rounding=ROUND_HALF_UP)
            flagged = False
        else:
            status, final, flagged = "moderation_required", None, True

    for marking in markings:
        marking.reconciliation_status = status
        marking.final_score = final
        marking.discrepancy_flagged = flagged
        marking.discrepancy_threshold_pct = PARALLEL_TOLERANCE_PCT
        marking.save(update_fields=[
            "reconciliation_status", "final_score", "discrepancy_flagged",
            "discrepancy_threshold_pct"])

    if final is not None:
        _apply_final(answer, final, max_score)
    elif status in ("awaiting_second", "moderation_required"):
        _clear_final(answer)
    return {"reconciliation_status": status, "final_score": final,
            "discrepancy_flagged": flagged}


@transaction.atomic
def record_manual_mark(answer, marker, score, max_score, *,
                       comment="", requested_secondary=None,
                       rubric_scores=None, inline_comments=None):
    """Record (or revise) ``marker``'s mark for one answer.

    In double mode the marker's slot comes from their assignment when
    one exists; the same person can never hold both slots, and a third
    marker cannot join a completed pair. Returns
    ``(marking, reconciliation)`` where reconciliation is None outside
    double mode. Raises ``ValueError`` on rule violations.
    """
    from assessment.models import ManualMarking

    assessment = answer.attempt.assessment
    mode = assessment.anonymous_grading
    if score is None:
        raise ValueError("A score is required to record a mark.")
    score = Decimal(str(score)).quantize(CENT, rounding=ROUND_HALF_UP)
    max_score = Decimal(str(max_score))
    if score < 0 or (max_score and score > max_score):
        raise ValueError(
            f"Score must be between 0 and {max_score}.")

    existing = list(
        ManualMarking.objects.filter(attempt_answer=answer)
        .select_related("marker").order_by("created_at", "id"))
    own = next((m for m in existing if m.marker_id == marker.id), None)

    if mode == "double":
        assignments = assignments_for_attempt(answer.attempt)
        if assignments:
            mine = next(
                (a for a in assignments if a.grader_id == marker.id), None)
            if mine is None:
                raise ValueError(
                    "You are not an assigned grader for this attempt; "
                    "parallel grading only accepts marks from the two "
                    "assigned graders.")
            is_secondary = mine.role == "secondary"
        elif own is not None:
            is_secondary = own.is_secondary
        elif requested_secondary is not None:
            is_secondary = bool(requested_secondary)
        else:
            is_secondary = any(not m.is_secondary for m in existing)
        if own is None:
            slot_taken = next(
                (m for m in existing if m.is_secondary == is_secondary), None)
            if slot_taken is not None:
                raise ValueError(
                    "This answer already has a "
                    f"{'secondary' if is_secondary else 'primary'} mark "
                    "from another grader; parallel grading takes exactly "
                    "two marks, from two distinct graders.")
            if len({m.marker_id for m in existing}) >= 2:
                raise ValueError(
                    "This answer already has two marks from two distinct "
                    "graders.")
    else:
        is_secondary = own.is_secondary if own is not None else bool(
            requested_secondary)

    if own is not None:
        marking = own
        marking.score = score
        marking.max_score = max_score
        marking.is_secondary = is_secondary
        if comment:
            marking.general_comment = comment
        if rubric_scores is not None:
            marking.rubric_scores = rubric_scores
        if inline_comments is not None:
            marking.inline_comments = inline_comments
        marking.is_blind = mode in ("blind", "double")
        marking.marked_at = timezone.now()
        # A revised mark reopens reconciliation, including a moderated
        # pair: the moderator decided between the old two marks, not
        # these. The ModerationAction history still records the call.
        if mode == "double" and marking.reconciliation_status == "moderated":
            for other in existing:
                if other.id != marking.id:
                    other.reconciliation_status = "awaiting_second"
                    other.final_score = None
                    other.save(update_fields=[
                        "reconciliation_status", "final_score"])
            marking.reconciliation_status = "awaiting_second"
            marking.final_score = None
        marking.save()
    else:
        marking = ManualMarking.objects.create(
            attempt_answer=answer, marker=marker, score=score,
            max_score=max_score, general_comment=comment or "",
            rubric_scores=rubric_scores or {},
            inline_comments=inline_comments or {},
            is_blind=mode in ("blind", "double"),
            is_secondary=is_secondary,
            discrepancy_threshold_pct=PARALLEL_TOLERANCE_PCT,
            reconciliation_status=(
                "awaiting_second" if mode == "double"
                else "not_applicable"),
        )

    reconciliation = reconcile_pair(answer) if mode == "double" else None
    marking.refresh_from_db()
    return marking, reconciliation


@transaction.atomic
def moderate_answer(answer, moderator, final_score, *, reason=""):
    """Moderator's decision on a discrepant pair: set the final grade.

    The moderator must not be either grader — moderation by one of the
    two markers would just be a third vote for their own mark.
    """
    from assessment.models import ModerationAction

    assessment = answer.attempt.assessment
    if assessment.anonymous_grading != "double":
        raise ValueError(
            "Moderation decisions apply to parallel (double) grading.")
    primary, secondary = _pair(answer)
    markings = [m for m in (primary, secondary) if m is not None]
    if primary is None or secondary is None:
        raise ValueError(
            "Both graders must mark before a moderator can decide.")
    if moderator.id in {m.marker_id for m in markings}:
        raise ValueError(
            "The moderator must not be one of the two graders.")
    max_score = max(m.max_score for m in markings)
    final = Decimal(str(final_score)).quantize(CENT, rounding=ROUND_HALF_UP)
    if final < 0 or (max_score and final > max_score):
        raise ValueError(f"Final score must be between 0 and {max_score}.")

    score_before = primary.final_score
    for marking in markings:
        marking.reconciliation_status = "moderated"
        marking.final_score = final
        marking.discrepancy_flagged = True
        marking.save(update_fields=[
            "reconciliation_status", "final_score", "discrepancy_flagged"])
    action = ModerationAction.objects.create(
        manual_marking=primary, moderator=moderator, action="override",
        reason=reason or "", score_before=score_before, score_after=final)
    grading = _apply_final(answer, final, max_score)
    return {
        "reconciliation_status": "moderated",
        "final_score": final,
        "discrepancy_flagged": True,
        "moderation_action": action.id,
        "grading": grading,
    }


# ---------------------------------------------------------------------------
# Payloads for review / queue surfaces
# ---------------------------------------------------------------------------

def parallel_info(answer, viewer) -> dict | None:
    """Both-marks view for one answer, honouring grader independence:
    until both marks exist, an assigned grader sees only their own."""
    assessment = answer.attempt.assessment
    if assessment.anonymous_grading != "double":
        return None
    primary, secondary = _pair(answer)
    markings = [m for m in (primary, secondary) if m is not None]
    pair_complete = (
        primary is not None and secondary is not None
        and primary.score is not None and secondary.score is not None)
    viewer_id = getattr(viewer, "id", None)
    assigned_ids = {
        a.grader_id for a in assignments_for_attempt(answer.attempt)}
    # Independent marking: a participant (assigned grader or existing
    # marker) must not see the other mark until both exist. Staff who
    # are not grading this attempt (e.g. the moderator) may see it.
    participant_ids = assigned_ids | {m.marker_id for m in markings}
    hide_others = not pair_complete and viewer_id in participant_ids
    rows = []
    for marking in markings:
        hidden = hide_others and marking.marker_id != viewer_id
        rows.append({
            "id": marking.id,
            "marker": None if hidden else marking.marker_id,
            "marker_name": (
                "Other grader" if hidden else (
                    marking.marker.get_full_name()
                    if marking.marker else None)),
            "score": (
                None if hidden or marking.score is None
                else str(marking.score)),
            "max_score": str(marking.max_score),
            "is_secondary": marking.is_secondary,
            "discrepancy_flagged": marking.discrepancy_flagged,
        })
    status = (
        markings[0].reconciliation_status if markings else "awaiting_second")
    final = next(
        (m.final_score for m in markings if m.final_score is not None), None)
    return {
        "markings": rows,
        "reconciliation_status": status,
        "final_score": str(final) if final is not None else None,
        "discrepancy_flagged": any(
            m.discrepancy_flagged for m in markings),
        "tolerance_pct": str(PARALLEL_TOLERANCE_PCT),
        "assigned_graders": [
            {
                "grader": a.grader_id,
                "grader_name": a.grader.get_full_name() or a.grader.email,
                "role": a.role,
            }
            for a in assignments_for_attempt(answer.attempt)
        ],
    }


def manual_grading_queue(assessment, viewer) -> list[dict]:
    """Submitted attempts awaiting / undergoing manual grading, with
    identity masked per the anonymous-grading rules."""
    from assessment.models import AssessmentAttempt, ManualMarking
    from assessment.services.question_engine import MANUAL_TYPES

    attempts = (
        AssessmentAttempt.objects.filter(
            assessment=assessment, is_preview=False)
        .exclude(status="in_progress")
        .select_related("student").order_by("submitted_at", "id"))
    rows = []
    for attempt in attempts:
        answers = list(attempt.answers.select_related(
            "question_version__question"))
        manual_answers = [
            a for a in answers
            if a.question_version_id
            and a.question_version.question.question_type in MANUAL_TYPES
        ]
        markings = ManualMarking.objects.filter(
            attempt_answer__attempt=attempt)
        identity = student_identity(assessment, viewer, attempt)
        rows.append({
            "attempt": attempt.id,
            "student": identity["student"],
            "student_name": identity["student_name"],
            "anonymous": identity["anonymous"],
            "attempt_number": attempt.attempt_number,
            "status": attempt.status,
            "submitted_at": attempt.submitted_at,
            "manual_questions": len(manual_answers),
            "marks_recorded": markings.exclude(score__isnull=True).count(),
            "awaiting_second": markings.filter(
                reconciliation_status="awaiting_second").count(),
            "moderation_required": markings.filter(
                reconciliation_status="moderation_required").count(),
            "assigned_graders": [
                {
                    "grader": a.grader_id,
                    "grader_name": (
                        a.grader.get_full_name() or a.grader.email),
                    "role": a.role,
                }
                for a in assignments_for_attempt(attempt)
            ] if assessment.anonymous_grading == "double" else [],
        })
    return rows
