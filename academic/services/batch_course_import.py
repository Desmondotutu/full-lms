"""Batch course creation from CSV (P3 H5).

Format (header row required; column order free, extra columns ignored):

    code,title,programme,department,term,section,credits,level,description,instructor_email,capacity,status,institution

- ``code`` + ``title`` are required. ``code`` is the idempotency key
  (unique per institution): re-running the same file updates the
  existing course instead of duplicating it.
- ``programme`` (aliases ``program``, ``category``) matches a Program by
  code or name within the institution; ``department`` likewise.
- ``term`` matches a Term by code or name; when given, a CourseOffering
  is created/updated idempotently on (course, term, section).
  ``section`` defaults to ``01``, ``capacity`` to 30, ``status`` to
  ``draft`` (draft/open/closed/complete/cancelled).
- ``credits`` defaults to 3; ``level`` to ``undergraduate``
  (remedial/undergraduate/graduate/doctoral/professional).
- ``instructor_email`` must belong to an existing user when given.
- ``institution`` matches by short_name or name; when omitted the sole
  institution is used, and the row errors if there are several.

Every row is processed in its own transaction: valid rows import even
when neighbours fail, and each failure is reported with its row number.
"""
from __future__ import annotations

import csv
import io

from django.db import transaction

CSV_COLUMNS = [
    "code", "title", "programme", "department", "term", "section",
    "credits", "level", "description", "instructor_email", "capacity",
    "status", "institution",
]

_ALIASES = {"program": "programme", "category": "programme"}


def parse_course_csv(upload) -> list[dict]:
    """Decode an uploaded CSV into row dicts (raises ValueError)."""
    try:
        text = upload.read().decode("utf-8-sig")
    except (UnicodeDecodeError, AttributeError):
        raise ValueError("File must be UTF-8 encoded CSV.")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV file is empty or missing its header row.")
    headers = {(h or "").strip().lower() for h in reader.fieldnames}
    if not {"code", "title"} <= headers:
        raise ValueError(
            "CSV header must include at least: code,title "
            f"(full format: {','.join(CSV_COLUMNS)})."
        )
    rows = []
    for raw in reader:
        row = {}
        for key, value in (raw or {}).items():
            name = _ALIASES.get((key or "").strip().lower(),
                                (key or "").strip().lower())
            row[name] = (value or "").strip() if isinstance(value, str) else value
        if any(row.values()):
            rows.append(row)
    return rows


def _resolve_institution(value):
    from academic.models import Institution

    if value:
        inst = (
            Institution.objects.filter(short_name__iexact=value).first()
            or Institution.objects.filter(name__iexact=value).first()
        )
        if inst is None:
            raise ValueError(f"unknown institution '{value}'")
        return inst
    institutions = list(Institution.objects.all()[:2])
    if not institutions:
        raise ValueError("no institution exists yet — create one first")
    if len(institutions) > 1:
        raise ValueError(
            "multiple institutions exist — set the institution column")
    return institutions[0]


def _resolve_named(model, institution, value, label, **extra_filters):
    if not value:
        return None
    qs = model.objects.filter(institution=institution, **extra_filters)
    obj = (
        qs.filter(code__iexact=value).first()
        or qs.filter(name__iexact=value).first()
    )
    if obj is None:
        raise ValueError(f"unknown {label} '{value}'")
    return obj


def _resolve_term(institution, value):
    from academic.models import Term

    if not value:
        return None
    qs = Term.objects.filter(session__institution=institution)
    term = (
        qs.filter(code__iexact=value).first()
        or qs.filter(name__iexact=value).first()
    )
    if term is None:
        raise ValueError(f"unknown term '{value}'")
    return term


def import_courses(rows: list[dict], actor=None) -> dict:
    """Create/update courses (+offerings) from parsed rows.

    Returns {total_rows, created_count, updated_count, error_count,
    created, updated, errors} — errors carry 1-based CSV row numbers
    (header is row 1, so the first data row is row 2).
    """
    from academic.models import Course, CourseOffering, Department, Program

    created, updated, errors = [], [], []
    levels = {choice for choice, _ in Course.LEVEL_CHOICES}
    statuses = {choice for choice, _ in CourseOffering.STATUS_CHOICES}

    for idx, row in enumerate(rows, start=2):
        code = str(row.get("code") or "").strip()
        title = str(row.get("title") or "").strip()
        try:
            if not code or not title:
                raise ValueError("code and title are required")
            if len(code) > 20:
                raise ValueError("code must be at most 20 characters")
            level = str(row.get("level") or "undergraduate").strip().lower()
            if level not in levels:
                raise ValueError(
                    f"unknown level '{level}' (valid: {', '.join(sorted(levels))})")
            try:
                credits = int(row.get("credits") or 3)
            except (TypeError, ValueError):
                raise ValueError("credits must be a whole number")
            if credits < 0:
                raise ValueError("credits cannot be negative")
            status_value = str(row.get("status") or "draft").strip().lower()
            if status_value not in statuses:
                raise ValueError(
                    f"unknown status '{status_value}' "
                    f"(valid: {', '.join(sorted(statuses))})")
            try:
                capacity = int(row.get("capacity") or 30)
            except (TypeError, ValueError):
                raise ValueError("capacity must be a whole number")

            with transaction.atomic():
                institution = _resolve_institution(
                    str(row.get("institution") or "").strip())
                program = _resolve_named(
                    Program, institution,
                    str(row.get("programme") or "").strip(), "programme")
                department = _resolve_named(
                    Department, institution,
                    str(row.get("department") or "").strip(), "department")
                term = _resolve_term(
                    institution, str(row.get("term") or "").strip())

                instructor = None
                instructor_email = str(
                    row.get("instructor_email") or "").strip().lower()
                if instructor_email:
                    from accounts.models.custom_user import CustomUser

                    instructor = CustomUser.objects.filter(
                        email__iexact=instructor_email).first()
                    if instructor is None:
                        raise ValueError(
                            f"unknown instructor_email '{instructor_email}'")

                course, was_created = Course.objects.update_or_create(
                    institution=institution, code=code,
                    defaults={
                        "title": title,
                        "description": str(row.get("description") or ""),
                        "credits": credits,
                        "level": level,
                        "program": program,
                        "department": department,
                        "is_active": True,
                    },
                )
                offering_id = None
                if term is not None:
                    offering, _ = CourseOffering.objects.update_or_create(
                        course=course, term=term,
                        section=str(row.get("section") or "01").strip() or "01",
                        defaults={
                            "instructor": instructor,
                            "status": status_value,
                            "capacity": capacity,
                        },
                    )
                    offering_id = offering.id
            entry = {"row": idx, "id": course.id, "code": course.code,
                     "title": course.title, "offering_id": offering_id}
            (created if was_created else updated).append(entry)
        except Exception as exc:  # per-row: report, never abort the batch
            errors.append({"row": idx, "code": code, "errors": [str(exc)]})

    return {
        "total_rows": len(rows),
        "created_count": len(created),
        "updated_count": len(updated),
        "error_count": len(errors),
        "created": created,
        "updated": updated,
        "errors": errors,
        "format": ",".join(CSV_COLUMNS),
    }
