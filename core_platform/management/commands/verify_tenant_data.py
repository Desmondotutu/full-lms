"""
TG-4.5: Verify tenant data integrity post-migration.

Usage:
    python manage.py verify_tenant_data <schema_name>
    python manage.py verify_tenant_data <schema_name> --json

Runs read-only integrity checks against a tenant schema:
  1. Row counts for all tenant tables.
  2. Orphaned FK detection for common FK patterns.
  3. Sequence integrity (sequence values >= max IDs).
  4. Default/expected data presence checks.

Exit code 0 if all checks pass, 1 if any check fails.
All output is printed to stdout (text mode) or as JSON (--json).
"""
from __future__ import annotations

import json
import logging
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("core_platform.audit")

# PostgreSQL unquoted identifier: letters, digits, underscore, max 63 chars
_SCHEMA_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")

# Tables that are safe to skip (system/internal or shared across schemas)
_EXCLUDED_TABLES = {
    "auth_group",
    "auth_group_permissions",
    "auth_permission",
    "django_admin_log",
    "django_content_type",
    "django_migrations",
    "django_session",
    "django_tenants_tenant",
    "django_tenants_domain",
    "onboarding_onboardinglog",
}

# FK patterns to check for orphans: (table, column, parent_table, parent_column)
# These cover the main application FK relationships across tenant schemas.
_FK_CHECKS: List[Tuple[str, str, str, str]] = [
    # accounts
    ("accounts_profile", "user_id", "accounts_customuser", "id"),
    # academic — institution
    ("academic_department", "institution_id", "academic_institution", "id"),
    ("academic_program", "institution_id", "academic_institution", "id"),
    ("academic_program", "department_id", "academic_department", "id"),
    ("academic_academicsession", "institution_id", "academic_institution", "id"),
    ("academic_term", "session_id", "academic_academicsession", "id"),
    ("academic_gradingscale", "institution_id", "academic_institution", "id"),
    ("academic_gradepoint", "grading_scale_id", "academic_gradingscale", "id"),
    # academic — courses
    ("academic_course", "institution_id", "academic_institution", "id"),
    ("academic_course", "department_id", "academic_department", "id"),
    ("academic_course", "grading_scale_id", "academic_gradingscale", "id"),
    ("academic_courseoffering", "course_id", "academic_course", "id"),
    ("academic_courseoffering", "term_id", "academic_term", "id"),
    ("academic_courseoffering", "instructor_id", "accounts_customuser", "id"),
    ("academic_coursemodule", "course_id", "academic_course", "id"),
    ("academic_contentitem", "module_id", "academic_coursemodule", "id"),
    ("academic_courseversion", "course_id", "academic_course", "id"),
    # academic — enrollment
    ("academic_enrollment", "student_id", "accounts_customuser", "id"),
    ("academic_enrollment", "course_offering_id", "academic_courseoffering", "id"),
    ("academic_enrollmentaudit", "enrollment_id", "academic_enrollment", "id"),
    ("academic_adddroprequest", "student_id", "accounts_customuser", "id"),
    ("academic_adddroprequest", "course_offering_id", "academic_courseoffering", "id"),
    # academic — gradebook
    ("academic_assessmentcomponent", "course_offering_id", "academic_courseoffering", "id"),
    ("academic_scoreentry", "student_id", "accounts_customuser", "id"),
    ("academic_scoreentry", "component_id", "academic_assessmentcomponent", "id"),
    ("academic_grade_record", "student_id", "accounts_customuser", "id"),
    ("academic_grade_record", "course_offering_id", "academic_courseoffering", "id"),
    # academic — announcements / calendar
    ("academic_announcement", "author_id", "accounts_customuser", "id"),
    ("academic_calendarevent", "created_by_id", "accounts_customuser", "id"),
    # communications
    ("in_app_notifications", "recipient_id", "accounts_customuser", "id"),
    ("tenant_files", "uploaded_by_id", "accounts_customuser", "id"),
    ("audit_events", "actor_id", "accounts_customuser", "id"),
    # language
    ("language_languagetest", "course_offering_id", "academic_courseoffering", "id"),
    # assessment
    ("assessment_question", "category_id", "assessment_questioncategory", "id"),
    ("assessment_questionversion", "question_id", "assessment_question", "id"),
    ("assessment_questionmedia", "question_id", "assessment_question", "id"),
    ("assessment_assessmentsection", "assessment_id", "assessment_assessment", "id"),
    ("assessment_assessmentsectionquestion", "section_id", "assessment_assessmentsection", "id"),
    ("assessment_assessmentsectionquestion", "question_id", "assessment_question", "id"),
    ("assessment_assessmentaccommodation", "assessment_id", "assessment_assessment", "id"),
    ("assessment_assessmentaccommodation", "user_id", "accounts_customuser", "id"),
    ("assessment_assessmentattempt", "assessment_id", "assessment_assessment", "id"),
    ("assessment_assessmentattempt", "user_id", "accounts_customuser", "id"),
    ("assessment_attemptanswer", "attempt_id", "assessment_assessmentattempt", "id"),
    ("assessment_attemptanswer", "question_id", "assessment_question", "id"),
    ("assessment_attemptsnapshot", "attempt_id", "assessment_assessmentattempt", "id"),
    ("assessment_attemptautosave", "attempt_id", "assessment_assessmentattempt", "id"),
    ("assessment_attemptautosave", "question_id", "assessment_question", "id"),
    ("assessment_submissionreceipt", "attempt_id", "assessment_assessmentattempt", "id"),
    ("assessment_objectiveanswerkey", "question_id", "assessment_question", "id"),
    ("assessment_rubric", "assessment_id", "assessment_assessment", "id"),
    ("assessment_rubriccriterion", "rubric_id", "assessment_rubric", "id"),
    ("assessment_manualmarking", "attempt_answer_id", "assessment_attemptanswer", "id"),
    ("assessment_manualmarking", "scored_by_id", "accounts_customuser", "id"),
    ("assessment_manualmarkingqueue", "attempt_answer_id", "assessment_attemptanswer", "id"),
    ("assessment_moderationaction", "manual_marking_id", "assessment_manualmarking", "id"),
    ("assessment_moderationaction", "moderated_by_id", "accounts_customuser", "id"),
    ("assessment_gradeappeal", "manual_marking_id", "assessment_manualmarking", "id"),
    ("assessment_gradeappeal", "student_id", "accounts_customuser", "id"),
    # ai
    ("ai_aioutput", "assessment_attempt_id", "assessment_assessmentattempt", "id"),
]

