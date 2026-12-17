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
    from accounts.models import CustomUser
    from core_platform import ferpa_guard

    student = CustomUser.objects.get(pk=student_id)
    guard = ferpa_guard.guard_record_access(actor, student, request=None)
    return {
        "id": student.id,
        "name": student.get_full_name(),
        "email": student.email,
        "role": student.role,
        "access_counts": guard,
    }


register(
    Tool(
        name="students.get_record",
        description=(
            "Read a student's education record. Counts against the same "
            "FERPA burst thresholds as a human reading the record."
        ),
        permission=Permission.TENANT_VIEW_USERS.value,
        handler=_student_record,
        params=(ToolParam("student_id", "integer", "The student's id."),),
    )
)


def _list_students(actor, *, role: str = "student") -> dict:
    from django.db import connection

    from accounts.models import CustomUser

    rows = (
        CustomUser.objects.filter(role=role)
        .order_by("id")
        .values("id", "email", "first_name", "last_name")[:100]
    )
    return {
        "schema": getattr(connection, "schema_name", "public"),
        "count": len(rows),
        "students": list(rows),
    }


register(
    Tool(
        name="students.list",
        description="List up to 100 users of a role in this tenant.",
        permission=Permission.TENANT_VIEW_USERS.value,
        handler=_list_students,
        params=(ToolParam("role", "string", "Role slug to filter by.", required=False),),
    )
)


# ── courses ─────────────────────────────────────────────────────────────────


def _list_courses(actor) -> dict:
    from academic.models.course import Course

    rows = Course.objects.order_by("code").values("id", "code", "title")[:100]
    return {"count": len(rows), "courses": list(rows)}


register(
    Tool(
        name="courses.list",
        description="List courses in this tenant with their codes and titles.",
        permission=Permission.COURSE_VIEW.value,
        handler=_list_courses,
    )
)


def _course_detail(actor, *, course_id: int) -> dict:
    from academic.models.course import Course

    course = Course.objects.get(pk=course_id)
    offerings = [
        {
            "id": o.id,
            "section": o.section,
            "term": str(o.term),
            "instructor": o.instructor.get_full_name() if o.instructor else None,
        }
        for o in course.offerings.all().order_by("id")[:50]
    ]
    return {
        "id": course.id,
        "code": course.code,
        "title": course.title,
        "offerings": offerings,
    }


register(
    Tool(
        name="courses.get_detail",
        description="One course's detail including its current offerings.",
        permission=Permission.COURSE_VIEW.value,
        handler=_course_detail,
        params=(ToolParam("course_id", "integer", "The course's id."),),
    )
)


# ── training data ───────────────────────────────────────────────────────────


def _training_progress(actor, *, student_id: int) -> dict:
    """Enrollments + completion state for one student."""
    from academic.models.enrollment import Enrollment
    from accounts.models import CustomUser

    student = CustomUser.objects.get(pk=student_id)
    rows = (
        Enrollment.objects.filter(student=student)
        .select_related("course_offering__course")
        .order_by("id")[:50]
    )
    return {
        "student": student.get_full_name(),
        "enrollments": [
            {
                "offering_id": e.course_offering_id,
                "course": e.course_offering.course.code,
                "status": e.status,
            }
            for e in rows
        ],
    }


register(
    Tool(
        name="training.get_progress",
        description="A student's enrollments and their statuses.",
        permission=Permission.ENROLLMENT_VIEW.value,
        handler=_training_progress,
        params=(ToolParam("student_id", "integer", "The student's id."),),
    )
)


# ── schedules ───────────────────────────────────────────────────────────────


def _upcoming_sessions(actor, *, days: int = 7) -> dict:
    """Booked classroom sessions in the next ``days`` days."""
    import datetime

    from django.utils import timezone

    from operations.classroom_models import ClassroomBooking

    start = timezone.now()
    end = start + datetime.timedelta(days=days)
    rows = (
        ClassroomBooking.objects.filter(start_at__range=(start, end))
        .select_related("classroom")
        .order_by("start_at")[:100]
    )
    return {
        "count": len(rows),
        "events": [
            {
                "id": b.id,
                "title": b.title,
                "room": b.classroom.name if b.classroom_id else None,
                "start": b.start_at.isoformat(),
                "end": b.end_at.isoformat(),
            }
            for b in rows
        ],
    }


register(
    Tool(
        name="schedules.upcoming_sessions",
        description="Calendar events starting within the next N days (default 7).",
        permission=Permission.SCHEDULE_MANAGE.value,
        handler=_upcoming_sessions,
        params=(ToolParam("days", "integer", "How far ahead to look.", required=False),),
    )
)


