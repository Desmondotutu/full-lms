from __future__ import annotations

"""
Blackboard data-migration / ETL importer (T-CUT-01, D2).

Imports courses + content, users + enrolments, grades + submission history as
normalized records, with validation and a reconciliation report. Idempotent:
re-importing the same payload creates no duplicates (Student ID is the
cross-system key).

"Import vs start clean" is a caller-level decision (settings /
D2_MIGRATION_MODE): the importer itself is always additive and never deletes.
"""


def get_migration_mode() -> str:
    """Get the migration mode setting (D1/D2 decision)."""
    try:
        from core_platform.models import get_setting

        setting = get_setting("migration_mode", {"mode": "start_fresh"})
        return setting.get("mode", "start_fresh")
    except Exception:
        return "start_fresh"


def should_import_historical_data() -> bool:
    """Check if historical data import is enabled (D2 decision)."""
    return get_migration_mode() == "import_historical"


import logging
from collections import defaultdict

from django.db import transaction

from academic.models import (
    AssessmentComponent,
    Course,
    CourseOffering,
    Enrollment,
    GradeRecord,
    ScoreEntry,
)

logger = logging.getLogger(__name__)


class MigrationReport:
    def __init__(self):
        self.counts = defaultdict(int)
        self.skipped_duplicates = defaultdict(int)
        self.errors = []

    def add(self, kind, n=1):
        self.counts[kind] += n

    def duplicate(self, kind):
        self.skipped_duplicates[kind] += 1

    def error(self, kind, message):
        self.errors.append({"kind": kind, "message": message})

    def to_dict(self):
        return {
            "imported": dict(self.counts),
            "skipped_duplicates": dict(self.skipped_duplicates),
            "errors": self.errors,
            "summary": {
                "total_imported": sum(self.counts.values()),
                "total_duplicates": sum(self.skipped_duplicates.values()),
                "total_errors": len(self.errors),
            },
        }


class MigrationImportService:
    """Validate and apply a normalized migration payload idempotently."""

    def __init__(self, *, student_id_field="student_id"):
        self.student_id_field = student_id_field

    @transaction.atomic
    def import_all(self, payload: dict) -> dict:
        report = MigrationReport()
        self.import_courses(payload.get("courses", []), report)
        self.import_offerings(payload.get("offerings", []), report)
        self.import_users(payload.get("users", []), report)
        self.import_enrollments(payload.get("enrollments", []), report)
        self.import_scores(payload.get("scores", []), report)
        self.import_grade_records(payload.get("grade_records", []), report)
        return report.to_dict()

    # ── Courses ──────────────────────────────────────────────────────────────

    def import_courses(self, rows, report):
        for row in rows:
            code = row.get("code")
            if not code:
                report.error("courses", "Missing code")
                continue
            obj, created = Course.objects.get_or_create(
                code=code,
                defaults={
                    "title": row.get("title", code),
                    "description": row.get("description", ""),
                    "credits": row.get("credits", 3),
                    "level": row.get("level", "undergraduate"),
                },
            )
            report.add("courses") if created else report.duplicate("courses")

    # ── Offerings ────────────────────────────────────────────────────────────

    def import_offerings(self, rows, report):
        for row in rows:
            code = row.get("course_code")
            section = row.get("section", "01")
            row.get("term_code", "")
            course = Course.objects.filter(code=code).first()
            if course is None:
                report.error("offerings", f"Unknown course {code}")
                continue
            obj, created = CourseOffering.objects.get_or_create(
                course=course,
                section=section,
                defaults={"status": row.get("status", "open")},
            )
            # NOTE: term linking requires a Term; omitted here for bounded scope.
            report.add("offerings") if created else report.duplicate("offerings")

    # ── Users ────────────────────────────────────────────────────────────────

    def import_users(self, rows, report):
        from accounts.models import CustomUser

        for row in rows:
            email = row.get("email")
            if not email:
                report.error("users", "Missing email")
                continue
            obj, created = CustomUser.objects.get_or_create(
                email=email,
                defaults={
                    "first_name": row.get("first_name", ""),
                    "last_name": row.get("last_name", ""),
                    "role": row.get("role", "student"),
                    "staff_id": row.get("student_id") or row.get("staff_id", ""),
                    "is_active": True,
                },
            )
            report.add("users") if created else report.duplicate("users")

    # ── Enrollments ──────────────────────────────────────────────────────────

    def import_enrollments(self, rows, report):
        from accounts.models import CustomUser

        for row in rows:
            student_id = row.get(self.student_id_field)
            code = row.get("course_code")
            # Match by staff_id (Student ID is the cross-system key) or email.
            email = row.get("email")
            student = None
            if email:
                student = CustomUser.objects.filter(email=email).first()
            if student is None and student_id:
                student = CustomUser.objects.filter(staff_id=student_id).first()
            if student is None:
                report.error("enrollments", f"Unknown student {student_id or email}")
                continue
            offering = CourseOffering.objects.filter(
                course__code=code, section=row.get("section", "01")
            ).first()
            if offering is None:
                report.error("enrollments", f"Unknown offering {code}")
                continue
            obj, created = Enrollment.objects.get_or_create(
                student=student,
                course_offering=offering,
                defaults={"status": "active", "enrollment_source": "migration"},
            )
            report.add("enrollments") if created else report.duplicate("enrollments")

    # ── Scores / grade records ───────────────────────────────────────────────

    def import_scores(self, rows, report):
        from accounts.models import CustomUser

        for row in rows:
            student = (
                CustomUser.objects.filter(staff_id=row.get(self.student_id_field)).first()
                or CustomUser.objects.filter(email=row.get("email")).first()
            )
            if student is None:
                report.error("scores", "Unknown student")
                continue
            component = AssessmentComponent.objects.filter(
                name=row.get("component_name"),
                course_offering__course__code=row.get("course_code"),
            ).first()
            if component is None:
                report.error("scores", f"Unknown component {row.get('component_name')}")
                continue
            from decimal import Decimal

            _obj, created = ScoreEntry.objects.get_or_create(
                student=student,
                component=component,
                defaults={
                    "earned_score": Decimal(str(row.get("earned_score", 0))),
                    "status": row.get("status", "graded"),
                    "notes": row.get("notes", ""),
                },
            )
            report.add("scores") if created else report.duplicate("scores")

    def import_grade_records(self, rows, report):
        from accounts.models import CustomUser

        for row in rows:
            student = CustomUser.objects.filter(staff_id=row.get(self.student_id_field)).first()
            if student is None:
                report.error("grade_records", "Unknown student")
                continue
            offering = CourseOffering.objects.filter(
                course__code=row.get("course_code"), section=row.get("section", "01")
            ).first()
            if offering is None:
                report.error("grade_records", "Unknown offering")
                continue
            from decimal import Decimal

            obj, created = GradeRecord.objects.get_or_create(
                student=student,
                course_offering=offering,
                total_score=Decimal(str(row.get("total_score", 0))),
                letter_grade=row.get("letter_grade", ""),
                state="published",
                defaults={"state": "published"},
            )
            report.add("grade_records") if created else report.duplicate("grade_records")
