"""
SIS flat-file (Snapshot-style) import + grade export (P3 / audit D4, H4, H13).

Formats are documented in ``connectors/README.md``. Summary:

* ``users.csv`` — external_id, email (or username), first_name, last_name,
  role, status/is_active. Upsert key: external_id → ``staff_id``, else email.
  Created users get an unusable password (never an invented one).
* ``courses.csv`` — course_code (or external_id/code), title, description,
  credits, level, institution_short_name, term_code, section,
  offering_status, capacity, instructor_email. Upsert key: institution+code;
  when term_code is present an offering is upserted by course+term+section.
* ``enrolments.csv`` (or ``enrollments.csv``) — user_external_id (or
  email/username), course_code, term_code, section, status.
  Upsert key: student + offering.

Every row is accounted for in the report: created / updated / skipped
(unchanged, with reason) / error (with message). Re-running the same
files is idempotent. Import order is users → courses → enrolments.
"""

import csv
import io
import os
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction

USER_FILE = "users.csv"
COURSE_FILE = "courses.csv"
ENROLMENT_FILES = ("enrolments.csv", "enrollments.csv")

_ENROLMENT_STATUS = {
    "enrolled": "active", "active": "active", "dropped": "dropped",
    "completed": "completed", "waitlisted": "waitlisted",
    "incomplete": "incomplete",
}
_OFFERING_STATUS = {"draft", "open", "closed", "complete", "cancelled"}
_TRUE = {"1", "true", "yes", "y", "active", "enabled"}
_FALSE = {"0", "false", "no", "n", "inactive", "disabled"}


class _Section:
    def __init__(self, name):
        self.name = name
        self.created = self.updated = self.skipped = 0
        self.errors = []
        self.details = []

    def ok(self, row, key, action, message=""):
        setattr(self, action, getattr(self, action) + 1)
        self.details.append({"row": row, "key": key, "action": action,
                             "message": message})

    def error(self, row, key, message):
        self.errors.append({"row": row, "key": key, "message": message})

    def as_dict(self):
        return {"created": self.created, "updated": self.updated,
                "skipped": self.skipped, "error_count": len(self.errors),
                "errors": self.errors, "details": self.details}


def _rows(text, section, required_any):
    """Parse CSV text → (row_number, dict) list; header errors recorded."""
    reader = csv.DictReader(io.StringIO(text or ""))
    if not reader.fieldnames:
        section.error(1, "", "empty file / missing header row")
        return []
    headers = {(h or "").strip().lower() for h in reader.fieldnames}
    if required_any and not (headers & set(required_any)):
        section.error(1, "", "missing required column: one of "
                             + ", ".join(required_any))
        return []
    out = []
    for i, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v.strip() if isinstance(v, str) else v)
               for k, v in raw.items() if k}
        if not any(row.values()):
            continue  # blank line, not a data row
        out.append((i, row))
    return out


def _get(row, *names):
    for name in names:
        value = row.get(name)
        if value:
            return value
    return ""


def _parse_bool(value, default=True):
    v = (value or "").strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    return default


# ── users ───────────────────────────────────────────────────────────────────

