"""
TG-2.5: Student Experience Service.

Aggregated dashboard data, PDF transcript generation, CSV grade export,
and student-facing API endpoints.
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal

from django.utils import timezone

from academic.models import (
    Enrollment,
    GradeRecord,
    Term,
)


class StudentDashboardService:
    """Aggregates data for the student dashboard."""

    @staticmethod
    def get_dashboard(student) -> dict:
        """Return the student's dashboard summary."""
        now = timezone.now()

        active_enrollments = (
            Enrollment.objects.filter(
                student=student,
                status="active",
            )
            .select_related(
                "course_offering__course",
                "course_offering__term",
            )
            .order_by("course_offering__term__start_date")
        )

        # Current term
        current_term = (
            Term.objects.filter(
                start_date__lte=now.date(),
                end_date__gte=now.date(),
                course_offerings__enrollments__student=student,
                course_offerings__enrollments__status="active",
            )
            .distinct()
            .first()
        )

        # Grades summary
        published_grades = GradeRecord.objects.filter(
            student=student,
            state__in=["published", "corrected"],
        ).select_related("course_offering__course")

        # GPA calculation (simplified — uses a 4.0 scale if letter grades map)
        gpa = _calculate_gpa(published_grades)

        # Upcoming deadlines
        upcoming_deadlines = _get_upcoming_deadlines(active_enrollments)

        return {
            "student_name": student.get_full_name(),
            "student_email": student.email,
            "current_term": {
                "name": current_term.name if current_term else None,
                "code": current_term.code if current_term else None,
                "start_date": str(current_term.start_date) if current_term else None,
                "end_date": str(current_term.end_date) if current_term else None,
            },
            "active_courses": [
                {
                    "enrollment_id": e.id,
                    "course_code": e.course_offering.course.code,
                    "course_title": e.course_offering.course.title,
                    "section": e.course_offering.section,
                    "credits": e.course_offering.course.credits,
                    "term": e.course_offering.term.name,
                    "status": e.status,
                    "enrolled_at": str(e.enrolled_at),
                }
                for e in active_enrollments
            ],
            "grades_summary": {
                "total_courses_completed": published_grades.count(),
                "gpa": gpa,
                "grades": [
                    {
                        "course_code": g.course_offering.course.code,
                        "course_title": g.course_offering.course.title,
                        "total_score": str(g.total_score),
                        "letter_grade": g.letter_grade,
                        "state": g.state,
                        "published_at": str(g.published_at) if g.published_at else None,
                    }
                    for g in published_grades
                ],
            },
            "upcoming_deadlines": upcoming_deadlines,
        }


class TranscriptService:
    """Generate student transcripts as PDF."""

    @staticmethod
    def generate_pdf(student, institution=None) -> bytes:
        """Generate a PDF transcript for a student."""
        from weasyprint import HTML

        enrollments = (
            Enrollment.objects.filter(
                student=student,
            )
            .select_related(
                "course_offering__course",
                "course_offering__term",
            )
            .order_by("course_offering__term__start_date")
        )

        grade_records = {
            g.course_offering_id: g
            for g in GradeRecord.objects.filter(
                student=student,
                state__in=["published", "corrected"],
            )
            .select_related("course_offering__course")
            .order_by("-version")
        }

        # Deduplicate: highest version per course_offering
        seen = set()
        grades = []
        for g in grade_records.values():
            if g.course_offering_id not in seen:
                seen.add(g.course_offering_id)
                grades.append(g)

        gpa = _calculate_gpa(grades)

        html = _render_transcript_html(
            student=student,
            enrollments=enrollments,
            grades=grades,
            gpa=gpa,
            institution=institution,
        )

        return HTML(string=html).write_pdf()

    @staticmethod
    def generate_csv(student) -> io.StringIO:
        """Generate a CSV export of a student's grades."""
        buffer = io.StringIO()
        writer = csv.writer(buffer)

        grade_records = (
            GradeRecord.objects.filter(
                student=student,
                state__in=["published", "corrected"],
            )
            .select_related(
                "course_offering__course",
                "course_offering__term",
            )
            .order_by("-published_at")
        )

        writer.writerow(
            [
                "Course Code",
                "Course Title",
                "Term",
                "Score (%)",
                "Letter Grade",
                "State",
                "Published At",
            ]
        )

        for g in grade_records:
            writer.writerow(
                [
                    g.course_offering.course.code,
                    g.course_offering.course.title,
                    g.course_offering.term.name,
                    str(g.total_score),
                    g.letter_grade,
                    g.state,
                    str(g.published_at) if g.published_at else "",
                ]
            )

        return buffer


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _calculate_gpa(grades) -> str | None:
    """Calculate GPA from published GradeRecords. Returns 'N/A' if none."""
    letter_to_gp = {
        "A": Decimal("4.00"),
        "A-": Decimal("3.67"),
        "B+": Decimal("3.33"),
        "B": Decimal("3.00"),
        "B-": Decimal("2.67"),
        "C+": Decimal("2.33"),
        "C": Decimal("2.00"),
        "C-": Decimal("1.67"),
        "D+": Decimal("1.33"),
        "D": Decimal("1.00"),
        "F": Decimal("0.00"),
    }
    total_gp = Decimal("0")
    count = 0
    for g in grades:
        gp = letter_to_gp.get(g.letter_grade)
        if gp is not None:
            total_gp += gp
            count += 1
    if count == 0:
        return None
    gpa = total_gp / count
    return str(gpa.quantize(Decimal("0.01")))


