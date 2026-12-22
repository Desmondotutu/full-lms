"""
Per-student course activity + retention/at-risk evaluation (P2 item 9).

One row builder feeds three surfaces so they can never disagree about
who is inactive or missing work:

* the instructor Course Activity table
  (``GET /api/offerings/<id>/analytics/students/``),
* Retention Center evaluation (alerts are upserted from the same rows),
* the named course reports (``course_reports_service``).

Definitions, stated once:

* **Last access** is the tracked ``CourseAccessRecord`` (middleware
  instrumentation). **Last activity** is the newest evidence of work —
  tracked access, content progress, submissions, attempts, posts,
  messages — so a student active before instrumentation existed is not
  falsely flagged inactive. Inactivity is measured from last activity,
  falling back to enrolment date for a student who has done nothing.
* **Missed due dates** are gradebook components past ``due_at`` with no
  graded/late/excused/exempt entry, published assignments past
  ``due_at`` with no submitted submission (assignments linked to a
  component are counted once, via the component), and published
  assessments past ``close_at`` with no submitted attempt.
* **Grade** is the latest ``GradeRecord`` when one exists, else the
  weight-normalised average of graded/late score entries, else null
  (nothing graded yet is not 0 %).
* **Alerts** use the offering's ``RetentionSettings`` (defaults:
  inactive > 7 days, ≥ 1 missed, grade below the 70 pass mark).
"""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Count, Max
from django.utils import timezone

from core.constants import DEFAULT_PASS_MARK

DISCUSSION_KINDS = ("discussion", "class_conversation")


def thresholds_for(offering) -> dict:
    """Effective retention thresholds (stored settings or defaults)."""
    from academic.models.activity_tracking import RetentionSettings

    row = RetentionSettings.objects.filter(offering=offering).first()
    if row is None:
        return {
            "enabled": True,
            "inactivity_days": 7,
            "missed_threshold": 1,
            "grade_below_percent": float(DEFAULT_PASS_MARK),
            "configured": False,
        }
    return {
        "enabled": row.enabled,
        "inactivity_days": row.inactivity_days,
        "missed_threshold": row.missed_threshold,
        "grade_below_percent": float(row.grade_below_percent),
        "configured": True,
    }


def _iso(value):
    return value.isoformat() if value else None


def _max_dt(*values):
    present = [v for v in values if v]
    return max(present) if present else None


