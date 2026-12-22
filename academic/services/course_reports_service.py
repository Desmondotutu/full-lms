"""
Course Reports catalogue (P2 item 9 — Blackboard "Run Report" parity).

Five named reports, each a pure function of (offering, parameters)
returning ``{headers, rows}`` so JSON preview, CSV download and PDF
download are three renderings of one result and cannot drift apart:

* ``course-activity-overview`` — Course Activity Overview
* ``overall-summary-user-activity`` — Overall Summary of User Activity
* ``student-overview`` — Student Overview (one student; requires
  ``student_id``)
* ``course-performance`` — Course Performance
* ``user-activity-in-forums`` — User Activity in Forums

Parameters: ``date_from`` / ``date_to`` (counted activity window) and
``student_id`` (required by Student Overview, optional filter elsewhere).
PDF rendering reuses the education-record reportlab helpers
(``_table``, ``NumberedCanvas``, confidentiality footer) exactly as the
attendance report does.
"""
from __future__ import annotations

import csv
import io

from django.db.models import Avg, Count, Max
from django.utils import timezone

from academic.services.student_activity_service import (
    DISCUSSION_KINDS,
    student_activity_rows,
)

REPORTS = [
    {
        "slug": "course-activity-overview",
        "title": "Course Activity Overview",
        "description": "Per-student last access, activity counts, missed due dates, grade and alerts.",
        "parameters": ["date_from", "date_to", "student_id"],
        "requires_student": False,
    },
    {
        "slug": "overall-summary-user-activity",
        "title": "Overall Summary of User Activity",
        "description": "Activity totals per user: course accesses, content completions, submissions, posts and messages.",
        "parameters": ["date_from", "date_to", "student_id"],
        "requires_student": False,
    },
    {
        "slug": "student-overview",
        "title": "Student Overview",
        "description": "One student's activity, missed work, grade and alerts in this course.",
        "parameters": ["date_from", "date_to", "student_id"],
        "requires_student": True,
    },
    {
        "slug": "course-performance",
        "title": "Course Performance",
        "description": "Per-assessment-component graded/missing counts and average scores.",
        "parameters": ["date_from", "date_to"],
        "requires_student": False,
    },
    {
        "slug": "user-activity-in-forums",
        "title": "User Activity in Forums",
        "description": "Discussion posts per user per forum, with last-post time.",
        "parameters": ["date_from", "date_to", "student_id"],
        "requires_student": False,
    },
]

REPORT_BY_SLUG = {r["slug"]: r for r in REPORTS}


def _fmt_dt(iso):
    return iso.replace("T", " ")[:16] if iso else "Never"


def _rows(offering, date_from, date_to, student_id):
    rows = student_activity_rows(offering, date_from=date_from, date_to=date_to)
    if student_id:
        rows = [r for r in rows if r["student_id"] == student_id]
    return rows


def _course_activity_overview(offering, date_from, date_to, student_id):
    headers = ["Student", "Last course access", "Days inactive", "Course accesses",
               "Messages", "Discussion posts", "Missed due dates", "Grade %", "Alerts"]
    rows = [[
        r["student_name"], _fmt_dt(r["last_access_at"]), r["days_inactive"],
        r["course_access_count"], r["message_count"], r["discussion_post_count"],
        r["missed_count"],
        r["grade_percent"] if r["grade_percent"] is not None else "—",
        "; ".join(a["label"] for a in r["alerts"]) or "—",
    ] for r in _rows(offering, date_from, date_to, student_id)]
    return headers, rows