def _get_upcoming_deadlines(enrollments) -> list[dict]:
    """Extract upcoming deadlines from enrolled course offerings."""
    deadlines = []
    for e in enrollments:
        offering = e.course_offering
        term = offering.term
        now = timezone.now().date()
        if term.drop_deadline and term.drop_deadline >= now:
            deadlines.append(
                {
                    "type": "drop_deadline",
                    "course_code": offering.course.code,
                    "date": str(term.drop_deadline),
                    "label": f"Drop deadline for {offering.course.code}",
                }
            )
        if term.add_deadline and term.add_deadline >= now:
            deadlines.append(
                {
                    "type": "add_deadline",
                    "course_code": offering.course.code,
                    "date": str(term.add_deadline),
                    "label": f"Add deadline for {offering.course.code}",
                }
            )
        if term.grade_submission_deadline and term.grade_submission_deadline >= now:
            deadlines.append(
                {
                    "type": "grade_submission",
                    "course_code": offering.course.code,
                    "date": str(term.grade_submission_deadline),
                    "label": f"Grade submission deadline for {offering.course.code}",
                }
            )
    deadlines.sort(key=lambda d: d["date"])
    return deadlines


def _render_transcript_html(
    *,
    student,
    enrollments,
    grades,
    gpa,
    institution=None,
) -> str:
    """Render the transcript as HTML for WeasyPrint."""
    inst_name = institution.name if institution else "AviatoLMS"

    rows = ""
    for g in grades:
        rows += f"""
        <tr>
            <td>{g.course_offering.course.code}</td>
            <td>{g.course_offering.course.title}</td>
            <td>{g.course_offering.term.name}</td>
            <td>{g.course_offering.course.credits}</td>
            <td>{g.total_score}%</td>
            <td><strong>{g.letter_grade}</strong></td>
        </tr>"""

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            @page {{ size: A4; margin: 2cm; }}
            body {{ font-family: system-ui, sans-serif; font-size: 11pt; color: #1a1a1a; }}
            h1 {{ font-size: 18pt; margin-bottom: 4pt; }}
            .subtitle {{ color: #666; font-size: 10pt; margin-bottom: 20pt; }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 16pt; }}
            th, td {{ padding: 8pt 10pt; text-align: left; border-bottom: 1px solid #e5e5e5; }}
            th {{ background: #f5f5f5; font-size: 9pt; text-transform: uppercase; color: #666; }}
            .summary {{ margin-top: 20pt; padding: 12pt; background: #f9fafb; border-radius: 4pt; }}
        </style>
    </head>
    <body>
        <h1>{inst_name}</h1>
        <div class="subtitle">
            Official Transcript<br>
            Student: {student.get_full_name()}<br>
            Email: {student.email}<br>
            Generated: {timezone.now().strftime("%B %d, %Y")}
        </div>

        <div class="summary">
            <strong>GPA:</strong> {gpa or "N/A"} &nbsp;&nbsp;
            <strong>Courses Completed:</strong> {len(grades)}
        </div>

        <table>
            <thead>
                <tr>
                    <th>Code</th><th>Title</th><th>Term</th><th>Credits</th>
                    <th>Score</th><th>Grade</th>
                </tr>
            </thead>
            <tbody>
                {rows}
            </tbody>
        </table>
    </body>
    </html>
    """