def student_activity_rows(offering, *, date_from=None, date_to=None,
                          thresholds=None, now=None) -> list[dict]:
    """One activity row per actively-enrolled student of ``offering``.

    ``date_from``/``date_to`` bound the *counted* activity (messages,
    posts, missed dues falling in range) for report runs; last access
    and grade are always current values.
    """
    from academic.models import (
        AssessmentComponent,
        Assignment,
        ChatMessage,
        ContentProgress,
        Enrollment,
        GradeRecord,
        ScoreEntry,
    )
    from academic.models.activity_tracking import CourseAccessRecord, UserActivity

    now = now or timezone.now()
    thresholds = thresholds or thresholds_for(offering)
    due_cutoff = min(now, date_to) if date_to else now

    enrollments = list(
        Enrollment.objects.filter(
            course_offering=offering, status__in=["active", "incomplete"],
        ).select_related("student").order_by("student__last_name", "student__first_name")
    )
    student_ids = [e.student_id for e in enrollments]
    if not student_ids:
        return []

    course_access = {
        r.user_id: r for r in CourseAccessRecord.objects.filter(
            offering=offering, user_id__in=student_ids,
        )
    }
    user_activity = {
        r.user_id: r for r in UserActivity.objects.filter(user_id__in=student_ids)
    }

    # ── Missed due dates ────────────────────────────────────────────────
    missed: dict[int, list[dict]] = {sid: [] for sid in student_ids}

    components = list(AssessmentComponent.objects.filter(
        course_offering=offering, due_at__isnull=False, due_at__lt=due_cutoff,
        **({"due_at__gte": date_from} if date_from else {}),
    ))
    entry_status = {
        (row["student_id"], row["component_id"]): row["status"]
        for row in ScoreEntry.objects.filter(
            component__in=components, student_id__in=student_ids,
        ).values("student_id", "component_id", "status")
    }
    satisfied = {"graded", "late", "excused", "exempt"}
    for component in components:
        for sid in student_ids:
            if entry_status.get((sid, component.id)) not in satisfied:
                missed[sid].append({
                    "type": "component", "id": component.id,
                    "title": component.name, "due_at": _iso(component.due_at),
                })

    assignments = list(Assignment.objects.filter(
        offering=offering, is_published=True, grade_component__isnull=True,
        due_at__isnull=False, due_at__lt=due_cutoff,
        **({"due_at__gte": date_from} if date_from else {}),
    ))
    if assignments:
        from academic.models import AssignmentSubmission

        submitted = set(AssignmentSubmission.objects.filter(
            assignment__in=assignments, student_id__in=student_ids,
            status="submitted",
        ).values_list("student_id", "assignment_id"))
        for assignment in assignments:
            for sid in student_ids:
                if (sid, assignment.id) not in submitted:
                    missed[sid].append({
                        "type": "assignment", "id": assignment.id,
                        "title": assignment.title, "due_at": _iso(assignment.due_at),
                    })

    from assessment.models import Assessment, AssessmentAttempt

    assessments = list(Assessment.objects.filter(
        course_offering=offering, status="published",
        close_at__isnull=False, close_at__lt=due_cutoff,
        **({"close_at__gte": date_from} if date_from else {}),
    ))
    if assessments:
        attempted = set(AssessmentAttempt.objects.filter(
            assessment__in=assessments, student_id__in=student_ids,
            status="submitted", is_preview=False,
        ).values_list("student_id", "assessment_id"))
        for assessment in assessments:
            for sid in student_ids:
                if (sid, assessment.id) not in attempted:
                    missed[sid].append({
                        "type": "assessment", "id": assessment.id,
                        "title": assessment.title, "due_at": _iso(assessment.close_at),
                    })

    # ── Messages & discussion posts ─────────────────────────────────────
    def _range(qs, field="created_at"):
        if date_from:
            qs = qs.filter(**{f"{field}__gte": date_from})
        if date_to:
            qs = qs.filter(**{f"{field}__lte": date_to})
        return qs

    message_counts = {
        row["author_id"]: row for row in _range(ChatMessage.objects.filter(
            channel__offering=offering, author_id__in=student_ids, is_deleted=False,
        )).values("author_id").annotate(count=Count("id"), last=Max("created_at"))
    }
    from collaboration.models import Post

    post_counts = {
        row["author_id"]: row for row in _range(Post.objects.filter(
            conversation__course_offering=offering,
            conversation__kind__in=DISCUSSION_KINDS,
            author_id__in=student_ids, is_deleted=False,
        )).values("author_id").annotate(
            count=Count("id"), last=Max("created_at"),
            threads=Count("conversation_id", distinct=True),
        )
    }

    # ── Derived last activity (pre-instrumentation evidence) ────────────
    progress_last = {
        row["enrollment__student_id"]: _max_dt(row["started"], row["completed"])
        for row in ContentProgress.objects.filter(
            enrollment__course_offering=offering,
            enrollment__student_id__in=student_ids,
        ).values("enrollment__student_id").annotate(
            started=Max("started_at"), completed=Max("completed_at"),
        )
    }
    attempt_last = {
        row["student_id"]: _max_dt(row["started"], row["submitted"])
        for row in AssessmentAttempt.objects.filter(
            assessment__course_offering=offering, student_id__in=student_ids,
            is_preview=False,
        ).values("student_id").annotate(
            started=Max("started_at"), submitted=Max("submitted_at"),
        )
    }

    # ── Grades ──────────────────────────────────────────────────────────
    latest_record: dict[int, GradeRecord] = {}
    for record in GradeRecord.objects.filter(
        course_offering=offering, student_id__in=student_ids,
    ).order_by("student_id", "-version"):
        latest_record.setdefault(record.student_id, record)

    weighted: dict[int, list] = {}
    for entry in ScoreEntry.objects.filter(
        component__course_offering=offering, student_id__in=student_ids,
        status__in=["graded", "late"], earned_score__isnull=False,
        is_excluded=False,
    ).select_related("component"):
        if entry.component.max_score:
            pct = float(entry.earned_score) / float(entry.component.max_score) * 100
            weighted.setdefault(entry.student_id, []).append(
                (pct, float(entry.component.weight))
            )

    rows = []
    for enrollment in enrollments:
        sid = enrollment.student_id
        student = enrollment.student
        access = course_access.get(sid)
        platform = user_activity.get(sid)
        last_activity = _max_dt(
            access.last_access_at if access else None,
            progress_last.get(sid),
            attempt_last.get(sid),
            message_counts.get(sid, {}).get("last"),
            post_counts.get(sid, {}).get("last"),
        )
        inactive_since = last_activity or enrollment.enrolled_at
        days_inactive = max(0, (now - inactive_since).days) if inactive_since else None

        record = latest_record.get(sid)
        if record is not None:
            grade_percent = round(float(record.total_score), 2)
            grade_letter = record.letter_grade or None
            grade_source = "grade_record"
        elif weighted.get(sid):
            total_weight = sum(w for _, w in weighted[sid])
            grade_percent = (
                round(sum(p * w for p, w in weighted[sid]) / total_weight, 2)
                if total_weight else None
            )
            grade_letter = None
            grade_source = "score_entries" if grade_percent is not None else None
        else:
            grade_percent = grade_letter = grade_source = None

        student_missed = sorted(missed[sid], key=lambda m: m["due_at"] or "")
        alerts = []
        if days_inactive is not None and days_inactive > thresholds["inactivity_days"]:
            alerts.append({
                "rule": "inactive",
                "label": f"Inactive {days_inactive} days",
                "days_inactive": days_inactive,
            })
        if len(student_missed) >= thresholds["missed_threshold"] and student_missed:
            alerts.append({
                "rule": "missed_work",
                "label": f"{len(student_missed)} missed due date(s)",
                "missed_count": len(student_missed),
            })
        if grade_percent is not None and grade_percent < thresholds["grade_below_percent"]:
            alerts.append({
                "rule": "low_grade",
                "label": f"Grade {grade_percent}% below {thresholds['grade_below_percent']}%",
                "grade_percent": grade_percent,
            })

        rows.append({
            "student_id": sid,
            "student_name": student.get_full_name() or student.email or f"Student {sid}",
            "email": student.email,
            "enrollment_id": enrollment.id,
            "enrolled_at": _iso(enrollment.enrolled_at),
            "last_access_at": _iso(access.last_access_at) if access else None,
            "first_access_at": _iso(access.first_access_at) if access else None,
            "course_access_count": access.access_count if access else 0,
            "platform_last_access_at": _iso(platform.last_access_at) if platform else None,
            "last_activity_at": _iso(last_activity),
            "days_inactive": days_inactive,
            "missed_count": len(student_missed),
            "missed": student_missed,
            "message_count": message_counts.get(sid, {}).get("count", 0),
            "discussion_post_count": post_counts.get(sid, {}).get("count", 0),
            "discussion_thread_count": post_counts.get(sid, {}).get("threads", 0),
            "grade_percent": grade_percent,
            "grade_letter": grade_letter,
            "grade_source": grade_source,
            "alerts": alerts,
            "at_risk": bool(alerts),
        })
    return rows


