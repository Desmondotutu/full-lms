"""
Attendance service — marking workflow and optional gradebook integration.

Blackboard parity Phase B (row #66): take attendance per meeting
(present / late / absent / excused), with an optional push into the
gradebook as a weighted "Attendance" component so attendance
participates in the existing weighted calculation engine.

Grading contract (documented + tested):
    ratio = Σ(count[status] × value[status]) / denominator
    earned = ratio * component.max_score

The values and the denominator come from the offering's AttendancePolicy
(INSTRUCTOR-COURSE-VIEW-SPEC §5.3 — the instructor's attendance settings
panel). The defaults reproduce the contract that long predates the policy
model, so an offering that never opens the panel still grades as:

    present = 100%, late = 50%, absent = 0%, excused excluded
    ratio = (present + late*0.5) / (total_marked_meetings - excused)
"""

import contextlib
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from academic.models import (
    AttendanceMeeting,
    AttendancePolicy,
    AttendanceRecord,
    Enrollment,
    GradingScale,
)
from core_platform.audit import AuditLogger

#: One gradebook column per offering is the attendance column's name.
ATTENDANCE_COMPONENT_NAME = "Attendance"

#: Fields the settings panel is allowed to change.
POLICY_FIELDS = (
    "present_value",
    "late_value",
    "absent_value",
    "excused_value",
    "include_excused",
    "use_as_grade",
    "gradebook_weight",
    "grading_scale",
)

#: FK fields are snapshotted by id — the trail has to keep reading correctly
#: even after the referenced grading scale is deleted.
_AUDIT_ATTRS = {"grading_scale": "grading_scale_id"}

#: ``attendance_summary(scale=...)`` sentinel: "work the scale out yourself".
#: A loop over a roster passes the resolved scale (including ``None``) so the
#: lookup happens once per offering instead of once per student.
_UNRESOLVED = object()


def _audit_value(value):
    """Canonical, JSON-safe form of one settings value for the audit trail."""
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return value


def policy_snapshot(policy) -> dict:
    """Every settings field's current value, keyed for the audit trail.

    Recorded as the event's ``before_state`` / ``after_state`` so the admin
    audit trail can answer "from what to what". The policy row itself only
    ever holds the newest values, so history cannot be reconstructed from it.
    """
    return {
        field: _audit_value(getattr(policy, _AUDIT_ATTRS.get(field, field)))
        for field in POLICY_FIELDS
    }


def _offering_label(offering) -> str:
    """Human label for the trail: which offering the values belong to."""
    code = getattr(getattr(offering, "course", None), "code", "") or ""
    section = getattr(offering, "section", "") or ""
    label = f"{code} — Section {section}".strip(" —")
    return label or f"Offering {offering.pk}"


def can_mark(user, meeting: AttendanceMeeting) -> bool:
    """Only offering staff (or tenant admins) may take attendance."""
    if not user or not user.is_authenticated:
        return False
    if user.role == "institution_admin":
        return True
    from academic.services.chat_service import offering_staff_ids

    return user.id in offering_staff_ids(meeting.offering)


@transaction.atomic
def mark_attendance(
    *,
    meeting: AttendanceMeeting,
    entries: list[dict],
    actor,
) -> list[AttendanceRecord]:
    """
    Bulk-set attendance for one meeting.

    `entries` = [{"enrollment_id": int, "status": "present|late|absent|excused"}]
    Idempotent upsert; re-marking overwrites the prior status.
    """
    if not can_mark(actor, meeting):
        raise PermissionError("Only course staff can take attendance.")

    if meeting.records_locked:
        raise ValidationError("This meeting's attendance is locked.")

    valid_statuses = {choice[0] for choice in AttendanceRecord.STATUS_CHOICES}
    enrollment_ids = {e["enrollment_id"] for e in entries}
    found = {
        e.id: e
        for e in Enrollment.objects.filter(id__in=enrollment_ids).select_related(
            "student", "course_offering"
        )
    }

    records = []
    for entry in entries:
        enrollment = found.get(entry["enrollment_id"])
        if enrollment is None or enrollment.status != "active":
            raise ValidationError(
                f"Enrollment {entry['enrollment_id']} is not active in this offering."
            )
        if enrollment.course_offering_id != meeting.offering_id:
            raise ValidationError(
                f"Enrollment {entry['enrollment_id']} does not belong to this offering."
            )
        status_value = entry["status"]
        if status_value not in valid_statuses:
            raise ValidationError(f"Invalid attendance status: {status_value!r}")

        defaults = {
            "status": status_value,
            "recorded_by": actor,
            "recorded_at": timezone.now(),
        }
        # Reason is optional (absence/excuse note — §5.1). Re-marking
        # without one clears the prior note rather than silently
        # keeping stale text against a new status.
        if "reason" in entry:
            defaults["reason"] = entry["reason"] or ""

        record, _ = AttendanceRecord.objects.update_or_create(
            meeting=meeting,
            enrollment=enrollment,
            defaults=defaults,
        )
        records.append(record)

    _audit(
        actor=actor,
        action="attendance.marked",
        target_type="attendance_meeting",
        target_id=meeting.id,
        metadata={
            "meeting_date": str(meeting.meeting_date),
            "count": len(records),
        },
    )

    # A register is what ATTENDANCE_RATE / PERFECT_ATTENDANCE measure. One
    # pass for every learner this call touched — not one per row, which would
    # re-read the same achievements for each student in the class.
    from academic.services.achievements_service import after_learning_event

    after_learning_event(
        offering_id=meeting.offering_id,
        student_ids=[record.enrollment.student_id for record in records],
        reason="attendance.recorded",
    )
    return records