def _import_users(text, section):
    from accounts.models import CustomUser

    roles = {r for r, _ in CustomUser.ROLE_CHOICES}
    for lineno, row in _rows(text, section, ("email", "username")):
        external_id = _get(row, "external_id", "staff_id", "user_id")
        email = _get(row, "email", "username").lower()
        key = external_id or email
        try:
            with transaction.atomic():
                if not email:
                    raise ValueError("email/username is required")
                try:
                    validate_email(email)
                except ValidationError:
                    raise ValueError(f"invalid email {email!r}")
                role = (_get(row, "role") or "student").lower()
                if role not in roles:
                    raise ValueError(f"unknown role {role!r}")
                is_active = _parse_bool(
                    _get(row, "is_active", "status", "active"), default=True)
                user = None
                if external_id:
                    user = CustomUser.objects.filter(
                        staff_id=external_id).first()
                if user is None:
                    user = CustomUser.objects.filter(email__iexact=email).first()
                    if (user is not None and external_id and user.staff_id
                            and user.staff_id != external_id):
                        # New external id carrying an existing account's
                        # email: a clash to report, never an adoption.
                        raise ValueError(
                            f"email {email} belongs to another user "
                            f"({user.staff_id})")
                values = {"email": email, "role": role, "is_active": is_active,
                          "first_name": _get(row, "first_name"),
                          "last_name": _get(row, "last_name")}
                if external_id:
                    values["staff_id"] = external_id
                if user is None:
                    user = CustomUser(**values)
                    user.set_unusable_password()
                    user.save()
                    section.ok(lineno, key, "created")
                    continue
                # Refuse to steal another account's email / staff_id.
                clash = CustomUser.objects.filter(email__iexact=email).exclude(
                    pk=user.pk).exists()
                if clash:
                    raise ValueError(f"email {email} belongs to another user")
                if external_id:
                    clash = CustomUser.objects.filter(
                        staff_id=external_id).exclude(pk=user.pk).exists()
                    if clash:
                        raise ValueError(
                            f"external_id {external_id} belongs to another user")
                changed = []
                for field, value in values.items():
                    # Blank name in the file does not erase a known name.
                    if field in ("first_name", "last_name") and not value:
                        continue
                    if getattr(user, field) != value:
                        setattr(user, field, value)
                        changed.append(field)
                if not changed:
                    section.ok(lineno, key, "skipped", "unchanged")
                else:
                    user.save(update_fields=changed)
                    section.ok(lineno, key, "updated", ", ".join(changed))
        except Exception as exc:  # per-row: report, never abort the file
            section.error(lineno, key, str(exc))


# ── courses (+ offerings) ───────────────────────────────────────────────────

def _import_courses(text, section):
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import Institution, Term
    from accounts.models import CustomUser

    levels = {lv for lv, _ in Course.LEVEL_CHOICES}
    for lineno, row in _rows(text, section, ("course_code", "code", "external_id")):
        code = _get(row, "course_code", "code", "external_id")
        try:
            with transaction.atomic():
                if not code:
                    raise ValueError("course_code is required")
                title = _get(row, "title", "name")
                if not title:
                    raise ValueError("title is required")
                short = _get(row, "institution_short_name", "institution")
                institution = (Institution.objects.filter(
                    short_name=short).first() if short else
                    Institution.objects.order_by("id").first())
                if institution is None:
                    raise ValueError(
                        f"institution {short!r} not found" if short else
                        "no institution exists to attach the course to")
                credits_raw = _get(row, "credits")
                try:
                    credits = int(credits_raw) if credits_raw else 3
                except ValueError:
                    raise ValueError(f"credits {credits_raw!r} is not a number")
                level = (_get(row, "level") or "undergraduate").lower()
                if level not in levels:
                    raise ValueError(f"unknown level {level!r}")
                # Validate offering references before writing anything.
                term = instructor = None
                term_code = _get(row, "term_code", "term")
                if term_code:
                    terms = Term.objects.filter(code=term_code)
                    session_code = _get(row, "session_code", "session")
                    if session_code:
                        terms = terms.filter(session__code=session_code)
                    if not terms.exists():
                        raise ValueError(f"term {term_code!r} not found")
                    if terms.count() > 1:
                        raise ValueError(
                            f"term code {term_code!r} is ambiguous; "
                            "add session_code")
                    term = terms.first()
                instructor_email = _get(row, "instructor_email", "instructor")
                if instructor_email:
                    instructor = CustomUser.objects.filter(
                        email__iexact=instructor_email).first()
                    if instructor is None:
                        raise ValueError(
                            f"instructor {instructor_email} not found")
                offering_status = (_get(row, "offering_status", "status")
                                   or "open").lower()
                if term and offering_status not in _OFFERING_STATUS:
                    raise ValueError(
                        f"unknown offering_status {offering_status!r}")
                capacity_raw = _get(row, "capacity")
                try:
                    capacity = int(capacity_raw) if capacity_raw else 30
                except ValueError:
                    raise ValueError(f"capacity {capacity_raw!r} is not a number")

                course, created = Course.objects.get_or_create(
                    institution=institution, code=code,
                    defaults={"title": title, "credits": credits,
                              "level": level,
                              "description": _get(row, "description")})
                changed = []
                if not created:
                    for field, value in (("title", title),
                                         ("credits", credits),
                                         ("level", level),
                                         ("description",
                                          _get(row, "description"))):
                        if field == "description" and not value:
                            continue
                        if getattr(course, field) != value:
                            setattr(course, field, value)
                            changed.append(field)
                    if changed:
                        course.save(update_fields=changed + ["updated_at"])

                offering_created = offering_changed = False
                if term is not None:
                    offering, offering_created = (
                        CourseOffering.objects.get_or_create(
                            course=course, term=term,
                            section=_get(row, "section") or "01",
                            defaults={"status": offering_status,
                                      "capacity": capacity,
                                      "instructor": instructor}))
                    if not offering_created:
                        for field, value in (("status", offering_status),
                                             ("capacity", capacity),
                                             ("instructor", instructor)):
                            if field == "instructor" and value is None:
                                continue
                            if getattr(offering, field) != value:
                                setattr(offering, field, value)
                                offering_changed = True
                        if offering_changed:
                            offering.save()
                if created or offering_created:
                    section.ok(lineno, code, "created",
                               "course" + ("+offering" if offering_created else ""))
                elif changed or offering_changed:
                    section.ok(lineno, code, "updated",
                               ", ".join(changed) or "offering")
                else:
                    section.ok(lineno, code, "skipped", "unchanged")
        except Exception as exc:
            section.error(lineno, code, str(exc))


