"""
Flight & simulator training records (Sprint 8 — Part III §3.2).

Two responsibilities, deliberately kept out of the views:

1. **Who may see whose record.** The acceptance criterion is "a complete
   student flight history retrievable as a single traceable record" — so the
   read rule must be one answer everywhere: a student sees their own record,
   training staff see their students', nobody sees anyone else's. That rule
   lives in ``can_view_record`` and is the only place that decides.

2. **What the record is.** ``build_training_record`` assembles hours, checks,
   endorsements and certificates into one payload — the thing an authority
   (or an auditor, or the Sprint 12 export) asks for. Aggregation happens
   here so the API, the PDF export and the tests cannot drift apart on how
   "hours by type" is counted.

E-signature verification is surfaced through ``signature_status`` so a caller
reading the record also learns whether every signature on it still checks
out — a tamper-evident record that nobody verifies is decoration.
"""
from django.db.models import Count, Sum
from django.utils import timezone

#: System roles that look at *other people's* training records. Not a
#: permission check on purpose: the RBAC permission set has no
#: "read training records" entry, and folding this into COURSE_VIEW would
#: hand every course instructor in the institution a student's whole flight
#: history. Training staff is an explicit, reviewable set.
TRAINING_STAFF_ROLES = {
    "instructor",
    "chief_flight_instructor",
    "training_coordinator",
    "institution_admin",
    "platform_admin",
}

#: Roles that may put their name to an endorsement. A subset question: an
#: endorsement is an instruction-authority act, so coordinators/admins
#: (operational) and instructional roles (instructor, CFI) sign, while a
#: student never does — enforced by requiring a role here.
SIGNER_ROLES = {
    "instructor",
    "chief_flight_instructor",
    "training_coordinator",
    "institution_admin",
    "platform_admin",
}


def is_training_staff(user) -> bool:
    return bool(
        user and user.is_authenticated and user.role in TRAINING_STAFF_ROLES
    )


def may_sign_endorsements(user) -> bool:
    return bool(
        user and user.is_authenticated and user.role in SIGNER_ROLES
    )


def can_view_record(user, student) -> bool:
    """The read rule: your own record, or any record if you are staff."""
    if not (user and user.is_authenticated):
        return False
    if student is None:
        return False
    if user.pk == student.pk:
        return True
    return is_training_staff(user)


def can_edit_records(user) -> bool:
    """Who may add/alter flight history that is not their own."""
    return is_training_staff(user)


def hours_summary(student, *, kind: str | None = None):
    """Hours by type and by category — the regulator's first question.

    Aggregated in SQL (``Sum``) rather than in Python: a student with 400
    log rows should not pull 400 rows over the wire to add them up.

    ``kind`` narrows the whole answer to one category ("simulator"), which
    is how the Sprint 15 simulator fleet reads it instead of writing a
    fourth aggregation of the same column.
    """
    from aviation.models import FlightLogEntry

    qs = FlightLogEntry.objects.filter(student=student)
    if kind:
        qs = qs.filter(kind=kind)

    def _total(**filters):
        row = qs.filter(**filters).aggregate(
            minutes=Sum("duration_minutes"), count=Count("id")
        )
        return {
            "hours": round((row["minutes"] or 0) / 60.0, 2),
            "count": row["count"],
        }

    by_type = []
    for row in (
        qs.values("aircraft_type_id", "aircraft_type__code")
        .annotate(
            minutes=Sum("duration_minutes"),
            count=Count("id"),
        )
        .order_by("aircraft_type__code")
    ):
        by_type.append({
            "aircraft_type_id": row["aircraft_type_id"],
            "code": row["aircraft_type__code"],
            "hours": round((row["minutes"] or 0) / 60.0, 2),
            "count": row["count"],
        })

    return {
        "total": _total(),
        "by_kind": {
            "flight": _total(kind="flight"),
            "simulator": _total(kind="simulator"),
        },
        "by_time_of_day": {
            "day": _total(time_of_day="day"),
            "night": _total(time_of_day="night"),
        },
        "by_conditions": {
            "vfr": _total(conditions="vfr"),
            "imc": _total(conditions="imc"),
        },
        "by_type": by_type,
    }


def signature_status(endorsements):
    """Summarise signature integrity for a set of endorsements."""
    total = len(endorsements)
    verified = sum(1 for e in endorsements if e.verify())
    return {
        "total": total,
        "verified": verified,
        "invalid": total - verified,
        "all_valid": verified == total,
    }


def build_training_record(student, viewer=None):
    """The single traceable record (Sprint 8 acceptance criterion).

    Everything an authority needs about one student, in one payload:
    identity, hours, checks, endorsements (with signature status), type
    certificates and progression history. Rows are serialized through the
    same DRF serializers the list endpoints use, so the record cannot drift
    from what users see day-to-day.
    """
    from rest_framework.test import APIRequestFactory

    from aviation.api_serializers import (
        AircraftTypeCertificateSerializer,
        FlightLogEntrySerializer,
        InstructorEndorsementSerializer,
        ProgressionRecordSerializer,
        TrainingCheckSerializer,
    )
    from aviation.models import (
        AircraftTypeCertificate,
        FlightLogEntry,
        InstructorEndorsement,
        ProgressionRecord,
        TrainingCheck,
    )

    # The serializers render ``avatar_url`` and ``get_full_name`` through the
    # request; none of them actually need one, but DRF requires the key.
    context = {"request": APIRequestFactory().get("")}

    def _serialize(model, serializer_cls, rows):
        return serializer_cls(rows, many=True, context=context).data

    entries = FlightLogEntry.objects.filter(student=student).select_related(
        "aircraft_type", "instructor", "stage", "created_by"
    )
    checks = TrainingCheck.objects.filter(student=student).select_related(
        "aircraft_type", "stage", "examiner", "created_by"
    )
    endorsements = list(
        InstructorEndorsement.objects.filter(student=student).select_related(
            "instructor", "flight_log", "training_check"
        )
    )
    certificates = AircraftTypeCertificate.objects.filter(
        pilot=student
    ).select_related("aircraft_type", "recorded_by")
    progression = ProgressionRecord.objects.filter(student=student).select_related(
        "stage__syllabus", "student", "waiver", "entered_by"
    )

    return {
        "student": {
            "id": student.id,
            "email": student.email,
            "name": student.get_full_name(),
            "role": student.role,
        },
        "hours": hours_summary(student),
        "entries": _serialize(FlightLogEntry, FlightLogEntrySerializer, entries),
        "checks": _serialize(TrainingCheck, TrainingCheckSerializer, checks),
        "endorsements": _serialize(
            InstructorEndorsement, InstructorEndorsementSerializer, endorsements
        ),
        "type_certificates": _serialize(
            AircraftTypeCertificate, AircraftTypeCertificateSerializer,
            certificates,
        ),
        "progression": _serialize(
            ProgressionRecord, ProgressionRecordSerializer, progression
        ),
        "signature_status": signature_status(endorsements),
        "generated_at": timezone.now(),
        "viewer": getattr(viewer, "id", None),
    }