def policy_for(offering) -> AttendancePolicy:
    """The offering's attendance settings, or unsaved defaults.

    Reading never writes: an offering that has never opened the settings
    panel gets a default-valued instance (not a row), so the summary and
    the grids behave identically to before this model existed.
    """
    offering_id = getattr(offering, "pk", offering)
    policy = AttendancePolicy.objects.filter(offering_id=offering_id).first()
    if policy is not None:
        return policy
    return AttendancePolicy(offering_id=offering_id)


def scale_for(offering, *, policy=None) -> "GradingScale | None":
    """The scale a student's overall attendance figure is read against.

    The settings panel's own choice wins; an unset choice falls back to the
    course's bound scale, and an institution with no scale at all leaves the
    figure a plain percentage. This is the same resolution the settings API
    reports as ``effective_grading_scale_id`` — one rule, one place.

    The bands are prefetched: callers loop over a roster, and converting N
    students must not cost N queries.
    """
    policy = policy or policy_for(offering)
    scale_id = policy.grading_scale_id or offering.course.grading_scale_id
    if not scale_id:
        return None
    return GradingScale.objects.filter(pk=scale_id).prefetch_related("grade_points").first()


def attendance_grade(scale, percentage) -> dict:
    """A student's overall attendance figure *in the chosen scale*.

    §5.3.4: the picker is a conversion, not a stored id. This never returns
    ``None`` — with no scale, or a percentage scale, the figure already is
    the percentage — so every caller has exactly one thing to render:

      * letter     → the band's own label (``B+``), with its grade point
      * pass_fail  → Complete / Incomplete, from the band's ``is_passing``
      * custom     → the band's grade point (a points scale), else its label
      * percentage → the percentage itself

    The percentage is always reported alongside, so converting a figure can
    never hide what it was converted from. Completion is worded here (the
    registrant-facing exports read the API's own strings); the app renders
    ``is_passing`` in the reader's language.

    ``percentage`` may be ``None``: a student with no recorded sessions has
    no attendance figure, and the callers that can produce one say so with
    ``None`` rather than 0% (see ``education_record_service``). Converting an
    absent figure reports an absent figure — ``percentage`` and ``display``
    are ``None``, with every scale-derived field — instead of raising, so an
    export of a course the student never attended still builds.
    """
    has_figure = percentage is not None
    percentage = round(float(percentage), 2) if has_figure else None
    band = scale.grade_for_percentage(percentage) if scale is not None and has_figure else None
    scale_type = scale.scale_type if scale is not None else "percentage"
    letter = band.letter_grade if band is not None else None
    points = band.grade_point if band is not None else None

    display = f"{percentage:g}%" if has_figure else None
    if band is not None:
        if scale_type == "letter":
            display = letter or display
        elif scale_type == "pass_fail":
            # A completion scale's vocabulary is the type, not the band label
            # (which is capped at five characters and so cannot spell
            # "Incomplete"): the band only decides which side of it the
            # figure falls on.
            display = "Complete" if band.is_passing else "Incomplete"
        elif scale_type == "custom" and points is not None:
            display = f"{points:.2f}"
        else:
            display = letter or display

    return {
        "percentage": percentage,
        "display": display,
        "scale_id": scale.pk if scale is not None else None,
        "scale_name": scale.name if scale is not None else None,
        "scale_type": scale_type,
        "scale_type_display": (scale.get_scale_type_display() if scale is not None else None),
        "letter_grade": letter,
        "grade_point": f"{points:.2f}" if points is not None else None,
        "is_passing": band.is_passing if band is not None else None,
        "band": (
            {
                "min_percentage": str(band.min_percentage),
                "max_percentage": str(band.max_percentage),
            }
            if band is not None
            else None
        ),
    }