def _overall_summary(offering, date_from, date_to, student_id):
    from academic.models import ContentProgress
    from assessment.models import AssessmentAttempt

    base = _rows(offering, date_from, date_to, student_id)
    ids = [r["student_id"] for r in base]

    completions_qs = ContentProgress.objects.filter(
        enrollment__course_offering=offering, enrollment__student_id__in=ids,
        completed_at__isnull=False,
    )
    if date_from:
        completions_qs = completions_qs.filter(completed_at__gte=date_from)
    if date_to:
        completions_qs = completions_qs.filter(completed_at__lte=date_to)
    completions = {
        row["enrollment__student_id"]: row["count"]
        for row in completions_qs.values("enrollment__student_id").annotate(count=Count("id"))
    }
    submissions_qs = AssessmentAttempt.objects.filter(
        assessment__course_offering=offering, student_id__in=ids,
        status="submitted", is_preview=False,
    )
    if date_from:
        submissions_qs = submissions_qs.filter(submitted_at__gte=date_from)
    if date_to:
        submissions_qs = submissions_qs.filter(submitted_at__lte=date_to)
    submissions = {
        row["student_id"]: row["count"]
        for row in submissions_qs.values("student_id").annotate(count=Count("id"))
    }

    headers = ["Student", "Platform last access", "Course last access",
               "Course accesses", "Content completed", "Assessment submissions",
               "Discussion posts", "Messages", "Total actions"]
    rows = []
    for r in base:
        total = (
            r["course_access_count"] + completions.get(r["student_id"], 0)
            + submissions.get(r["student_id"], 0)
            + r["discussion_post_count"] + r["message_count"]
        )
        rows.append([
            r["student_name"], _fmt_dt(r["platform_last_access_at"]),
            _fmt_dt(r["last_access_at"]), r["course_access_count"],
            completions.get(r["student_id"], 0), submissions.get(r["student_id"], 0),
            r["discussion_post_count"], r["message_count"], total,
        ])
    return headers, rows


def _student_overview(offering, date_from, date_to, student_id):
    if not student_id:
        raise ValueError("student_id is required for the Student Overview report.")
    rows = _rows(offering, date_from, date_to, student_id)
    if not rows:
        raise ValueError("Student is not actively enrolled in this offering.")
    r = rows[0]
    headers = ["Metric", "Value"]
    data = [
        ["Student", r["student_name"]],
        ["Email", r["email"] or "—"],
        ["Enrolled", _fmt_dt(r["enrolled_at"])],
        ["First course access", _fmt_dt(r["first_access_at"])],
        ["Last course access", _fmt_dt(r["last_access_at"])],
        ["Platform last access", _fmt_dt(r["platform_last_access_at"])],
        ["Last activity", _fmt_dt(r["last_activity_at"])],
        ["Days inactive", r["days_inactive"]],
        ["Course accesses", r["course_access_count"]],
        ["Messages", r["message_count"]],
        ["Discussion posts", r["discussion_post_count"]],
        ["Discussion forums used", r["discussion_thread_count"]],
        ["Missed due dates", r["missed_count"]],
        ["Grade %", r["grade_percent"] if r["grade_percent"] is not None else "—"],
        ["Grade letter", r["grade_letter"] or "—"],
        ["Alerts", "; ".join(a["label"] for a in r["alerts"]) or "None"],
    ]
    for item in r["missed"]:
        data.append([f"Missed: {item['title']}", f"Due {_fmt_dt(item['due_at'])}"])
    return headers, data


def _course_performance(offering, date_from, date_to, student_id):
    from academic.models import AssessmentComponent, ScoreEntry

    headers = ["Component", "Weight %", "Max score", "Due", "Graded", "Late",
               "Missing", "Pending", "Average %"]
    rows = []
    components = AssessmentComponent.objects.filter(
        course_offering=offering,
    ).order_by("order", "id")
    for component in components:
        entries = ScoreEntry.objects.filter(component=component)
        earned = entries.filter(status__in=["graded", "late"]).aggregate(
            avg=Avg("earned_score"))["avg"]
        average = (
            round(float(earned) / float(component.max_score) * 100, 2)
            if earned is not None and component.max_score else "—"
        )
        rows.append([
            component.name, float(component.weight), float(component.max_score),
            _fmt_dt(component.due_at.isoformat()) if component.due_at else "—",
            entries.filter(status="graded").count(),
            entries.filter(status="late").count(),
            entries.filter(status="missing").count(),
            entries.filter(status="pending").count(),
            average,
        ])
    return headers, rows


def _user_activity_in_forums(offering, date_from, date_to, student_id):
    from collaboration.models import Post

    qs = Post.objects.filter(
        conversation__course_offering=offering,
        conversation__kind__in=DISCUSSION_KINDS, is_deleted=False,
    )
    if student_id:
        qs = qs.filter(author_id=student_id)
    if date_from:
        qs = qs.filter(created_at__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__lte=date_to)
    grouped = (
        qs.values("author_id", "author__first_name", "author__last_name",
                  "author__email", "conversation__title")
        .annotate(posts=Count("id"),
                  replies=Count("id", filter=_is_reply()),
                  last_post=Max("created_at"))
        .order_by("author__last_name", "conversation__title")
    )
    headers = ["Student", "Forum", "Posts", "Replies", "Last post"]
    rows = [[
        f"{g['author__first_name']} {g['author__last_name']}".strip() or g["author__email"],
        g["conversation__title"], g["posts"], g["replies"],
        _fmt_dt(g["last_post"].isoformat()) if g["last_post"] else "—",
    ] for g in grouped]
    return headers, rows