def assessment_student_activity(assessment) -> dict:
    """Student Activity Details for one assessment (BB G8).

    Reuses attempt instrumentation already present: started/submitted/
    last-activity timestamps and accumulated time. Roster students with
    no attempt are included with an empty attempt list — "never opened
    it" is exactly what an instructor opens this view to see. Preview
    attempts are excluded, as everywhere else.
    """
    from academic.models import Enrollment
    from assessment.models import AssessmentAttempt

    offering = assessment.course_offering
    enrollments = list(
        Enrollment.objects.filter(
            course_offering=offering, status__in=["active", "incomplete", "completed"],
        ).select_related("student").order_by("student__last_name", "student__first_name")
    )
    attempts_by_student: dict[int, list] = {}
    for attempt in AssessmentAttempt.objects.filter(
        assessment=assessment, is_preview=False,
    ).order_by("student_id", "attempt_number"):
        if attempt.submitted_at and attempt.started_at:
            wall = int((attempt.submitted_at - attempt.started_at).total_seconds())
        else:
            wall = None
        attempts_by_student.setdefault(attempt.student_id, []).append({
            "attempt_id": attempt.id,
            "attempt_number": attempt.attempt_number,
            "status": attempt.status,
            "started_at": _iso(attempt.started_at),
            "submitted_at": _iso(attempt.submitted_at),
            "last_activity_at": _iso(attempt.last_activity_at),
            "time_spent_seconds": attempt.accumulated_time_seconds or wall,
            "percentage": float(attempt.percentage) if attempt.percentage is not None else None,
            "passed": attempt.passed,
        })

    students = []
    for enrollment in enrollments:
        attempts = attempts_by_student.get(enrollment.student_id, [])
        students.append({
            "student_id": enrollment.student_id,
            "student_name": (
                enrollment.student.get_full_name()
                or enrollment.student.email
                or f"Student {enrollment.student_id}"
            ),
            "attempt_count": len(attempts),
            "first_access_at": attempts[0]["started_at"] if attempts else None,
            "last_access_at": (
                max((a["last_activity_at"] or a["started_at"] or "") for a in attempts)
                if attempts else None
            ),
            "total_time_spent_seconds": sum(
                a["time_spent_seconds"] or 0 for a in attempts
            ),
            "attempts": attempts,
        })
    # Attempters no longer on the roster still happened; append them.
    roster_ids = {e.student_id for e in enrollments}
    for sid, attempts in attempts_by_student.items():
        if sid not in roster_ids:
            students.append({
                "student_id": sid, "student_name": f"Student {sid}",
                "attempt_count": len(attempts),
                "first_access_at": attempts[0]["started_at"],
                "last_access_at": max(
                    (a["last_activity_at"] or a["started_at"] or "") for a in attempts
                ),
                "total_time_spent_seconds": sum(
                    a["time_spent_seconds"] or 0 for a in attempts
                ),
                "attempts": attempts,
            })

    return {
        "assessment": {
            "id": assessment.id, "title": assessment.title,
            "offering_id": offering.id, "status": assessment.status,
            "close_at": _iso(assessment.close_at),
        },
        "generated_at": timezone.now().isoformat(),
        "students": students,
    }