def attendance_summary(enrollment: Enrollment, *, policy=None, scale=_UNRESOLVED) -> dict:
    """Per-student attendance roll-up used by the grid and reports.

    Reads the offering's policy so the panel's numbers and the grade the
    student receives cannot disagree: one calculation, one source of values.
    ``attendance_grade`` then reads that figure against the offering's chosen
    scale, so the same number is reported as the instructor asked for it.
    """
    records = AttendanceRecord.objects.filter(enrollment=enrollment)
    counts = {"present": 0, "late": 0, "absent": 0, "excused": 0}
    for r in records:
        counts[r.status] += 1
    total = sum(counts.values())

    policy = policy or policy_for(enrollment.course_offering)
    if scale is _UNRESOLVED:
        scale = scale_for(enrollment.course_offering, policy=policy)
    values = policy.value_by_status
    # Excused sessions drop out of the denominator unless the panel says
    # they are counted — the default (off) matches the pre-policy contract.
    denominator = total if policy.include_excused else total - counts["excused"]
    numerator = sum(Decimal(counts[status]) * values[status] for status in counts)
    ratio = float(numerator / Decimal(denominator)) if denominator > 0 else 0.0
    return {
        "total_meetings": total,
        "present": counts["present"],
        "late": counts["late"],
        "absent": counts["absent"],
        "excused": counts["excused"],
        "attendance_ratio": round(ratio, 4),
        "attendance_grade": attendance_grade(scale, ratio * 100),
        **hours_summary(enrollment),
    }


@transaction.atomic
def save_attendance_policy(*, offering, values: dict, actor=None):
    """Save the offering's attendance settings and act on them.

    Saving does three things in one transaction, because the panel promises
    all three at once: persist the values, push (or remove) the gradebook
    column, and rewrite the scores it feeds. Returns ``(policy, component)``
    with ``component`` None when attendance is not being used as a grade.

    ``values`` only needs the fields being changed; anything absent keeps its
    current value. Invalid combinations (an out-of-range value, or excused
    counting with no excused value) raise Django ``ValidationError`` so the
    API can answer 400 rather than persist a figure nobody can explain.
    """
    policy, created = AttendancePolicy.objects.get_or_create(offering=offering)
    # Snapshot before the write: the audit trail answers "from what to what",
    # and a brand-new row starts from exactly the defaults ``policy_for``
    # promises an offering that has never opened the panel.
    before = policy_snapshot(policy)
    changed: dict[str, str] = {}
    for field in POLICY_FIELDS:
        if field in values:
            setattr(policy, field, values[field])
            changed[field] = str(values[field])
    policy.updated_by = actor
    policy.full_clean()
    policy.save()
    after = policy_snapshot(policy)
    changes = {
        field: {"from": before[field], "to": after[field]}
        for field in POLICY_FIELDS
        if before[field] != after[field]
    }

    component = None
    if policy.use_as_grade:
        component = sync_to_gradebook(
            offering,
            weight=policy.gradebook_weight,
            actor=actor,
        )
    else:
        remove_gradebook_column(offering, actor=actor)

    _audit(
        actor=actor,
        action="attendance.policy_updated",
        target_type="course_offering",
        target_id=offering.pk,
        before_state=before,
        after_state=after,
        metadata={
            "created": created,
            **changed,
            # Field-level diff so the trail reads "Late 50.00 → 25.00"
            # without the viewer diffing the two snapshots itself.
            "changes": changes,
            # Which offering, in words — the target id alone is not readable.
            "offering": _offering_label(offering),
        },
    )
    return policy, component


