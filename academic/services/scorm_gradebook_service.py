"""
SCORM -> gradebook sync (P2 item 7, audit C6).

Blackboard shows a SCORM score as a gradebook column (85/100). Here a
package is attached to a *Course* while gradebook columns belong to a
*CourseOffering*, so:

* attaching a package ensures one ``AssessmentComponent`` (max 100) in
  **every offering of the course** — and creating an offering later
  ensures columns for the course's existing packages (signals in
  ``academic.signals``; also re-ensured on every score commit, so a
  column deleted by hand comes back on the next commit);
* committing a score upserts the student's ``ScoreEntry`` in each
  offering of the course the student is enrolled in (active/completed —
  the same membership pair the SCORM runtime itself uses).

Policy choices, deliberately:

* **Best attempt, not latest.** The value synced is
  ``SCORMAttempt.score_raw``, which ``standards.services`` already
  maintains as the best attempt (pass > higher score > recency). A
  worse re-attempt therefore never lowers the gradebook grade. The
  legacy player path (``scorm_service.record_runtime``) is latest-wins
  at the attempt row, so through that path the grade follows the latest
  commit — the runtime API is the canonical one.
* **Weight 0.** A new column must not silently re-weight a course whose
  weights already sum to 100 (``AssessmentComponent.clean`` rejects
  totals over 100). The column is visible in grid/report/CSV at
  85/100 immediately; the instructor raises its weight (and rebalances)
  when it should count toward the overall grade. In points mode it
  counts like any other item.
* **Post-grades gating (P1/E17) is preserved, never reset.** A new
  entry is posted (the platform default for new grades); if an
  instructor unposts the column/entry, later SCORM commits update the
  score but do **not** re-post it — students keep not seeing it until
  it is posted again.
* **Instructor authority wins.** An overridden, locked, exempt or
  excused entry is never overwritten by a SCORM commit.
* Completion/success are reflected in the entry ``notes``
  (``SCORM completion: completed; success: passed``) and surfaced in
  the gradebook report node (``source``/``notes``).
"""
from __future__ import annotations

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

MEMBERSHIP_STATUSES = ("active", "completed")


def _unique_name(offering, title: str, *, exclude_pk=None) -> str:
    """Component names are unique per offering; disambiguate collisions."""
    from academic.models import AssessmentComponent

    base = (title or "SCORM package").strip()[:255] or "SCORM package"
    taken = set(
        AssessmentComponent.objects.filter(course_offering=offering)
        .exclude(pk=exclude_pk)
        .values_list("name", flat=True)
    )
    if base not in taken:
        return base
    candidate = f"{base} (SCORM)"[:255]
    if candidate not in taken:
        return candidate
    n = 2
    while f"{base} (SCORM {n})"[:255] in taken:
        n += 1
    return f"{base} (SCORM {n})"[:255]


def ensure_component(package, offering):
    """The gradebook column for ``package`` in ``offering`` (idempotent)."""
    from academic.models import AssessmentComponent

    component = AssessmentComponent.objects.filter(
        course_offering=offering, scorm_package=package,
    ).first()
    if component is not None:
        # Keep max at 100 (scores are normalised 0-100); never touch an
        # instructor-set weight/category/hidden flag.
        if component.max_score != Decimal("100"):
            component.max_score = Decimal("100")
            component.save(update_fields=["max_score", "updated_at"])
        return component
    order = (
        AssessmentComponent.objects.filter(course_offering=offering)
        .order_by("-order").values_list("order", flat=True).first() or 0
    ) + 1
    return AssessmentComponent.objects.create(
        course_offering=offering,
        scorm_package=package,
        name=_unique_name(offering, package.title),
        description=(
            f"SCORM package '{package.title}' (version {package.version}). "
            "Score syncs automatically from the learner's best attempt; "
            "set a weight for it to count toward the overall grade."
        ),
        max_score=Decimal("100"),
        weight=Decimal("0"),
        order=order,
    )


def ensure_components_for_package(package) -> list:
    """One column in every offering of the package's course."""
    from academic.models import CourseOffering

    return [
        ensure_component(package, offering)
        for offering in CourseOffering.objects.filter(course_id=package.course_id)
    ]


def ensure_components_for_offering(offering) -> list:
    """Columns for every SCORM package already on the offering's course."""
    from academic.models.integrations import SCORMPackage

    return [
        ensure_component(package, offering)
        for package in SCORMPackage.objects.filter(course_id=offering.course_id)
    ]


@transaction.atomic
def sync_attempt_to_gradebook(attempt) -> list:
    """
    Upsert the student's ScoreEntry from a SCORMAttempt summary row.

    Returns the entries written (one per enrolled offering of the
    course). No enrollment -> no gradebook row (staff preview launches
    do not invent grades).
    """
    from academic.models import CourseOffering, Enrollment, ScoreEntry
    from academic.services.gradebook_service import log_grade_change

    package = attempt.package
    offering_ids = list(
        Enrollment.objects.filter(
            student_id=attempt.student_id, status__in=MEMBERSHIP_STATUSES,
            course_offering__course_id=package.course_id,
        ).values_list("course_offering_id", flat=True).distinct()
    )
    if not offering_ids:
        return []

    notes = (
        f"SCORM completion: {attempt.completion_status}; "
        f"success: {attempt.success_status}"
    )
    written = []
    for offering in CourseOffering.objects.filter(pk__in=offering_ids):
        component = ensure_component(package, offering)
        entry = ScoreEntry.objects.filter(
            student_id=attempt.student_id, component=component,
        ).first()
        if entry is not None and (
            entry.is_overridden or entry.is_locked
            or entry.status in ("exempt", "excused")
        ):
            # Instructor authority wins over the runtime.
            continue
        old_score = entry.earned_score if entry else None
        old_status = entry.status if entry else ""
        score = (
            Decimal(str(attempt.score_raw)).quantize(Decimal("0.01"))
            if attempt.score_raw is not None else None
        )
        defaults = {
            "earned_score": score,
            "status": "graded" if score is not None else "pending",
            "notes": notes,
            "graded_at": timezone.now(),
        }
        if entry is None:
            # New grades are posted by default platform-wide (E17); an
            # existing entry's is_posted is deliberately left alone.
            defaults["is_posted"] = True
            defaults["posted_at"] = timezone.now()
        entry, _created = ScoreEntry.objects.update_or_create(
            student_id=attempt.student_id, component=component,
            defaults=defaults,
        )
        if old_score != entry.earned_score or old_status != entry.status:
            log_grade_change(
                entry, "scorm_sync", old_score=old_score,
                old_status=old_status,
                reason=f"SCORM package '{package.title}' commit "
                       f"({notes}).",
            )
        written.append(entry)
    return written