# ── enrolments ──────────────────────────────────────────────────────────────

def _resolve_offering(row):
    from academic.models.course import CourseOffering

    code = _get(row, "course_code", "code", "course_external_id")
    if not code:
        raise ValueError("course_code is required")
    offerings = CourseOffering.objects.filter(course__code=code)
    term_code = _get(row, "term_code", "term")
    if term_code:
        offerings = offerings.filter(term__code=term_code)
    section_name = _get(row, "section")
    if section_name:
        offerings = offerings.filter(section=section_name)
    if not offerings.exists():
        raise ValueError(
            f"no offering for course {code}"
            + (f" term {term_code}" if term_code else "")
            + (f" section {section_name}" if section_name else ""))
    if offerings.count() > 1:
        raise ValueError(
            f"course {code} matches {offerings.count()} offerings; "
            "add term_code/section")
    return offerings.first()


def _import_enrolments(text, section):
    from academic.models.enrollment import Enrollment
    from accounts.models import CustomUser

    for lineno, row in _rows(text, section,
                             ("user_external_id", "email", "username")):
        external_id = _get(row, "user_external_id", "external_id", "staff_id")
        email = _get(row, "email", "username").lower()
        key = external_id or email
        try:
            with transaction.atomic():
                user = None
                if external_id:
                    user = CustomUser.objects.filter(
                        staff_id=external_id).first()
                if user is None and email:
                    user = CustomUser.objects.filter(email__iexact=email).first()
                if user is None:
                    raise ValueError(f"user {key!r} not found "
                                     "(import users.csv first)")
                if user.role != "student":
                    raise ValueError(f"user {key!r} has role {user.role!r}, "
                                     "not student")
                status_raw = (_get(row, "status") or "enrolled").lower()
                if status_raw not in _ENROLMENT_STATUS:
                    raise ValueError(f"unknown enrolment status {status_raw!r}")
                status = _ENROLMENT_STATUS[status_raw]
                offering = _resolve_offering(row)
                enrolment, created = Enrollment.objects.get_or_create(
                    student=user, course_offering=offering,
                    defaults={"status": status,
                              "enrollment_source": "sis_flatfile"})
                if created:
                    section.ok(lineno, key, "created",
                               f"{offering.course.code} {status}")
                elif enrolment.status != status:
                    enrolment.status = status
                    enrolment.enrollment_source = "sis_flatfile"
                    enrolment.save(update_fields=[
                        "status", "enrollment_source", "updated_at",
                        "version"])
                    section.ok(lineno, key, "updated",
                               f"{offering.course.code} -> {status}")
                else:
                    section.ok(lineno, key, "skipped", "unchanged")
        except Exception as exc:
            section.error(lineno, key, str(exc))