def hours_summary(enrollment: Enrollment) -> dict:
    """Flight / simulator / ground hours attended (mapping rows #17–18).

    A flight or simulator session credits its full block time to anyone
    who was there — present *or* late, because a student who arrived
    late still flew the sortie. Absent and excused credit nothing. Ground
    (classroom + briefing) hours are reported too, so the three numbers
    reconcile against the same meeting set a regulator sees.

    ``hours_by_type`` sums the sessions that carry no duration rather
    than dropping them: the caller has to be able to say "this figure is
    incomplete" instead of quietly under-reporting training time.
    """
    meetings = {
        m.id: m
        for m in AttendanceMeeting.objects.filter(
            offering_id=enrollment.course_offering_id,
        )
    }
    credited = {"flight": 0.0, "simulator": 0.0, "ground": 0.0}
    by_type: dict[str, dict] = {}
    without_duration = 0
    attended_sessions = 0

    records = AttendanceRecord.objects.filter(
        enrollment=enrollment,
    ).select_related("meeting")

    for record in records:
        meeting = meetings.get(record.meeting_id) or record.meeting
        bucket = by_type.setdefault(
            meeting.session_type,
            {
                "sessions_attended": 0,
                "minutes": 0,
                "hours": 0.0,
                "without_duration": 0,
            },
        )
        if record.status not in ("present", "late"):
            continue
        attended_sessions += 1
        bucket["sessions_attended"] += 1
        if meeting.duration_minutes is None:
            without_duration += 1
            bucket["without_duration"] += 1
            continue
        bucket["minutes"] += meeting.duration_minutes
        bucket["hours"] = round(bucket["minutes"] / 60.0, 2)
        if meeting.session_type == "flight":
            credited["flight"] += meeting.duration_minutes
        elif meeting.session_type == "simulator":
            credited["simulator"] += meeting.duration_minutes
        else:
            credited["ground"] += meeting.duration_minutes

    return {
        "sessions_attended": attended_sessions,
        "flight_hours": round(credited["flight"] / 60.0, 2),
        "simulator_hours": round(credited["simulator"] / 60.0, 2),
        "ground_hours": round(credited["ground"] / 60.0, 2),
        "total_hours": round(
            (credited["flight"] + credited["simulator"] + credited["ground"]) / 60.0, 2
        ),
        "hours_by_type": by_type,
        "sessions_without_duration": without_duration,
    }


def regulatory_attendance_report(*, offering=None, student=None) -> dict:
    """Regulatory attendance return (mapping §15.3 row #19).

    One row per student: sessions attended and the flight / simulator /
    ground hours those sessions credited, plus the completeness caveat
    (sessions with no recorded duration). This is the shape an authority
    asks for — "how many hours did this candidate actually receive?" —
    and it is derived from the same attendance records the teacher
    marked, so it cannot drift from the class roster.
    """
    if offering is None and student is None:
        raise ValueError("Either offering or student is required.")

    enrollments = (
        Enrollment.objects.filter(course_offering=offering)
        if offering is not None
        else Enrollment.objects.filter(student=student)
    )
    enrollments = enrollments.select_related(
        "student",
        "course_offering",
        "course_offering__course",
        "course_offering__term",
    ).order_by("student__last_name", "student__first_name")

    rows = []
    for enrollment in enrollments:
        summary = hours_summary(enrollment)
        attendance = attendance_summary(enrollment)
        rows.append(
            {
                "enrollment_id": enrollment.id,
                "student_id": enrollment.student_id,
                "student_name": enrollment.student.get_full_name(),
                "staff_id": getattr(enrollment.student, "staff_id", ""),
                "course_code": enrollment.course_offering.course.code,
                "course_title": enrollment.course_offering.course.title,
                "term": enrollment.course_offering.term.name,
                "enrollment_status": enrollment.status,
                "sessions_attended": summary["sessions_attended"],
                "flight_hours": summary["flight_hours"],
                "simulator_hours": summary["simulator_hours"],
                "ground_hours": summary["ground_hours"],
                "total_hours": summary["total_hours"],
                "sessions_without_duration": summary["sessions_without_duration"],
                "attendance_ratio": attendance["attendance_ratio"],
            }
        )

    return {
        "format": "aviatolms-regulatory-attendance/1",
        "generated_at": timezone.now().isoformat(),
        "scope": "offering" if offering is not None else "student",
        "sessions": {
            "flight": AttendanceMeeting.objects.filter(
                offering_id=offering.id if offering else None, session_type="flight"
            ).count()
            if offering
            else None,
        }
        if offering is not None
        else None,
        "rows": rows,
        "totals": {
            "students": len(rows),
            "flight_hours": round(sum(r["flight_hours"] for r in rows), 2),
            "simulator_hours": round(sum(r["simulator_hours"] for r in rows), 2),
            "ground_hours": round(sum(r["ground_hours"] for r in rows), 2),
            "sessions_without_duration": sum(r["sessions_without_duration"] for r in rows),
        },
        "caveat": (
            "Hours are derived from session duration × attendance. "
            "Sessions with no recorded duration credit no hours and are "
            "counted in 'sessions_without_duration' so this return is "
            "never silently incomplete."
        ),
    }