# ── certificates ────────────────────────────────────────────────────────────


def _certificates_for(actor, *, student_id: int) -> dict:
    from accounts.models import CustomUser
    from aviation.certificate_models import Certificate

    student = CustomUser.objects.get(pk=student_id)
    # Certificates hang off the run → enrollment → student chain; there
    # is no direct ``student`` column (a direct filter raises FieldError).
    rows = list(
        Certificate.objects.filter(run__enrollment__student=student)
        .select_related("run__enrollment__course_offering__course")
        .order_by("-issued_at")[:50]
    )
    return {
        "count": len(rows),
        "certificates": [
            {
                "id": c.id,
                "certificate_number": c.certificate_number,
                "status": ("revoked" if c.is_revoked else "issued"),
                "course": c.run.enrollment.course_offering.course.code,
                "issued_at": c.issued_at.isoformat(),
            }
            for c in rows
        ],
    }


register(
    Tool(
        name="certificates.list_for_student",
        description="A student's certificates, newest first.",
        permission=Permission.CERTIFICATE_VIEW.value,
        handler=_certificates_for,
        params=(ToolParam("student_id", "integer", "The student's id."),),
    )
)


# ── the one mutation: proving the approval queue ────────────────────────────


def _request_certificate_run(actor, *, student_id: int, reason: str) -> dict:
    """Runs only after a human approves. Itself a no-op stub — the point
    of this tool is the gate, and a gate proved by a real write is proved
    exactly once, on the wrong side of a certificate run."""
    return {"requested": True, "student_id": student_id, "reason": reason}


register(
    Tool(
        name="certificates.request_run",
        description=(
            "Request a certificate run for a student. Mutating: the call is "
            "queued for human approval and the request id returned; nothing "
            "runs until a human approves it."
        ),
        permission=Permission.CERTIFICATE_REQUEST.value,
        handler=_request_certificate_run,
        params=(
            ToolParam("student_id", "integer", "The student's id."),
            ToolParam("reason", "string", "Why the run is needed."),
        ),
        mutates=True,
    )
)


def _verify_certificate(actor, *, code: str) -> dict:
    """The QR code's answer, as an agent can ask for it.

    Reuses ``cert_service.verify`` — the same thin payload the public
    endpoint returns (holder, course, status, never a score) — so asking
    an agent changes the door, not what is behind it. ``code`` is the
    verification code the QR encodes.
    """
    from aviation.services import certificates as cert_service

    return cert_service.verify(code)


register(
    Tool(
        name="certificates.verify",
        description=(
            "Verify a certificate by its QR verification code: found/valid, "
            "holder, course, issuer, anchor status. Never returns a score."
        ),
        permission=Permission.CERTIFICATE_VIEW.value,
        handler=_verify_certificate,
        params=(ToolParam("code", "string", "The verification code from the QR code."),),
    )
)


# ── flight training (Sprint 27, mapping rows #38) ─────────────────────────────


def _flight_hours(actor, *, student_id: int, months: int = 12) -> dict:
    """Monthly flight vs simulator hours — the progression series."""

    from django.utils import timezone

    from accounts.models.custom_user import CustomUser
    from aviation.models import FlightLogEntry

    months = max(1, min(int(months), 36))
    student = CustomUser.objects.get(pk=student_id)
    today = timezone.localdate().replace(day=1)
    labels = []
    for offset in range(months - 1, -1, -1):
        year = today.year + (today.month - 1 - offset) // 12
        month = (today.month - 1 - offset) % 12 + 1
        labels.append(f"{year:04d}-{month:02d}")
    cutoff = f"{labels[0]}-01"

    buckets = {label: {"flight": 0, "simulator": 0} for label in labels}
    entries = FlightLogEntry.objects.filter(student=student, date__gte=cutoff)
    for entry in entries.iterator():
        label = f"{entry.date.year:04d}-{entry.date.month:02d}"
        if label in buckets:
            kind = "simulator" if entry.kind == "simulator" else "flight"
            buckets[label][kind] += entry.duration_minutes

    series, cumulative = [], 0.0
    for label in labels:
        flight = round(buckets[label]["flight"] / 60.0, 2)
        simulator = round(buckets[label]["simulator"] / 60.0, 2)
        cumulative = round(cumulative + flight + simulator, 2)
        series.append(
            {
                "month": label,
                "flight_hours": flight,
                "simulator_hours": simulator,
                "cumulative_hours": cumulative,
            }
        )
    return {
        "student": student.get_full_name() or student.email,
        "series": series,
        "total_hours": cumulative,
    }


