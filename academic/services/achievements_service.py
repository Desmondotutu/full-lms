"""
Achievements — evaluating the criteria and awarding them.

Every criterion in :class:`academic.models.Achievement.Criterion` is computed
from data the platform already holds, through the service that owns that data,
so an award can always be recomputed and never becomes a claim nothing can
check:

* attendance — ``attendance_service.attendance_summary`` (the same figure the
  attendance grid prints, read against the offering's policy, so an excused
  session the panel excludes is excluded here too).
* content — ``ContentProgress`` rows against the course's content items.
* grade — the learner's latest ``GradeRecord`` version.

Three rules that are decisions rather than mechanics:

**A recomputation keeps automatic awards current and never touches a manual
one.** See the model docstring: a badge the platform granted is a statement
about the present, a badge a person granted is a statement they made.

**Revoking is soft** (``revoked_at``), and re-earning clears it, so the row is
a record rather than something that vanished.

**A learner with no record is not a learner who failed.** Every criterion
reports ``value=None`` when there is nothing to measure (no meetings held, no
content items, no published grade) and awards nothing — otherwise a course's
first morning would hand out "0 % attendance" failures, and an empty course
would award nothing at all rather than everything.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from django.db import transaction
from django.utils import timezone

from academic.models import (
    Achievement,
    AchievementAward,
    ContentItem,
    ContentProgress,
    Enrollment,
    GradeRecord,
)

logger = logging.getLogger(__name__)


# ── Measuring one criterion for one learner ─────────────────────────────────


def _attendance_ratio(enrollment):
    from academic.services.attendance_service import attendance_summary

    summary = attendance_summary(enrollment)
    if not summary.get("total_meetings"):
        # No session has been held, so there is nothing to be perfect at.
        return None
    return summary["attendance_ratio"]


def _content_ratio(enrollment, total_items: int):
    if not total_items:
        return None
    completed = ContentProgress.objects.filter(
        enrollment=enrollment,
        completed_at__isnull=False,
    ).count()
    return round(completed / total_items, 4)


def _latest_grade(enrollment):
    return (
        GradeRecord.objects.filter(
            student_id=enrollment.student_id,
            course_offering_id=enrollment.course_offering_id,
        )
        .order_by("-version")
        .first()
    )


def measure(enrollment, achievement, *, total_items: int | None = None) -> dict:
    """
    The figure a criterion reads, plus whether it is met.

    ``value`` is a ratio (0…1) for rate criteria, ``True``/``False`` for state
    criteria and ``None`` when the course holds nothing to measure. ``target``
    is the same scale read from the achievement, so the UI can draw
    "0.72 of 0.90" without knowing which criterion it is looking at.
    """
    criterion = achievement.criterion
    threshold = float(achievement.threshold) / 100 if achievement.threshold is not None else None

    if criterion == Achievement.Criterion.ATTENDANCE_RATE:
        value = _attendance_ratio(enrollment)
        return {
            "value": value,
            "target": threshold,
            "met": value is not None and value >= threshold,
            "figure": "attendance_ratio",
        }

    if criterion == Achievement.Criterion.PERFECT_ATTENDANCE:
        value = _attendance_ratio(enrollment)
        return {
            "value": value,
            "target": 1.0,
            "met": value is not None and value >= 1.0,
            "figure": "attendance_ratio",
        }

    if criterion in (
        Achievement.Criterion.CONTENT_COMPLETION,
        Achievement.Criterion.COURSE_COMPLETED,
    ):
        items = total_items if total_items is not None else _items_for(enrollment)
        value = _content_ratio(enrollment, items)
        target = threshold if criterion == Achievement.Criterion.CONTENT_COMPLETION else 1.0
        return {
            "value": value,
            "target": target,
            "met": value is not None and value >= target,
            "figure": "content_completion_ratio",
        }

    if criterion == Achievement.Criterion.GRADE_AVERAGE:
        record = _latest_grade(enrollment)
        value = round(float(record.total_score) / 100, 4) if record else None
        return {
            "value": value,
            "target": threshold,
            "met": value is not None and value >= threshold,
            "figure": "grade_ratio",
        }

    if criterion == Achievement.Criterion.GRADE_PUBLISHED:
        record = _latest_grade(enrollment)
        met = bool(record and record.state == "published")
        return {
            "value": met,
            "target": True,
            "met": met,
            "figure": "grade_published",
        }

    # An unknown criterion is never met: silently granting it would be worse
    # than showing nothing, because the badge would be meaningless.
    logger.warning("Unknown achievement criterion %r on %s", criterion, achievement.pk)
    return {"value": None, "target": None, "met": False, "figure": "unknown"}


def _items_for(enrollment) -> int:
    return ContentItem.objects.filter(
        module__course_id=enrollment.course_offering.course_id,
    ).count()


# ── Evaluating a whole offering ─────────────────────────────────────────────


@transaction.atomic
def evaluate_offering(offering, *, student_ids=None) -> dict:
    """
    Recompute every active achievement for the offering's active learners.

    Returns a summary — ``granted``, ``revoked``, ``restored``, ``checked`` —
    rather than the award rows, because the caller (an instructor pressing
    "Recompute", or :func:`after_learning_event` reacting to a published
    grade) cares whether the pass changed anything, and the screen re-reads
    its own list afterwards. An award that is granted, revoked or restored is
    appended to ``changes`` so the caller can log it.
    """
    achievements = list(Achievement.objects.filter(offering=offering, is_active=True))
    if not achievements:
        return {
            "checked": 0,
            "achievements": 0,
            "granted": 0,
            "revoked": 0,
            "restored": 0,
            "changes": [],
        }

    enrollments = Enrollment.objects.filter(
        course_offering=offering,
        status="active",
    ).select_related("student", "course_offering")
    if student_ids is not None:
        enrollments = enrollments.filter(student_id__in=list(student_ids))

    total_items = _items_for(enrollments[0]) if enrollments else 0

    granted, revoked, restored = 0, 0, 0
    changes: list[dict] = []
    checked = 0

    for enrollment in enrollments:
        for achievement in achievements:
            checked += 1
            result = measure(enrollment, achievement, total_items=total_items)
            award = AchievementAward.objects.filter(
                achievement=achievement,
                student_id=enrollment.student_id,
            ).first()

            if result["met"]:
                evidence = {
                    "figure": result["figure"],
                    "value": result["value"],
                    "target": result["target"],
                }
                if award is None:
                    AchievementAward.objects.create(
                        achievement=achievement,
                        student_id=enrollment.student_id,
                        evidence=evidence,
                    )
                    granted += 1
                    changes.append(
                        {
                            "student_id": enrollment.student_id,
                            "achievement": achievement.code,
                            "change": "granted",
                        }
                    )
                elif award.revoked_at is not None and award.is_automatic:
                    # Re-earned: clear the revocation instead of writing a
                    # second row (the unique constraint is the same pair).
                    award.revoked_at = None
                    award.revoked_reason = ""
                    award.evidence = evidence
                    award.save(update_fields=["revoked_at", "revoked_reason", "evidence"])
                    restored += 1
                    changes.append(
                        {
                            "student_id": enrollment.student_id,
                            "achievement": achievement.code,
                            "change": "restored",
                        }
                    )
            else:
                # Only an automatic award can be taken back, and only when the
                # criterion is measurable at all — an unmeasured criterion
                # leaves the award as it stands.
                if (
                    award is not None
                    and award.revoked_at is None
                    and award.is_automatic
                    and result["value"] is not None
                ):
                    award.revoked_at = timezone.now()
                    award.revoked_reason = (
                        f"{result['figure']} fell to {result['value']} "
                        f"from the required {result['target']}"
                    )
                    award.save(update_fields=["revoked_at", "revoked_reason"])
                    revoked += 1
                    changes.append(
                        {
                            "student_id": enrollment.student_id,
                            "achievement": achievement.code,
                            "change": "revoked",
                        }
                    )

    return {
        "checked": checked,
        "achievements": len(achievements),
        "learners": enrollments.count(),
        "granted": granted,
        "revoked": revoked,
        "restored": restored,
        "changes": changes,
    }


# ── Reacting to the events that earn one ──────────────────────────────────


def after_learning_event(
    *, offering_id: int | None, student_ids: Iterable[int], reason: str
) -> None:
    """Recompute achievements for the learners an event just touched.

    Called from the three places a criterion's evidence is written — grade
    publication, content completion, attendance marking — so a learner sees a
    badge when they earn it instead of when someone remembers to press
    "Recompute". Four decisions, because this runs on a hot path:

    * **After commit.** On ``transaction.on_commit``, so an award is never
      granted from a row the surrounding transaction then rolls back.
    * **Scoped to the learners named.** Marking a register writes one row per
      learner; recomputing the whole roster per row would multiply the work by
      the class size. ``mark_attendance`` passes every learner it touched in
      one call, so a register is one pass, not thirty.
    * **Free for a course with no achievements.** One ``EXISTS`` query, then
      nothing — most courses have no achievements and must not pay for the
      feature.
    * **Never raises.** A badge is not worth failing the grade publication
      that earned it, so a fault is logged and swallowed.
    """
    ids = {int(student_id) for student_id in student_ids if student_id}
    if not offering_id or not ids:
        return

    if not Achievement.objects.filter(offering_id=offering_id, is_active=True).exists():
        return

    def _run() -> None:
        from academic.models.course import CourseOffering

        offering = CourseOffering.objects.filter(pk=offering_id).first()
        if offering is None:
            return
        try:
            summary = evaluate_offering(offering, student_ids=ids)
        except Exception:  # noqa: BLE001 — an award must never break the write
            logger.exception(
                "Achievement evaluation failed after %s (offering %s, learners %s)",
                reason,
                offering_id,
                sorted(ids),
            )
            return
        if summary["granted"] or summary["restored"] or summary["revoked"]:
            logger.info(
                "Achievements after %s (offering %s): granted=%s restored=%s revoked=%s",
                reason,
                offering_id,
                summary["granted"],
                summary["restored"],
                summary["revoked"],
            )

    transaction.on_commit(_run)


# ── Reading ────────────────────────────────────────────────────────────────


def catalogue(offering, *, include_inactive: bool = False) -> list[dict]:
    """
    The offering's achievements with their live award counts.

    One query for the catalogue and one for the counts, rather than a count per
    achievement — the tab renders a table.
    """
    rows = Achievement.objects.filter(offering=offering)
    if not include_inactive:
        rows = rows.filter(is_active=True)
    rows = list(rows)

    counts: dict[int, int] = {}
    for award in AchievementAward.objects.filter(
        achievement__in=rows,
        revoked_at__isnull=True,
    ).values("achievement_id"):
        counts[award["achievement_id"]] = counts.get(award["achievement_id"], 0) + 1

    return [{**serialize_achievement(row), "award_count": counts.get(row.id, 0)} for row in rows]


def serialize_achievement(achievement) -> dict:
    threshold = float(achievement.threshold) if achievement.threshold is not None else None
    return {
        "id": achievement.id,
        "offering": achievement.offering_id,
        "code": achievement.code,
        "name": achievement.name,
        "description": achievement.description,
        "criterion": achievement.criterion,
        "criterion_label": achievement.get_criterion_display(),
        "threshold": threshold,
        "points": achievement.points,
        "icon": achievement.icon,
        "is_active": achievement.is_active,
        "created_at": achievement.created_at,
        "updated_at": achievement.updated_at,
    }


def awards_for(offering, *, student=None, include_revoked: bool = False) -> list[dict]:
    """Award rows for an offering, optionally for one learner."""
    rows = AchievementAward.objects.filter(
        achievement__offering=offering,
    ).select_related("achievement", "student", "awarded_by")
    if student is not None:
        rows = rows.filter(student_id=getattr(student, "id", student))
    if not include_revoked:
        rows = rows.filter(revoked_at__isnull=True)

    out = []
    for award in rows:
        student_obj = award.student
        out.append(
            {
                "id": award.id,
                "achievement": award.achievement_id,
                "achievement_code": award.achievement.code,
                "achievement_name": award.achievement.name,
                "icon": award.achievement.icon,
                "points": award.achievement.points,
                "student_id": award.student_id,
                "student_name": student_obj.get_full_name() or student_obj.email,
                "awarded_at": award.awarded_at,
                "awarded_by": award.awarded_by_id,
                "awarded_by_name": (
                    (award.awarded_by.get_full_name() or award.awarded_by.email)
                    if award.awarded_by_id
                    else None
                ),
                "is_automatic": award.is_automatic,
                "evidence": award.evidence,
                "revoked_at": award.revoked_at,
                "revoked_reason": award.revoked_reason,
            }
        )
    return out


def progress_for(enrollment) -> list[dict]:
    """
    Every active achievement, with this learner's distance from it.

    What the learner's own Achievements tab draws: held badges first, then the
    ones still to earn with their figure. ``measure`` is the same function the
    award pass uses, so the progress bar and the award cannot disagree.
    """
    achievements = list(
        Achievement.objects.filter(offering_id=enrollment.course_offering_id, is_active=True)
    )
    total_items = _items_for(enrollment)
    held = {
        award.achievement_id: award
        for award in AchievementAward.objects.filter(
            student_id=enrollment.student_id,
            achievement__in=achievements,
            revoked_at__isnull=True,
        )
    }
    out = []
    for achievement in achievements:
        result = measure(enrollment, achievement, total_items=total_items)
        out.append(
            {
                **serialize_achievement(achievement),
                "held": achievement.id in held,
                "awarded_at": held[achievement.id].awarded_at if achievement.id in held else None,
                "progress": {
                    "value": result["value"],
                    "target": result["target"],
                    "met": result["met"],
                    "figure": result["figure"],
                },
            }
        )
    return out