@transaction.atomic
def sync_to_gradebook(offering, *, max_score=100, weight=None, actor=None):
    """
    Create/refresh the offering's "Attendance" assessment component from
    current attendance data so it flows into the weighted grade
    calculation like any other column (row #66: "attendance as part of
    grade calculations").

    Idempotent: creates the component if missing (is_offline=True),
    updates its weight/max score when the settings panel changed them,
    then rewrites each active student's earned score from their summary.
    ``weight`` defaults to the offering's policy weight.
    """
    from academic.models.gradebook import AssessmentComponent, ScoreEntry

    if weight is None:
        weight = policy_for(offering).gradebook_weight
    weight_decimal = Decimal(str(weight))
    max_score_decimal = Decimal(str(max_score))

    component, created = AssessmentComponent.objects.get_or_create(
        course_offering=offering,
        name=ATTENDANCE_COMPONENT_NAME,
        defaults={
            "max_score": max_score_decimal,
            "weight": weight_decimal,
            "order": 99,
            "is_offline": True,
        },
    )
    if created:
        _audit(
            actor=actor,
            action="attendance.gradebook_component_created",
            target_type="assessment_component",
            target_id=component.id,
            metadata={"offering_id": offering.id, "weight": str(weight_decimal)},
        )
    elif component.weight != weight_decimal or component.max_score != max_score_decimal:
        # A weight change has to move the column itself, not just the
        # ratio — otherwise the panel would show a number the gradebook
        # disagrees with.
        previous = {"weight": str(component.weight), "max_score": str(component.max_score)}
        component.weight = weight_decimal
        component.max_score = max_score_decimal
        component.save(update_fields=["weight", "max_score", "updated_at"])
        _audit(
            actor=actor,
            action="attendance.gradebook_component_updated",
            target_type="assessment_component",
            target_id=component.id,
            metadata={
                "offering_id": offering.id,
                "previous": previous,
                "weight": str(weight_decimal),
            },
        )

    for enrollment in offering.enrollments.filter(status="active"):
        summary = attendance_summary(enrollment)
        if summary["total_meetings"] == 0:
            continue
        earned = Decimal(str(summary["attendance_ratio"])) * component.max_score
        ScoreEntry.objects.update_or_create(
            student=enrollment.student,
            component=component,
            defaults={
                "earned_score": earned.quantize(Decimal("0.01")),
                "status": "graded",
            },
        )
    return component


@transaction.atomic
def remove_gradebook_column(offering, *, actor=None) -> int:
    """Drop the offering's attendance column and the scores it fed.

    Called when "Use attendance as a grade" is switched off. Deleting is the
    honest reading of the switch: leaving a zero-weight column behind would
    keep a phantom line in the gradebook, and re-enabling recreates both the
    column and its scores from the same attendance records.
    """
    from academic.models.gradebook import AssessmentComponent

    deleted, _ = AssessmentComponent.objects.filter(
        course_offering=offering,
        name=ATTENDANCE_COMPONENT_NAME,
    ).delete()
    if deleted:
        _audit(
            actor=actor,
            action="attendance.gradebook_component_removed",
            target_type="course_offering",
            target_id=offering.pk,
            metadata={"offering_id": offering.id, "rows": deleted},
        )
    return deleted


def regulatory_attendance_csv(document: dict) -> str:
    """Render the regulatory return as CSV (no BOM; LF endings).

    One row per candidate, columns in the order an authority expects to
    read them: identity, course, then the hours. Kept next to the
    document builder so the header can never drift from the keys.
    """
    import csv
    import io

    headers = [
        "Course",
        "Title",
        "Term",
        "Student",
        "Staff ID",
        "Enrollment",
        "Sessions attended",
        "Flight hours",
        "Simulator hours",
        "Ground hours",
        "Total hours",
        "Sessions without duration",
        "Attendance %",
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(headers)
    for row in document["rows"]:
        writer.writerow(
            [
                row["course_code"],
                row["course_title"],
                row["term"],
                row["student_name"],
                row["staff_id"],
                row["enrollment_status"],
                row["sessions_attended"],
                row["flight_hours"],
                row["simulator_hours"],
                row["ground_hours"],
                row["total_hours"],
                row["sessions_without_duration"],
                round(row["attendance_ratio"] * 100, 2),
            ]
        )
    return buffer.getvalue()


def _audit(
    *, actor, action, target_type, target_id, metadata=None, before_state=None, after_state=None
):
    with contextlib.suppress(Exception):
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            before_state=before_state,
            after_state=after_state,
            metadata=metadata or {},
        )
