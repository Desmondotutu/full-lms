"""
The MCP tools themselves.

One Python module, so discovery is the import: ``tools.py`` registers
every tool at import time and the URL layer imports it once. A new tool
is "dynamically discoverable" in the only sense that survives an audit —
it appears in ``tools/list`` the moment its ``register()`` line exists,
and not before.

Everything here is permission-scoped through the same RBAC layer the
REST API uses. The MCP surface adds no capability of its own: an agent
can do exactly what its credentials allow, and the tools are the proof.
"""

from core_platform.rbac import Permission

from .registry import Tool, ToolParam, register


# ── students ────────────────────────────────────────────────────────────────

def _student_record(actor, *, student_id: int) -> dict:
    """The FERPA-guarded read. Reuses the same guard the REST API uses."""
    from core_platform import ferpa_guard
    from accounts.models import CustomUser

    student = CustomUser.objects.get(pk=student_id)
    guard = ferpa_guard.guard_record_access(actor, student, request=None)
    return {
        "id": student.id,
        "name": student.get_full_name(),
        "email": student.email,
        "role": student.role,
        "access_counts": guard,
    }


register(Tool(
    name="students.get_record",
    description=(
        "Read a student's education record. Counts against the same "
        "FERPA burst thresholds as a human reading the record."),
    permission=Permission.TENANT_VIEW_USERS.value,
    handler=_student_record,
    params=(ToolParam("student_id", "integer", "The student's id."),),
))


def _list_students(actor, *, role: str = "student") -> dict:
    from accounts.models import CustomUser
    from django.db import connection

    rows = (CustomUser.objects
            .filter(role=role)
            .order_by("id")
            .values("id", "email", "first_name", "last_name")[:100])
    return {
        "schema": getattr(connection, "schema_name", "public"),
        "count": len(rows),
        "students": list(rows),
    }


register(Tool(
    name="students.list",
    description="List up to 100 users of a role in this tenant.",
    permission=Permission.TENANT_VIEW_USERS.value,
    handler=_list_students,
    params=(ToolParam("role", "string", "Role slug to filter by.",
                      required=False),),
))


# ── courses ─────────────────────────────────────────────────────────────────

def _list_courses(actor) -> dict:
    from academic.models.course import Course

    rows = (Course.objects
            .order_by("code")
            .values("id", "code", "title")[:100])
    return {"count": len(rows), "courses": list(rows)}


register(Tool(
    name="courses.list",
    description="List courses in this tenant with their codes and titles.",
    permission=Permission.COURSE_VIEW.value,
    handler=_list_courses,
))


def _course_detail(actor, *, course_id: int) -> dict:
    from academic.models.course import Course

    course = Course.objects.get(pk=course_id)
    offerings = [
        {"id": o.id, "section": o.section, "term": str(o.term),
         "instructor": o.instructor.get_full_name() if o.instructor else None}
        for o in course.offerings.all().order_by("id")[:50]
    ]
    return {
        "id": course.id, "code": course.code, "title": course.title,
        "offerings": offerings,
    }


register(Tool(
    name="courses.get_detail",
    description="One course's detail including its current offerings.",
    permission=Permission.COURSE_VIEW.value,
    handler=_course_detail,
    params=(ToolParam("course_id", "integer", "The course's id."),),
))


# ── training data ───────────────────────────────────────────────────────────

def _training_progress(actor, *, student_id: int) -> dict:
    """Enrollments + completion state for one student."""
    from academic.models.enrollment import Enrollment
    from accounts.models import CustomUser

    student = CustomUser.objects.get(pk=student_id)
    rows = (Enrollment.objects
            .filter(student=student)
            .select_related("course_offering__course")
            .order_by("id")[:50])
    return {
        "student": student.get_full_name(),
        "enrollments": [
            {"offering_id": e.course_offering_id,
             "course": e.course_offering.course.code,
             "status": e.status}
            for e in rows
        ],
    }


register(Tool(
    name="training.get_progress",
    description="A student's enrollments and their statuses.",
    permission=Permission.ENROLLMENT_VIEW.value,
    handler=_training_progress,
    params=(ToolParam("student_id", "integer", "The student's id."),),
))


# ── schedules ───────────────────────────────────────────────────────────────

def _upcoming_sessions(actor, *, days: int = 7) -> dict:
    """Booked classroom sessions in the next ``days`` days."""
    import datetime

    from django.utils import timezone

    from operations.classroom_models import ClassroomBooking

    start = timezone.now()
    end = start + datetime.timedelta(days=days)
    rows = (ClassroomBooking.objects
            .filter(start_at__range=(start, end))
            .select_related("classroom")
            .order_by("start_at")[:100])
    return {"count": len(rows), "events": [
        {"id": b.id, "title": b.title,
         "room": b.classroom.name if b.classroom_id else None,
         "start": b.start_at.isoformat(), "end": b.end_at.isoformat()}
        for b in rows
    ]}


register(Tool(
    name="schedules.upcoming_sessions",
    description="Calendar events starting within the next N days (default 7).",
    permission=Permission.SCHEDULE_MANAGE.value,
    handler=_upcoming_sessions,
    params=(ToolParam("days", "integer", "How far ahead to look.",
                      required=False),),
))


# ── certificates ────────────────────────────────────────────────────────────

def _certificates_for(actor, *, student_id: int) -> dict:
    from aviation.certificate_models import Certificate
    from accounts.models import CustomUser

    student = CustomUser.objects.get(pk=student_id)
    rows = (Certificate.objects
            .filter(student=student)
            .order_by("-issued_at")
            .values("id", "certificate_number", "status", "issued_at")[:50])
    return {"count": len(rows), "certificates": [
        {**r, "issued_at": r["issued_at"].isoformat()} for r in rows
    ]}


register(Tool(
    name="certificates.list_for_student",
    description="A student's certificates, newest first.",
    permission=Permission.CERTIFICATE_VIEW.value,
    handler=_certificates_for,
    params=(ToolParam("student_id", "integer", "The student's id."),),
))


# ── the one mutation: proving the approval queue ────────────────────────────

def _request_certificate_run(actor, *, student_id: int, reason: str) -> dict:
    """Runs only after a human approves. Itself a no-op stub — the point
    of this tool is the gate, and a gate proved by a real write is proved
    exactly once, on the wrong side of a certificate run."""
    return {"requested": True, "student_id": student_id, "reason": reason}


register(Tool(
    name="certificates.request_run",
    description=(
        "Request a certificate run for a student. Mutating: the call is "
        "queued for human approval and the request id returned; nothing "
        "runs until a human approves it."),
    permission=Permission.CERTIFICATE_REQUEST.value,
    handler=_request_certificate_run,
    params=(
        ToolParam("student_id", "integer", "The student's id."),
        ToolParam("reason", "string", "Why the run is needed."),
    ),
    mutates=True,
))