# ── entry points ────────────────────────────────────────────────────────────

def import_sis_texts(*, users=None, courses=None, enrolments=None,
                     dry_run=False) -> dict:
    """Import whichever CSV texts are given; returns the full report."""
    if users is None and courses is None and enrolments is None:
        raise ValueError("no SIS files supplied (users/courses/enrolments)")
    sections = {}
    with transaction.atomic():
        if users is not None:
            sections["users"] = _Section("users")
            _import_users(users, sections["users"])
        if courses is not None:
            sections["courses"] = _Section("courses")
            _import_courses(courses, sections["courses"])
        if enrolments is not None:
            sections["enrolments"] = _Section("enrolments")
            _import_enrolments(enrolments, sections["enrolments"])
        if dry_run:
            transaction.set_rollback(True)
    totals = {"created": 0, "updated": 0, "skipped": 0, "error_count": 0}
    for section in sections.values():
        d = section.as_dict()
        for k in totals:
            totals[k] += d[k]
    return {"dry_run": bool(dry_run), "totals": totals,
            "files": {name: s.as_dict() for name, s in sections.items()}}


def import_sis_directory(directory: str, *, dry_run=False) -> dict:
    """Scheduled-sync entry: read users/courses/enrolments CSVs from a dir."""
    if not os.path.isdir(directory):
        raise ValueError(f"SIS directory {directory!r} does not exist")
    texts = {}
    for name, candidates in (("users", (USER_FILE,)),
                             ("courses", (COURSE_FILE,)),
                             ("enrolments", ENROLMENT_FILES)):
        for candidate in candidates:
            path = os.path.join(directory, candidate)
            if os.path.isfile(path):
                with open(path, encoding="utf-8-sig", newline="") as fh:
                    texts[name] = fh.read()
                break
    if not texts:
        raise ValueError(
            f"no SIS files in {directory!r} (expected users.csv, "
            "courses.csv and/or enrolments.csv)")
    return import_sis_texts(dry_run=dry_run, **texts)


# ── grade export (H13 push format) ──────────────────────────────────────────

GRADE_EXPORT_COLUMNS = [
    "external_id", "username", "course_code", "term_code", "section",
    "total_score", "letter_grade", "state", "version", "published_at",
]


def export_grades_csv(*, course_code="", term_code="") -> str:
    """Published grades as the documented SIS push flat-file (CSV text).

    A values() query, deliberately: the export needs eight columns, not
    whole model instances.
    """
    from academic.models.gradebook import GradeRecord

    records = (GradeRecord.objects.filter(state="published")
               .order_by("course_offering__course__code",
                         "student__email", "version")
               .values("student_id", "course_offering_id",
                       "student__staff_id", "student__email",
                       "course_offering__course__code",
                       "course_offering__term__code",
                       "course_offering__section",
                       "total_score", "letter_grade", "state", "version",
                       "published_at"))
    if course_code:
        records = records.filter(course_offering__course__code=course_code)
    if term_code:
        records = records.filter(course_offering__term__code=term_code)
    # Latest published version per student+offering only.
    latest = {}
    for record in records:
        latest[(record["student_id"], record["course_offering_id"])] = record
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=GRADE_EXPORT_COLUMNS)
    writer.writeheader()
    for record in sorted(
            latest.values(),
            key=lambda r: (r["course_offering__course__code"],
                           r["student__email"] or "")):
        try:
            score = str(Decimal(record["total_score"]).quantize(
                Decimal("0.01")))
        except (InvalidOperation, TypeError):
            score = str(record["total_score"])
        writer.writerow({
            "external_id": record["student__staff_id"] or "",
            "username": record["student__email"] or "",
            "course_code": record["course_offering__course__code"],
            "term_code": record["course_offering__term__code"],
            "section": record["course_offering__section"],
            "total_score": score,
            "letter_grade": record["letter_grade"],
            "state": record["state"],
            "version": record["version"],
            "published_at": (record["published_at"].isoformat()
                             if record["published_at"] else ""),
        })
    return out.getvalue()