# Tables expected to have at least one row in a provisioned tenant
# that has been seeded: (table, label)
_DEFAULT_DATA_CHECKS: List[Tuple[str, str]] = [
    ("accounts_customuser", "at least one user"),
    ("academic_institution", "institution record"),
]


def _validate_schema_name(schema_name: str) -> None:
    """Raise CommandError if schema_name is not a valid PostgreSQL identifier."""
    if not _SCHEMA_NAME_RE.match(schema_name):
        raise CommandError(
            f"Invalid schema name: {schema_name!r}. "
            f"Must match: letters, digits, underscore, 1-63 chars, start with letter/underscore."
        )


def _get_schema_tables(schema_name: str) -> List[str]:
    """Return all user table names in the given schema, excluding system tables."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = %s AND table_type = 'BASE TABLE' "
            "ORDER BY table_name",
            [schema_name],
        )
        return [row[0] for row in cursor.fetchall()]


def _table_row_count(schema_name: str, table_name: str) -> Optional[int]:
    """Return the approximate or exact row count for a table."""
    with connection.cursor() as cursor:
        try:
            cursor.execute(
                "SELECT COUNT(*) FROM %s.%s",
                [schema_name, table_name],
            )
            return cursor.fetchone()[0]
        except Exception as exc:
            return None


def _check_fk_orphans(
    schema_name: str,
    table: str,
    column: str,
    parent_table: str,
    parent_column: str,
) -> Optional[int]:
    """
    Return count of orphaned rows (FK pointing to non-existent parent), or None on error.
    """
    with connection.cursor() as cursor:
        try:
            cursor.execute(
                f"SELECT COUNT(*) FROM {schema_name}.{table} child "
                f"LEFT JOIN {schema_name}.{parent_table} parent "
                f"ON child.{column} = parent.{parent_column} "
                f"WHERE child.{column} IS NOT NULL AND parent.{parent_column} IS NULL",
            )
            return cursor.fetchone()[0]
        except Exception:
            return None


def _get_sequence_info(schema_name: str) -> Dict[str, Dict[str, Any]]:
    """
    Return a dict mapping sequence full name to {last_value, is_called}.
    Only includes sequences belonging to this schema.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT sequencename, last_value, is_called "
            "FROM pg_catalog.pg_sequences "
            "WHERE schemaname = %s",
            [schema_name],
        )
        seqs = {}
        for row in cursor.fetchall():
            seqs[row[0]] = {"last_value": row[1], "is_called": row[2]}
        return seqs


