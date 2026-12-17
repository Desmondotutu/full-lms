"""
Progression enforcement (Sprint 7, TG-7.1 tasks 2–3).

The blueprint's rule is absolute: *the system blocks advancement when
prerequisites are unmet — no manual override without an audited waiver.*
This module is where that rule lives, so every caller (DRF views, admin
actions, the Sprint 10 scheduler) gets the same answer from one place.

``enter_stage`` either returns a ProgressionRecord or raises
``PrerequisiteError`` — the caller turns that into a 400/409 with the
missing-prerequisite detail. The waiver path is not a bypass inside the
same function: it validates the waiver row exists, is for this student and
stage, and has not expired, then records the entry as ``entered_via='waived'``
so the record itself carries the evidence.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.utils import timezone

from aviation.models import (
    ProgressionRecord,
    StageWaiver,
    TrainingStage,
)

logger = logging.getLogger(__name__)

#: System roles that may approve a prerequisite waiver. Mirrored by the
#: waiver serializer's validate() — one definition, imported there.
APPROVER_ROLES = (
    "institution_admin",
    "course_admin",
    "training_coordinator",
    "chief_flight_instructor",
    "instructor",
)


class PrerequisiteError(Exception):
    """Raised when stage entry is refused. ``missing`` names the blockers."""

    def __init__(self, stage: TrainingStage, missing: list[str], waiver_required: bool = False):
        self.stage = stage
        self.missing = missing
        self.waiver_required = waiver_required
        detail = "; ".join(missing) if missing else "unknown"
        super().__init__(
            f"Cannot enter stage '{stage}': unmet prerequisites — {detail}. "
            + ("A training-staff waiver is required to override this." if waiver_required else "")
        )


@dataclass
class EntryCheck:
    """The prerequisite audit for one (student, stage) pair."""

    stage: TrainingStage
    met: list[str] = field(default_factory=list)
    unmet: list[str] = field(default_factory=list)

    @property
    def satisfied(self) -> bool:
        return not self.unmet


def check_prerequisites(
    student: Any, stage: TrainingStage, *, at: date | None = None
) -> EntryCheck:
    """Which of ``stage``'s prerequisites has this student completed?

    A prerequisite stage is *complete* when the student has a
    ProgressionRecord for it with ``completed_at`` set — entry alone is not
    enough, or a student could walk through a chain by entering every stage
    simultaneously.
    """
    check = EntryCheck(stage=stage)
    completed_stage_ids = set(
        ProgressionRecord.objects.filter(
            student=student,
            completed_at__isnull=False,
        ).values_list("stage_id", flat=True)
    )
    for prereq in stage.prerequisites.all().order_by("order"):
        title = f"{prereq.syllabus.code} · {prereq.title}"
        if prereq.id in completed_stage_ids:
            check.met.append(title)
        else:
            check.unmet.append(title)
    return check


def _valid_waiver(student, stage: TrainingStage, waiver: StageWaiver | None) -> StageWaiver:
    """Return the waiver authorizing this entry, or raise PrerequisiteError.

    The override must be a *recorded* waiver: matching student and stage,
    not expired. Anything else is treated as no waiver — failing closed,
    because a waiver that cannot be shown to an auditor is not a waiver.
    """
    if waiver is None:
        raise PrerequisiteError(
            stage, ["a waiver is required to override prerequisites"], waiver_required=True
        )
    if waiver.student_id != getattr(student, "id", None):
        raise PrerequisiteError(
            stage,
            ["the supplied waiver belongs to a different student"],
            waiver_required=True,
        )
    if waiver.stage_id != stage.id:
        raise PrerequisiteError(
            stage,
            ["the supplied waiver is for a different stage"],
            waiver_required=True,
        )
    if waiver.expires_at is not None and waiver.expires_at < timezone.localdate():
        raise PrerequisiteError(
            stage,
            [f"waiver expired {waiver.expires_at}"],
            waiver_required=True,
        )
    return waiver


def enter_stage(
    *,
    student,
    stage: TrainingStage,
    actor=None,
    waiver: StageWaiver | None = None,
) -> ProgressionRecord:
    """Move a student into a training stage, enforcing prerequisites.

    Raises:
        PrerequisiteError: prerequisites unmet (``waiver_required`` tells the
            caller the block is overridable by an approved waiver) or the
            supplied waiver is invalid. ``missing`` names the unmet stages —
            the 409 body a dispatcher or admin UI renders.
    """
    existing = ProgressionRecord.objects.filter(
        student=student,
        stage=stage,
    ).first()
    if existing is not None:
        # Idempotent by design: re-entering a stage you are already in is a
        # no-op rather than a duplicate row — the unique constraint agrees.
        return existing

    check = check_prerequisites(student, stage)
    if not check.satisfied:
        if waiver is not None:
            # Waiver path: validate the override, then record the entry with
            # the waiver attached so the evidence lives on the row.
            _valid_waiver(student, stage, waiver)
            record = ProgressionRecord(
                student=student,
                stage=stage,
                entered_via="waived",
                waiver=waiver,
                entered_by=actor,
            )
            record.full_clean(exclude=["waiver"])
            record.save()
            logger.info(
                "training.stage_entered_waived student=%s stage=%s waiver=%s",
                getattr(student, "id", None),
                stage.id,
                waiver.id,
            )
            return record
        # No waiver: refuse with the *actual* unmet prerequisites. The
        # waiver_required flag tells the caller the block is overridable —
        # the UI renders the blockers, then offers the waiver route.
        raise PrerequisiteError(stage, check.unmet, waiver_required=True)

    record = ProgressionRecord(
        student=student,
        stage=stage,
        entered_via="enforced",
        entered_by=actor,
    )
    record.full_clean()
    record.save()
    logger.info(
        "training.stage_entered student=%s stage=%s",
        getattr(student, "id", None),
        stage.id,
    )
    return record


def complete_stage(*, student, stage: TrainingStage, actor=None) -> ProgressionRecord:
    """Mark a stage completed (the prerequisite other stages wait on)."""
    record = ProgressionRecord.objects.filter(
        student=student,
        stage=stage,
    ).first()
    if record is None:
        record = enter_stage(student=student, stage=stage, actor=actor)
    if record.completed_at is None:
        record.completed_at = timezone.now()
        record.save(update_fields=["completed_at"])
    return record