def _is_reply():
    from django.db.models import Q

    return Q(parent__isnull=False)


_BUILDERS = {
    "course-activity-overview": _course_activity_overview,
    "overall-summary-user-activity": _overall_summary,
    "student-overview": _student_overview,
    "course-performance": _course_performance,
    "user-activity-in-forums": _user_activity_in_forums,
}


def build_report(slug, offering, *, date_from=None, date_to=None, student_id=None) -> dict:
    """Run one catalogue report. Raises KeyError/ValueError on bad input."""
    if slug not in _BUILDERS:
        raise KeyError(slug)
    headers, rows = _BUILDERS[slug](offering, date_from, date_to, student_id)
    meta = REPORT_BY_SLUG[slug]
    return {
        "slug": slug,
        "title": meta["title"],
        "description": meta["description"],
        "offering": {
            "id": offering.id,
            "course_code": offering.course.code if offering.course_id else "",
            "course_title": offering.course.title if offering.course_id else "",
            "section": offering.section,
        },
        "parameters": {
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
            "student_id": student_id,
        },
        "generated_at": timezone.now().isoformat(),
        "headers": headers,
        "rows": rows,
        "row_count": len(rows),
    }


def report_csv(report: dict) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([report["title"]])
    offering = report["offering"]
    writer.writerow([f"{offering['course_code']} {offering['course_title']} "
                     f"(section {offering['section']})"])
    writer.writerow([f"Generated {report['generated_at']}"])
    writer.writerow([])
    writer.writerow(report["headers"])
    writer.writerows(report["rows"])
    return buffer.getvalue().encode("utf-8-sig")


def report_pdf(report: dict) -> bytes:
    """Render a report dict as PDF via the shared reportlab helpers."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer,
    )

    from academic.services.education_record_pdf import (
        CONFIDENTIAL, MARGIN, MUTED, NAVY, PAGE_SIZE, STEEL,
        NumberedCanvas, _empty, _table,
    )

    title_style = ParagraphStyle(
        "report-title", fontName="Helvetica-Bold", fontSize=17, leading=21,
        textColor=NAVY, spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "report-subtitle", fontName="Helvetica", fontSize=10.5, leading=14,
        textColor=STEEL, spaceAfter=2,
    )
    generated_style = ParagraphStyle(
        "report-generated", fontName="Helvetica", fontSize=8.5, leading=11,
        textColor=MUTED, spaceAfter=10,
    )
    note_style = ParagraphStyle(
        "report-note", fontName="Helvetica-Oblique", fontSize=8.5, leading=11,
        textColor=MUTED, spaceBefore=10,
    )

    offering = report["offering"]
    story = [
        Paragraph(report["title"], title_style),
        Paragraph(
            f"{offering['course_code']} — {offering['course_title']} "
            f"(section {offering['section']})",
            subtitle_style,
        ),
        Paragraph(f"Generated {report['generated_at'].replace('T', ' ')[:16]}",
                  generated_style),
    ]
    if report["rows"]:
        # First column (names/metrics) gets double weight; the rest share
        # the remaining content width evenly.
        content_width = PAGE_SIZE[0] / inch - 2 * (MARGIN / inch)
        weights = [2.0] + [1.0] * (len(report["headers"]) - 1)
        unit = content_width / sum(weights)
        widths = [w * unit for w in weights]
        story.append(_table(report["headers"],
                            [[str(c) for c in row] for row in report["rows"]],
                            widths))
    else:
        story.append(_empty("No data for the selected parameters."))
    story += [Spacer(1, 6), Paragraph(CONFIDENTIAL, note_style)]

    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer, pagesize=PAGE_SIZE,
        leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=MARGIN, bottomMargin=0.85 * inch,
        title=report["title"], author="Aviatolms LMS",
        subject="Course report (FERPA protected)",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="main")
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame])])
    doc.build(story, canvasmaker=NumberedCanvas)
    return buffer.getvalue()
