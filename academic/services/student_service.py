"""
TG-2.5: Student Experience Service.

Aggregated dashboard data, PDF transcript generation, CSV grade export,
and student-facing API endpoints.
"""
from __future__ import annotations

import csv
import io
from decimal import Decimal
from typing import Optional

from django.db.models import Q, Sum, Count
from django.utils import timezone

from academic.models import (
    Enrollment, GradeRecord, CourseOffering,
    AssessmentComponent, ScoreEntry, Term, AcademicSession,
)


class StudentDashboardService:
    """Aggregates data for the student dashboard."""

    @staticmethod
    def get_dashboard(student) -> dict:
        """Return the student's dashboard summary."""
        now = timezone.now()

        active_enrollments = Enrollment.objects.filter(
            student=student, status="active",
        ).select_related(
            "course_offering__course", "course_offering__term",
        ).order_by("course_offering__term__start_date")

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
            student=student, state__in=["published", "corrected"],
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
                    # The student dashboard's CourseMapPanel keys its
                    # /course-map/ request on the course id; without it the
                    # panel received undefined, never fetched, and always
                    # rendered "Course map unavailable."
                    "course_id": e.course_offering.course_id,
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
        enrollments = Enrollment.objects.filter(
            student=student,
        ).select_related(
            "course_offering__course", "course_offering__term",
        ).order_by("course_offering__term__start_date")

        grade_records = {
            g.course_offering_id: g
            for g in GradeRecord.objects.filter(
                student=student,
                state__in=["published", "corrected"],
            ).select_related("course_offering__course").order_by("-version")
        }

        # Deduplicate: highest version per course_offering
        seen = set()
        grades = []
        for g in grade_records.values():
            if g.course_offering_id not in seen:
                seen.add(g.course_offering_id)
                grades.append(g)

        gpa = _calculate_gpa(grades)

        return _render_transcript_pdf(
            student=student,
            enrollments=enrollments,
            grades=grades,
            gpa=gpa,
            institution=institution,
        )

    @staticmethod
    def generate_csv(student) -> io.StringIO:
        """Generate a CSV export of a student's grades."""
        buffer = io.StringIO()
        writer = csv.writer(buffer)

        grade_records = GradeRecord.objects.filter(
            student=student,
            state__in=["published", "corrected"],
        ).select_related(
            "course_offering__course", "course_offering__term",
        ).order_by("-published_at")

        writer.writerow([
            "Course Code", "Course Title", "Term", "Score (%)",
            "Letter Grade", "State", "Published At",
        ])

        for g in grade_records:
            writer.writerow([
                g.course_offering.course.code,
                g.course_offering.course.title,
                g.course_offering.term.name,
                str(g.total_score),
                g.letter_grade,
                g.state,
                str(g.published_at) if g.published_at else "",
            ])

        return buffer


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _render_transcript_pdf(
    *, student, enrollments, grades, gpa, institution=None,
) -> bytes:
    """Render the transcript as a PDF using reportlab (pure Python)."""
    from html import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import (
        Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )
    from core_platform.pdf_fonts import register_pdf_fonts

    font_regular, font_bold = register_pdf_fonts()
    inst_name = institution.name if institution else "AviatoLMS"
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=letter,
        leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36,
    )
    styles = getSampleStyleSheet()
    for style in styles.byName.values():
        style.fontName = font_regular
    styles["Title"].fontName = font_bold
    styles["Heading2"].fontName = font_bold
    story = []
    story.append(Paragraph(escape(str(inst_name)), styles["Title"]))
    story.append(Paragraph("Official Transcript", styles["Heading2"]))
    story.append(Paragraph(f"Student: {escape(str(student.get_full_name()))}", styles["Normal"]))
    story.append(Paragraph(f"Email: {escape(str(student.email))}", styles["Normal"]))
    story.append(Paragraph(f"GPA: {gpa or 'N/A'}", styles["Normal"]))
    story.append(Paragraph(f"Courses Completed: {len(grades)}", styles["Normal"]))
    story.append(Spacer(1, 12))

    data = [["Code", "Title", "Term", "Credits", "Score", "Grade"]]
    for g in grades:
        data.append([
            str(g.course_offering.course.code),
            str(g.course_offering.course.title),
            str(g.course_offering.term.name),
            str(g.course_offering.course.credits),
            f"{g.total_score}%",
            str(g.letter_grade),
        ])
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, -1), font_regular),
        ("FONTNAME", (0, 0), (-1, 0), font_bold),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(table)
    doc.build(story)
    return buffer.getvalue()


def _calculate_gpa(grades) -> Optional[str]:
    """Calculate GPA from published GradeRecords. Returns 'N/A' if none."""
    letter_to_gp = {
        "A": Decimal("4.00"), "A-": Decimal("3.67"),
        "B+": Decimal("3.33"), "B": Decimal("3.00"), "B-": Decimal("2.67"),
        "C+": Decimal("2.33"), "C": Decimal("2.00"), "C-": Decimal("1.67"),
        "D+": Decimal("1.33"), "D": Decimal("1.00"), "F": Decimal("0.00"),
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
            deadlines.append({
                "type": "drop_deadline",
                "course_code": offering.course.code,
                "date": str(term.drop_deadline),
                "label": f"Drop deadline for {offering.course.code}",
            })
        if term.add_deadline and term.add_deadline >= now:
            deadlines.append({
                "type": "add_deadline",
                "course_code": offering.course.code,
                "date": str(term.add_deadline),
                "label": f"Add deadline for {offering.course.code}",
            })
        if term.grade_submission_deadline and term.grade_submission_deadline >= now:
            deadlines.append({
                "type": "grade_submission",
                "course_code": offering.course.code,
                "date": str(term.grade_submission_deadline),
                "label": f"Grade submission deadline for {offering.course.code}",
            })
    deadlines.sort(key=lambda d: d["date"])
    return deadlines