def _get_max_id(schema_name: str, table_name: str) -> Optional[int]:
    """Return the maximum id value for a table, or None."""
    with connection.cursor() as cursor:
        try:
            cursor.execute(
                f"SELECT COALESCE(MAX(id), 0) FROM {schema_name}.{table_name}",
            )
            return cursor.fetchone()[0]
        except Exception:
            return None


def _get_max_table_id(schema_name: str, table_name: str, column: str) -> Optional[int]:
    """Return the maximum value of a specific column, or None."""
    with connection.cursor() as cursor:
        try:
            cursor.execute(
                f"SELECT COALESCE(MAX({column}), 0) FROM {schema_name}.{table_name}",
            )
            return cursor.fetchone()[0]
        except Exception:
            return None


def _expected_sequence_name(table_name: str, column: str = "id") -> str:
    """Derive the expected sequence name from table + column (Django convention)."""
    return f"{table_name}_{column}_seq"


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "schema_name",
            help="Tenant schema name to verify (e.g. 'school_alpha').",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            default=False,
            help="Output results as JSON instead of text.",
        )

    def handle(self, **options):
        schema_name: str = options["schema_name"]
        json_out: bool = options["json"]

        # --- Validation -----------------------------------------------------------
        _validate_schema_name(schema_name)

        results: Dict[str, Any] = {
            "schema_name": schema_name,
            "passed": True,
            "table_row_counts": {},
            "orphaned_fks": [],
            "sequence_issues": [],
            "default_data": [],
        }

        # --- Check 0: Table discovery ---------------------------------------------
        tables = _get_schema_tables(schema_name)

        if not tables:
            msg = f"No tables found in schema '{schema_name}'. Check that the schema exists."
            if json_out:
                results["passed"] = False
                results["error"] = msg
                self.stdout.write(json.dumps(results, indent=2, default=str))
            else:
                self.stderr.write(self.style.ERROR(msg))
            sys.exit(1)

        if not json_out:
            self.stdout.write(f"Schema: {schema_name}")
            self.stdout.write(f"Tables found: {len(tables)}")
            self.stdout.write("=" * 72)

        # --- Check 1: Row counts --------------------------------------------------
        if not json_out:
            self.stdout.write("\n[1] TABLE ROW COUNTS")
            self.stdout.write("-" * 40)

        for table_name in sorted(tables):
            if table_name in _EXCLUDED_TABLES:
                continue
            count = _table_row_count(schema_name, table_name)
            results["table_row_counts"][table_name] = count if count is not None else "ERROR"
            if not json_out:
                mark = "OK" if count is not None else "ERR"
                display = str(count) if count is not None else "query failed"
                self.stdout.write(f"  [{mark}] {schema_name}.{table_name:50s} {display:>8} rows")

        # --- Check 2: Orphaned FK checks ------------------------------------------
        if not json_out:
            self.stdout.write("\n[2] FOREIGN KEY INTEGRITY")
            self.stdout.write("-" * 40)

        # Build set of tables that exist in this schema
        table_set = set(tables)

        for child_table, fk_col, parent_table, parent_col in _FK_CHECKS:
            if child_table not in table_set or parent_table not in table_set:
                continue  # skip if either table doesn't exist in this schema

            orphan_count = _check_fk_orphans(schema_name, child_table, fk_col, parent_table, parent_col)
            if orphan_count is None:
                issue = {
                    "check": f"{child_table}.{fk_col} -> {parent_table}.{parent_col}",
                    "status": "ERROR",
                    "message": "Query failed",
                }
                results["orphaned_fks"].append(issue)
                results["passed"] = False
                if not json_out:
                    self.stdout.write(
                        self.style.ERROR(
                            f"  ERR  {child_table}.{fk_col} -> {parent_table}.{parent_col}"
                        )
                    )
            elif orphan_count > 0:
                issue = {
                    "check": f"{child_table}.{fk_col} -> {parent_table}.{parent_col}",
                    "status": "FAIL",
                    "orphans": orphan_count,
                }
                results["orphaned_fks"].append(issue)
                results["passed"] = False
                if not json_out:
                    self.stdout.write(
                        self.style.ERROR(
                            f"  FAIL {child_table}.{fk_col} -> {parent_table}.{parent_col}   "
                            f"({orphan_count} orphaned)"
                        )
                    )
            else:
                if not json_out:
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"  OK   {child_table}.{fk_col} -> {parent_table}.{parent_col}"
                        )
                    )

        # --- Check 3: Sequence integrity -----------------------------------------
        if not json_out:
            self.stdout.write("\n[3] SEQUENCE INTEGRITY")
            self.stdout.write("-" * 40)

        sequences = _get_sequence_info(schema_name)

        for table_name in sorted(tables):
            if table_name in _EXCLUDED_TABLES:
                continue
            seq_name = _expected_sequence_name(table_name)
            if seq_name not in sequences:
                continue  # no auto-increment sequence for this table

            seq_info = sequences[seq_name]
            max_id = _get_max_id(schema_name, table_name)

            if max_id is None:
                issue = {
                    "table": table_name,
                    "sequence": seq_name,
                    "status": "ERROR",
                    "message": "Could not query max id",
                }
                results["sequence_issues"].append(issue)
                results["passed"] = False
                if not json_out:
                    self.stdout.write(
                        self.style.ERROR(f"  ERR  {table_name} :: {seq_name}  (max id query failed)")
                    )
                continue

            seq_last = seq_info["last_value"]
            if seq_last < max_id:
                gap = max_id - seq_last
                issue = {
                    "table": table_name,
                    "sequence": seq_name,
                    "last_value": seq_last,
                    "max_id": max_id,
                    "gap": gap,
                    "status": "STALE",
                }
                results["sequence_issues"].append(issue)
                results["passed"] = False
                if not json_out:
                    self.stdout.write(
                        self.style.ERROR(
                            f"  STALE {table_name:40s} seq={seq_last:>8}  max(id)={max_id:>8}  "
                            f"gap={gap}"
                        )
                    )
            else:
                if not json_out:
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"  OK    {table_name:40s} seq={seq_last:>8}  max(id)={max_id:>8}"
                        )
                    )

        # --- Check 4: Default / expected data ------------------------------------
        if not json_out:
            self.stdout.write("\n[4] EXPECTED DATA")
            self.stdout.write("-" * 40)

        for table_name, label in _DEFAULT_DATA_CHECKS:
            if table_name not in table_set:
                issue = {
                    "table": table_name,
                    "expected": label,
                    "status": "SKIP",
                    "message": "Table not found in schema",
                }
                results["default_data"].append(issue)
                if not json_out:
                    self.stdout.write(f"  SKIP {table_name} — table not found in schema")
                continue

            count = _table_row_count(schema_name, table_name)
            if count is None or count == 0:
                issue = {
                    "table": table_name,
                    "expected": label,
                    "status": "FAIL",
                    "rows": count,
                }
                results["default_data"].append(issue)
                results["passed"] = False
                if not json_out:
                    self.stdout.write(
                        self.style.ERROR(f"  FAIL {table_name} — expected {label} (found {count or 0} rows)")
                    )
            else:
                if not json_out:
                    self.stdout.write(
                        self.style.SUCCESS(f"  OK   {table_name} — {count} row(s) present ({label})")
                    )

        # --- Summary -------------------------------------------------------------
        if not json_out:
            self.stdout.write("\n" + "=" * 72)
            if results["passed"]:
                self.stdout.write(
                    self.style.SUCCESS("RESULT: ALL CHECKS PASSED")
                )
            else:
                self.stdout.write(
                    self.style.ERROR("RESULT: SOME CHECKS FAILED")
                )

            # Summary counts
            total_failures = (
                len([v for v in results["table_row_counts"].values() if v == "ERROR"])
                + len(results["orphaned_fks"])
                + len(results["sequence_issues"])
                + len([d for d in results["default_data"] if d["status"] == "FAIL"])
            )
            self.stdout.write(f"  Tables inspected:    {len(tables)}")
            self.stdout.write(f"  FK checks passed:    {len(_FK_CHECKS) - len(results['orphaned_fks'])}/{len(_FK_CHECKS)}")
            self.stdout.write(f"  Sequence issues:     {len(results['sequence_issues'])}")
            self.stdout.write(f"  Default data gaps:   {len([d for d in results['default_data'] if d['status'] == 'FAIL'])}")
            self.stdout.write(f"  Total failures:      {total_failures}")
        else:
            self.stdout.write(json.dumps(results, indent=2, default=str))

        # Audit log
        audit_logger.info(
            "VERIFY_TENANT_DATA | schema=%s | passed=%s | tables=%d | fk_failures=%d | seq_issues=%d",
            schema_name,
            str(results["passed"]).lower(),
            len(tables),
            len(results["orphaned_fks"]),
            len(results["sequence_issues"]),
        )

        if not results["passed"]:
            sys.exit(1)
