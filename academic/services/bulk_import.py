"""
TG-2.3.3: Bulk Student Import

Parses CSV/Excel files, validates each row, reports errors with row numbers,
and imports all valid rows atomically (rollback on any failure).
"""

import csv
import io
import logging
from dataclasses import dataclass, field

from django.db import transaction

logger = logging.getLogger(__name__)


@dataclass
class ImportRow:
    """A single row from the import file."""

    row_number: int
    email: str
    first_name: str = ""
    last_name: str = ""
    staff_id: str = ""
    course_codes: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)


@dataclass
class ImportResult:
    """Result of a bulk import operation."""

    total_rows: int = 0
    success_count: int = 0
    error_count: int = 0
    errors: list[dict] = field(default_factory=list)
    created_user_ids: list[int] = field(default_factory=list)
    created_enrollment_ids: list[int] = field(default_factory=list)


class BulkStudentImporter:
    """
    Bulk student import with validation and rollback.

    Usage:
        importer = BulkStudentImporter()
        result = importer.import_from_csv(
            file_obj=request.FILES['file'],
            course_offering=offering,
            actor=request.user,
        )
    """

    REQUIRED_COLUMNS = {"email"}
    OPTIONAL_COLUMNS = {"first_name", "last_name", "staff_id", "course_codes"}
    ALL_COLUMNS = REQUIRED_COLUMNS | OPTIONAL_COLUMNS

    def import_from_csv(self, *, file_obj, course_offering, actor) -> ImportResult:
        """
        Parse CSV, validate, and import students atomically.

        Args:
            file_obj: Django UploadedFile from request.FILES.
            course_offering: CourseOffering to enroll students in.
            actor: CustomUser performing the import.

        Returns:
            ImportResult with success/error counts and IDs.
        """
        result = ImportResult()

        # Parse
        rows = self._parse_csv(file_obj)
        result.total_rows = len(rows)

        # Validate
        valid_rows, errors = self._validate_rows(rows)
        result.errors = errors
        result.error_count = len(errors)

        if errors:
            # Return errors without importing any rows
            return result

        # Import atomically
        with transaction.atomic():
            for row in valid_rows:
                try:
                    user, enrollment = self._import_row(row, course_offering, actor)
                    result.created_user_ids.append(user.id)
                    result.created_enrollment_ids.append(enrollment.id)
                    result.success_count += 1
                except Exception as exc:
                    result.errors.append(
                        {
                            "row": row.row_number,
                            "email": row.email,
                            "error": str(exc),
                        }
                    )
                    result.error_count += 1
                    # Rollback entire import on any failure
                    raise

        logger.info(
            "Bulk import complete: %d succeeded, %d errors",
            result.success_count,
            result.error_count,
        )
        return result

    def _parse_csv(self, file_obj) -> list[ImportRow]:
        """Parse CSV file into ImportRow objects."""
        # Handle both bytes and text
        if isinstance(file_obj.read(0), bytes):
            file_obj.seek(0)
            content = file_obj.read().decode("utf-8-sig")
            file_obj.seek(0)
        else:
            file_obj.seek(0)
            content = file_obj.read()
            file_obj.seek(0)

        reader = csv.DictReader(io.StringIO(content))
        rows = []
        for i, raw_row in enumerate(reader, start=2):  # 1-indexed, header=1
            # Check for unknown columns
            unknown = set(raw_row.keys()) - self.ALL_COLUMNS
            if unknown:
                logger.warning("Row %d has unknown columns: %s", i, unknown)

            course_codes = []
            if raw_row.get("course_codes", "").strip():
                course_codes = [c.strip() for c in raw_row["course_codes"].split(";") if c.strip()]

            rows.append(
                ImportRow(
                    row_number=i,
                    email=raw_row.get("email", "").strip(),
                    first_name=raw_row.get("first_name", "").strip(),
                    last_name=raw_row.get("last_name", "").strip(),
                    staff_id=raw_row.get("staff_id", "").strip(),
                    course_codes=course_codes,
                    raw=dict(raw_row),
                )
            )
        return rows

    def _validate_rows(self, rows: list[ImportRow]) -> tuple[list[ImportRow], list[dict]]:
        """Validate all rows, returning (valid_rows, errors)."""
        errors = []
        valid = []

        seen_emails = set()

        for row in rows:
            row_errors = []

            # Required: email
            if not row.email:
                row_errors.append("Email is required.")
            elif "@" not in row.email:
                row_errors.append(f"Invalid email: {row.email}.")
            elif row.email in seen_emails:
                row_errors.append(f"Duplicate email in import: {row.email}.")
            else:
                seen_emails.add(row.email)

            if row_errors:
                errors.append(
                    {
                        "row": row.row_number,
                        "email": row.email or "(empty)",
                        "errors": row_errors,
                    }
                )
            else:
                valid.append(row)

        return valid, errors

    def _import_row(self, row: ImportRow, course_offering, actor):
        """Import a single valid row — create user + enrollment."""
        from accounts.models import CustomUser

        user, created = CustomUser.objects.get_or_create(
            email=row.email,
            defaults={
                "first_name": row.first_name,
                "last_name": row.last_name,
                "staff_id": row.staff_id or f"IMPORT-{row.row_number}",
                "role": "student",
                "is_active": True,
            },
        )
        if created:
            user.set_password(CustomUser.objects.make_random_password())

        from academic.models.enrollment import Enrollment

        enrollment = Enrollment.objects.create(
            student=user,
            course_offering=course_offering,
            status="active",
            enrollment_source="bulk_import",
        )
        return user, enrollment