register(
    Tool(
        name="flight_training.get_hours",
        description=(
            "A student's monthly flight vs simulator hours with a running "
            "total (default 12 months, max 36)."
        ),
        permission=Permission.ENROLLMENT_VIEW.value,
        handler=_flight_hours,
        params=(
            ToolParam("student_id", "integer", "The student's id."),
            ToolParam("months", "integer", "Months of history (1–36).", required=False),
        ),
    )
)


def _flight_currency(actor, *, student_id: int, horizon_days: int = 30) -> dict:
    """One pilot's credential ledger + the dispatcher's go/no-go.

    Gated on ``audit.view``: this is the credential vault (licence
    numbers, medical expiry), which is why the REST twin needs
    compliance rights too. An agent holding an auditor's credential
    reads exactly what the auditor's screen shows.
    """
    from accounts.models.custom_user import CustomUser
    from aviation.services.licensing import currency_items

    student = CustomUser.objects.get(pk=student_id)
    items = currency_items(student, max(0, min(int(horizon_days), 365)))
    blocking = {"expired", "revoked", "not_yet_valid"}
    return {
        "student": student.get_full_name() or student.email,
        "horizon_days": horizon_days,
        "items": items,
        "can_fly": not any(i["state"] in blocking for i in items),
    }


register(
    Tool(
        name="flight_training.get_currency",
        description=(
            "One pilot's licence/medical/rating currency with days to "
            "expiry and a can_fly go/no-go."
        ),
        permission=Permission.AUDIT_VIEW.value,
        handler=_flight_currency,
        params=(
            ToolParam("student_id", "integer", "The pilot's id."),
            ToolParam(
                "horizon_days", "integer", "Expiry horizon 0–365 (default 30).", required=False
            ),
        ),
    )
)


def _flight_readiness(actor, *, student_id: int = 0) -> dict:
    """Authority readiness — one pilot's, or the tenant-wide summary."""
    from accounts.models.custom_user import CustomUser
    from aviation.audit_views import _is_pilot
    from aviation.services import regulatory

    if student_id:
        student = CustomUser.objects.get(pk=student_id)
        matrix = regulatory.readiness_matrix([student])
    else:
        students = [u for u in CustomUser.objects.filter(is_active=True) if _is_pilot(u)]
        matrix = regulatory.readiness_matrix(students)
    return {
        "summary": matrix["summary"],
        "students": [
            {
                "student_id": row["student_id"],
                "name": row["name"],
                "hours_total": row["hours_total"],
                "ready_for": row["ready_for"],
            }
            for row in matrix["students"]
        ],
    }


register(
    Tool(
        name="flight_training.get_readiness",
        description=(
            "Which authority (FAA/EASA/…) each pilot is ready for and what "
            "is missing. Pass student_id for one pilot; omit for the "
            "tenant-wide matrix."
        ),
        permission=Permission.AUDIT_VIEW.value,
        handler=_flight_readiness,
        params=(
            ToolParam(
                "student_id", "integer", "One pilot's id; omit for every pilot.", required=False
            ),
        ),
    )
)


# ── aviation scheduling (Sprint 27, mapping row #40) ─────────────────────────


def _upcoming_flight_bookings(actor, *, days: int = 7) -> dict:
    """Flight + simulator bookings in the next ``days`` days."""
    import datetime

    from django.utils import timezone

    from aviation.models import ResourceBooking

    days = max(1, min(int(days), 90))
    start = timezone.now()
    end = start + datetime.timedelta(days=days)
    rows = (
        ResourceBooking.objects.filter(
            start_at__range=(start, end), booking_type__in=("flight", "simulator")
        )
        .select_related("student", "instructor", "aircraft_type")
        .order_by("start_at")[:100]
    )
    return {
        "count": len(rows),
        "bookings": [
            {
                "id": b.id,
                "type": b.booking_type,
                "purpose": b.purpose,
                "student": (b.student.get_full_name() if b.student_id else None),
                "instructor": (b.instructor.get_full_name() if b.instructor_id else None),
                "aircraft_type": (b.aircraft_type.code if b.aircraft_type_id else None),
                "start": b.start_at.isoformat(),
                "end": b.end_at.isoformat(),
                "status": b.status,
            }
            for b in rows
        ],
    }


register(
    Tool(
        name="schedules.upcoming_flight_bookings",
        description=(
            "Flight and simulator bookings starting within the next N days (default 7, max 90)."
        ),
        permission=Permission.SCHEDULE_MANAGE.value,
        handler=_upcoming_flight_bookings,
        params=(ToolParam("days", "integer", "How far ahead to look.", required=False),),
    )
)