# ── Retention Center ────────────────────────────────────────────────────────

def serialize_alert(alert) -> dict:
    return {
        "id": alert.id,
        "offering_id": alert.offering_id,
        "student_id": alert.student_id,
        "student_name": (
            alert.student.get_full_name() or alert.student.email
            or f"Student {alert.student_id}"
        ),
        "rule": alert.rule,
        "rule_label": alert.get_rule_display(),
        "status": alert.status,
        "detail": alert.detail,
        "first_triggered_at": _iso(alert.first_triggered_at),
        "last_triggered_at": _iso(alert.last_triggered_at),
        "resolved_at": _iso(alert.resolved_at),
        "acknowledged_at": _iso(alert.acknowledged_at),
        "dismissed_at": _iso(alert.dismissed_at),
    }


def evaluate_retention(offering, *, now=None) -> dict:
    """Evaluate at-risk rules for one offering and upsert alerts.

    A firing rule creates/refreshes its alert row; an acknowledged or
    dismissed alert stays acknowledged/dismissed while the condition
    persists (the instructor already decided), and a rule that stops
    firing resolves its alert. A resolved alert that fires again
    reactivates with a fresh first-triggered time.
    """
    from academic.models.activity_tracking import RetentionAlert

    now = now or timezone.now()
    thresholds = thresholds_for(offering)
    if not thresholds["enabled"]:
        alerts = RetentionAlert.objects.filter(offering=offering).select_related("student")
        return {
            "offering_id": offering.id, "enabled": False,
            "thresholds": thresholds, "evaluated_at": now.isoformat(),
            "alerts": [serialize_alert(a) for a in alerts],
        }

    rows = student_activity_rows(offering, thresholds=thresholds, now=now)
    firing: set[tuple[int, str]] = set()
    for row in rows:
        for alert in row["alerts"]:
            firing.add((row["student_id"], alert["rule"]))
            existing = RetentionAlert.objects.filter(
                offering=offering, student_id=row["student_id"], rule=alert["rule"],
            ).first()
            detail = {k: v for k, v in alert.items() if k != "rule"}
            if existing is None:
                RetentionAlert.objects.create(
                    offering=offering, student_id=row["student_id"],
                    rule=alert["rule"], status=RetentionAlert.Status.ACTIVE,
                    detail=detail, first_triggered_at=now, last_triggered_at=now,
                )
            elif existing.status == RetentionAlert.Status.RESOLVED:
                existing.status = RetentionAlert.Status.ACTIVE
                existing.detail = detail
                existing.first_triggered_at = now
                existing.last_triggered_at = now
                existing.resolved_at = None
                existing.acknowledged_by = existing.acknowledged_at = None
                existing.dismissed_by = existing.dismissed_at = None
                existing.save()
            else:
                existing.detail = detail
                existing.last_triggered_at = now
                existing.save(update_fields=["detail", "last_triggered_at"])

    for alert in RetentionAlert.objects.filter(offering=offering).exclude(
        status=RetentionAlert.Status.RESOLVED,
    ):
        if (alert.student_id, alert.rule) not in firing:
            alert.status = RetentionAlert.Status.RESOLVED
            alert.resolved_at = now
            alert.save(update_fields=["status", "resolved_at"])

    alerts = (
        RetentionAlert.objects.filter(offering=offering)
        .exclude(status=RetentionAlert.Status.RESOLVED)
        .select_related("student")
    )
    return {
        "offering_id": offering.id, "enabled": True,
        "thresholds": thresholds, "evaluated_at": now.isoformat(),
        "at_risk_students": sum(1 for r in rows if r["at_risk"]),
        "alerts": [serialize_alert(a) for a in alerts],
    }
