"""
REST API for the aviation training module (Sprints 7–8).

Endpoints (tenant-scoped, mounted under /api/):

  GET/POST           /api/aviation/syllabi/
  GET/PATCH/DELETE   /api/aviation/syllabi/{id}/
  GET/POST           /api/aviation/syllabus-versions/
  POST               /api/aviation/syllabus-versions/{id}/submit/
  POST               /api/aviation/syllabus-versions/{id}/approve/
  POST               /api/aviation/syllabus-versions/{id}/publish/
  GET/POST           /api/aviation/stages/
  GET                /api/aviation/stages/{id}/prerequisite_check/?student=
  GET/POST           /api/aviation/progressions/
  POST               /api/aviation/progressions/enter/      (enforced path)
  GET/POST           /api/aviation/stage-waivers/
  GET/POST           /api/aviation/aircraft-types/
  GET/POST           /api/aviation/type-certificates/
  GET                /api/aviation/type-certificates/can_act/?pilot=&aircraft_type=

  Sprint 8 — flight & simulator training records:
  GET/POST           /api/aviation/flight-logs/
  POST               /api/aviation/flight-logs/sync/         (offline capture, idempotent)
  GET                /api/aviation/training-records/{student_id}/   (single traceable record)
  GET/POST           /api/aviation/training-checks/
  GET/POST           /api/aviation/endorsements/

  Sprint 9 — CBTA (competency-based training & assessment):
  GET/POST           /api/aviation/competency-frameworks/
  POST               /api/aviation/competency-frameworks/import_easa_100ksa/
  GET                /api/aviation/competency-frameworks/{id}/progress/?student=
  GET                /api/aviation/competency-frameworks/{id}/report/?student=
  GET/POST           /api/aviation/competency-assessments/

Authority model: syllabus authoring and stage management need
COURSE_CREATE-or-SCHEDULE_MANAGE (program owners), progression entries need
SCHEDULE_MANAGE or teaching staff, waivers need an approver role (validated
in the serializer AND the service), certificates need SCHEDULE_MANAGE or
training staff. Sprint 8: a student sees only their own training record and
may log entries for themselves; training staff see and manage everyone's;
endorsements are signed only by instruction-authority roles and are
immutable once signed.
"""

import contextlib

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from aviation.api_serializers import (
    AircraftTypeCertificateSerializer,
    AircraftTypeSerializer,
    CompetencyAssessmentSerializer,
    CompetencyFrameworkSerializer,
    FlightLogEntrySerializer,
    InstructorEndorsementSerializer,
    ProgressionRecordSerializer,
    StageWaiverSerializer,
    SyllabusSerializer,
    SyllabusVersionSerializer,
    TrainingCheckSerializer,
    TrainingStageSerializer,
)
from aviation.models import (
    AircraftType,
    AircraftTypeCertificate,
    CompetencyAssessment,
    CompetencyFramework,
    FlightLogEntry,
    InstructorEndorsement,
    ProgressionRecord,
    StageWaiver,
    Syllabus,
    SyllabusVersion,
    TrainingCheck,
    TrainingStage,
)
from aviation.services.cbta import (
    build_competency_report,
    competency_progress,
    import_easa_100ksa,
    may_grade,
)
from aviation.services.institutions import resolve_write_institution
from aviation.services.progression import (
    PrerequisiteError,
    check_prerequisites,
    enter_stage,
)
from aviation.services.training_record import (
    build_training_record,
    can_edit_records,
    can_view_record,
    may_sign_endorsements,
)
from aviation.services.type_certificates import can_act_on_type
from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, require_perm

#: System roles that may author syllabi/stages — the Part VII "owners of the
#: training program" set. Instructors read; coordinators/admins author.
PROGRAM_AUTHOR_ROLES = {
    Permission.COURSE_CREATE,
    Permission.SCHEDULE_MANAGE,
}


def _audit(action: str, target_type: str, target_id, actor, **metadata) -> None:
    with contextlib.suppress(Exception):
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )


from rest_framework.permissions import BasePermission


class RequireSystemPerm(BasePermission):
    """DRF permission-class form of ``rbac.require_perm``.

    ``require_perm`` decorates *functions*; inside ``get_permissions`` we need
    a class instance. Same deny message, same engine.
    """

    def __init__(self, permission: Permission):
        self.permission = permission
        super().__init__()

    def has_permission(self, request, view) -> bool:
        from core_platform.rbac import has_permission

        user = request.user
        return bool(user and user.is_authenticated and has_permission(user, self.permission))


def schedule_manage():
    return RequireSystemPerm(Permission.SCHEDULE_MANAGE)


class MayGrade(BasePermission):
    """CBTA grading authority (mirrors Sprint 8 endorsement signers).

    A permission class, not a perform_create check, so a non-grader gets
    403 BEFORE serializer validation — the refusal is an authorization
    answer, not a validation answer.
    """

    message = (
        "Only instructors, chief flight instructors, coordinators or "
        "administrators may record competency assessments."
    )

    def has_permission(self, request, view) -> bool:
        return may_grade(request.user)


class ProgramAuthorOrScheduler(BasePermission):
    """Authoring a syllabus/stage is the catalogue question again: who may
    add a training program to the institution's offer. COURSE_CREATE (the
    catalogue roles) or SCHEDULE_MANAGE (training coordinators) — either
    suffices."""

    message = "Only program owners (course.create or schedule.manage) may author training programs."

    def has_permission(self, request, view) -> bool:
        from core_platform.rbac import has_permission

        user = request.user
        return bool(
            user
            and user.is_authenticated
            and (
                has_permission(user, Permission.COURSE_CREATE)
                or has_permission(user, Permission.SCHEDULE_MANAGE)
            )
        )


class SyllabusViewSet(viewsets.ModelViewSet):
    """CRUD for syllabi; authoring restricted to program-owner roles."""

    queryset = Syllabus.objects.select_related("institution", "program").all()
    serializer_class = SyllabusSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        # Authoring is the catalogue question again: who may add a training
        # program to the institution's offer.
        return [ProgramAuthorOrScheduler()]

    def perform_create(self, serializer):
        syllabus = serializer.save(created_by=self.request.user)
        _audit(
            "aviation.syllabus_created",
            "syllabus",
            syllabus.id,
            self.request.user,
            code=syllabus.code,
        )


class SyllabusVersionViewSet(viewsets.ModelViewSet):
    """Syllabus versions + the submit/approve/publish workflow."""

    queryset = SyllabusVersion.objects.select_related(
        "syllabus", "submitted_by", "approved_by"
    ).all()
    serializer_class = SyllabusVersionSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [schedule_manage()]

    # -- Workflow transitions ------------------------------------------------

    @action(detail=True, methods=["post"])
    @require_perm(Permission.SCHEDULE_MANAGE)
    def submit(self, request, pk=None):
        version = self.get_object()
        if version.state != "draft":
            return Response(
                {"detail": f"Only draft versions can be submitted (state: {version.state})."},
                status=status.HTTP_409_CONFLICT,
            )
        version.state = "submitted"
        version.submitted_by = request.user
        version.submitted_at = timezone.now()
        version.save(update_fields=["state", "submitted_by", "submitted_at"])
        _audit(
            "aviation.syllabus_submitted",
            "syllabus_version",
            version.id,
            request.user,
            version_number=version.version_number,
        )
        return Response(self.get_serializer(version).data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.SCHEDULE_MANAGE)
    def approve(self, request, pk=None):
        version = self.get_object()
        if version.state != "submitted":
            return Response(
                {"detail": "Only submitted versions can be approved."},
                status=status.HTTP_409_CONFLICT,
            )
        if version.submitted_by_id == request.user.id:
            # Segregation of duties: the author of a change does not approve
            # their own submission. An auditor will look for exactly this.
            return Response(
                {"detail": "The submitting user cannot approve their own submission."},
                status=status.HTTP_403_FORBIDDEN,
            )
        version.state = "approved"
        version.approved_by = request.user
        version.approved_at = timezone.now()
        version.save(update_fields=["state", "approved_by", "approved_at"])
        _audit("aviation.syllabus_approved", "syllabus_version", version.id, request.user)
        return Response(self.get_serializer(version).data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.SCHEDULE_MANAGE)
    def publish(self, request, pk=None):
        version = self.get_object()
        if version.state != "approved":
            return Response(
                {"detail": "Only approved versions can be published."},
                status=status.HTTP_409_CONFLICT,
            )
        if not version.effective_from:
            return Response(
                {"detail": "Set effective_from before publishing."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Publishing supersedes: the previous published version is retired
        # and stamped, never deleted (module docstring's audit rule).
        previous = SyllabusVersion.objects.filter(
            syllabus=version.syllabus,
            state="published",
        ).exclude(pk=version.pk)
        now = timezone.now()
        previous.update(state="retired", superseded_at=now)
        version.state = "published"
        version.published_at = now
        version.save(update_fields=["state", "published_at"])
        _audit(
            "aviation.syllabus_published",
            "syllabus_version",
            version.id,
            request.user,
            version_number=version.version_number,
            superseded=[v.id for v in previous],
        )
        return Response(self.get_serializer(version).data)


class TrainingStageViewSet(viewsets.ModelViewSet):
    """CRUD for training stages (authoring restricted)."""

    queryset = (
        TrainingStage.objects.select_related("syllabus")
        .prefetch_related("prerequisites", "courses")
        .all()
    )
    serializer_class = TrainingStageSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve", "prerequisite_check"):
            return [IsAuthenticated()]
        return [schedule_manage()]

    @action(detail=True, methods=["get"])
    def prerequisite_check(self, request, pk=None):
        """GET /stages/{id}/prerequisite_check/?student=N — the audit view."""
        stage = self.get_object()
        student_id = request.query_params.get("student")
        if not student_id:
            return Response(
                {"detail": "student query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from accounts.models.custom_user import CustomUser

        student = get_object_or_404(CustomUser, pk=student_id)
        check = check_prerequisites(student, stage)
        return Response(
            {
                "stage": str(stage),
                "satisfied": check.satisfied,
                "met": check.met,
                "unmet": check.unmet,
                "waiver_required": not check.satisfied,
            }
        )


class ProgressionViewSet(viewsets.mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """Read progression records; entries go through the two write paths:

    * POST /progressions/enter/ — the ENFORCED path (prerequisite checks run;
      409 with the unmet list when they fail);
    * POST /progressions/ — the WAIVER path only (the serializer rejects
      anything not carrying a waiver, so there is no unaudited bypass).
    """

    queryset = ProgressionRecord.objects.select_related(
        "student", "stage__syllabus", "waiver", "entered_by"
    ).all()
    serializer_class = ProgressionRecordSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        student_id = self.request.query_params.get("student")
        if student_id:
            qs = qs.filter(student_id=student_id)
        stage_id = self.request.query_params.get("stage")
        if stage_id:
            qs = qs.filter(stage_id=stage_id)
        return qs

    def get_permissions(self):
        # Writes (waiver-path create) need SCHEDULE_MANAGE; /enter/ checks its
        # own permission inside the action decorator.
        if self.action == "create":
            return [schedule_manage()]
        return [IsAuthenticated()]

    @action(detail=False, methods=["post"])
    @require_perm(Permission.SCHEDULE_MANAGE)
    def enter(self, request):
        """POST /progressions/enter/ — the ENFORCED path.

        Runs prerequisite checks server-side; refuses with the unmet list.
        {"student": N, "stage": M}
        """
        student_id = request.data.get("student")
        stage_id = request.data.get("stage")
        if not student_id or not stage_id:
            return Response(
                {"detail": "student and stage are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from accounts.models.custom_user import CustomUser

        student = get_object_or_404(CustomUser, pk=student_id)
        stage = get_object_or_404(TrainingStage, pk=stage_id)
        try:
            record = enter_stage(student=student, stage=stage, actor=request.user)
        except PrerequisiteError as exc:
            return Response(
                {"detail": str(exc), "unmet": exc.missing, "waiver_required": exc.waiver_required},
                status=status.HTTP_409_CONFLICT,
            )
        _audit(
            "training.stage_entered",
            "progression_record",
            record.id,
            request.user,
            student_id=student.id,
            stage_id=stage.id,
            entered_via=record.entered_via,
        )
        return Response(
            ProgressionRecordSerializer(record).data,
            status=status.HTTP_201_CREATED,
        )

    def perform_create(self, serializer):
        record = serializer.save(entered_by=self.request.user)
        _audit(
            "training.stage_entered_waived",
            "progression_record",
            record.id,
            self.request.user,
            student_id=record.student_id,
            stage_id=record.stage_id,
            waiver_id=record.waiver_id,
        )


class StageWaiverViewSet(viewsets.ModelViewSet):
    """Audited prerequisite waivers (training staff only)."""

    queryset = StageWaiver.objects.select_related("student", "stage__syllabus", "approved_by").all()
    serializer_class = StageWaiverSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [schedule_manage()]

    def perform_create(self, serializer):
        waiver = serializer.save(approved_by=self.request.user)
        _audit(
            "training.stage_waiver_granted",
            "stage_waiver",
            waiver.id,
            self.request.user,
            student_id=waiver.student_id,
            stage_id=waiver.stage_id,
            reason=waiver.reason[:200],
        )


class AircraftTypeViewSet(viewsets.ModelViewSet):
    """CRUD for aircraft types flown by the operator."""

    queryset = AircraftType.objects.select_related("institution").all()
    serializer_class = AircraftTypeSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [schedule_manage()]


class TypeCertificateViewSet(viewsets.ModelViewSet):
    """A pilot's aircraft type certificates + the scheduling gate probe."""

    queryset = AircraftTypeCertificate.objects.select_related(
        "pilot", "aircraft_type", "recorded_by"
    ).all()
    serializer_class = AircraftTypeCertificateSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve", "can_act"):
            return [IsAuthenticated()]
        return [schedule_manage()]

    def get_queryset(self):
        qs = super().get_queryset()
        pilot_id = self.request.query_params.get("pilot")
        if pilot_id:
            qs = qs.filter(pilot_id=pilot_id)
        type_id = self.request.query_params.get("aircraft_type")
        if type_id:
            qs = qs.filter(aircraft_type_id=type_id)
        return qs

    def perform_create(self, serializer):
        cert = serializer.save(recorded_by=self.request.user)
        _audit(
            "aviation.type_certificate_recorded",
            "type_certificate",
            cert.id,
            self.request.user,
            pilot_id=cert.pilot_id,
            aircraft_type_id=cert.aircraft_type_id,
            expires_on=str(cert.expires_on or ""),
        )

    @action(detail=False, methods=["get"], url_path="can_act")
    def can_act(self, request):
        """GET /type-certificates/can_act/?pilot=N&aircraft_type=M

        The gate Sprint 10's scheduler consults. 200 with
        {"can_act": false, "reason": ...} rather than 403: a scheduling
        refusal is *data*, not an authorization failure.
        """
        pilot_id = request.query_params.get("pilot")
        type_id = request.query_params.get("aircraft_type")
        if not pilot_id or not type_id:
            return Response(
                {"detail": "pilot and aircraft_type are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from accounts.models.custom_user import CustomUser

        pilot = get_object_or_404(CustomUser, pk=pilot_id)
        aircraft_type = get_object_or_404(AircraftType, pk=type_id)
        ok, reason = can_act_on_type(pilot, aircraft_type)
        return Response(
            {
                "can_act": ok,
                "reason": reason,
                "aircraft_type": aircraft_type.code,
            }
        )


# ---------------------------------------------------------------------------
# Sprint 8 — flight & simulator training records
# ---------------------------------------------------------------------------


class FlightLogEntryViewSet(viewsets.ModelViewSet):
    """Digital flight log (flight + simulator sessions).

    A student may log their own entries; training staff may log for anyone.
    Signed-off entries reject fact edits at both the serializer and the
    model layer — the endorsement lock.
    """

    queryset = FlightLogEntry.objects.select_related(
        "student", "instructor", "aircraft_type", "stage", "created_by"
    ).all()
    serializer_class = FlightLogEntrySerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve", "sync"):
            return [IsAuthenticated()]
        return [IsAuthenticated()]  # object-level rules below decide

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not can_edit_records(user):
            # A non-staff member sees only their own log.
            qs = qs.filter(student=user)
        else:
            student_id = self.request.query_params.get("student")
            if student_id:
                qs = qs.filter(student_id=student_id)
        aircraft_type = self.request.query_params.get("aircraft_type")
        if aircraft_type:
            qs = qs.filter(aircraft_type_id=aircraft_type)
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        if not can_edit_records(user):
            # Students may only write their own log rows.
            serializer.save(created_by=user, student=user)
        else:
            serializer.save(created_by=user)
        entry = serializer.instance
        _audit(
            "aviation.flight_log_recorded",
            "flight_log_entry",
            entry.id,
            user,
            student_id=entry.student_id,
            kind=entry.kind,
            duration_minutes=entry.duration_minutes,
            client_uuid=str(entry.client_uuid),
        )

    @action(detail=False, methods=["post"], url_path="sync")
    def sync(self, request):
        """POST /flight-logs/sync/ — offline capture replay (idempotent).

        Body: {"entries": [ {...}, ... ]} — each row carries the
        ``client_uuid`` the device generated offline. Rows already known are
        reported as "duplicate" and skipped; new rows are created. A retried
        sync therefore never duplicates a flight, which is the whole point.
        """
        items = request.data.get("entries")
        if not isinstance(items, list):
            return Response(
                {"detail": 'Body must be {"entries": [...]}'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        created, duplicated, failed = [], [], []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                failed.append({"index": i, "errors": ["not an object"]})
                continue
            client_uuid = item.get("client_uuid")
            existing = None
            if client_uuid:
                existing = FlightLogEntry.objects.filter(client_uuid=client_uuid).first()
            if existing:
                duplicated.append(
                    {"index": i, "id": existing.id, "client_uuid": str(existing.client_uuid)}
                )
                continue
            s = FlightLogEntrySerializer(data=item, context={"request": request})
            if s.is_valid():
                user = request.user
                if not can_edit_records(user):
                    s.save(created_by=user, student=user, source="offline")
                else:
                    s.save(created_by=user, source="offline")
                entry = s.instance
                _audit(
                    "aviation.flight_log_synced",
                    "flight_log_entry",
                    entry.id,
                    user,
                    student_id=entry.student_id,
                    client_uuid=str(entry.client_uuid),
                )
                created.append({"index": i, "id": entry.id, "client_uuid": str(entry.client_uuid)})
            else:
                failed.append({"index": i, "errors": s.errors})
        return Response(
            {"created": created, "duplicated": duplicated, "failed": failed},
            status=status.HTTP_200_OK,
        )


class TrainingCheckViewSet(viewsets.ModelViewSet):
    """Stage / proficiency / line checks with results and remarks."""

    queryset = TrainingCheck.objects.select_related(
        "student", "stage", "aircraft_type", "examiner", "created_by"
    ).all()
    serializer_class = TrainingCheckSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAuthenticated()]  # object-level rules below decide

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not can_edit_records(user):
            qs = qs.filter(student=user)
        else:
            student_id = self.request.query_params.get("student")
            if student_id:
                qs = qs.filter(student_id=student_id)
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        if not can_edit_records(user):
            serializer.save(created_by=user, student=user, examiner=user)
        else:
            serializer.save(created_by=user)
        check = serializer.instance
        _audit(
            "aviation.training_check_recorded",
            "training_check",
            check.id,
            user,
            student_id=check.student_id,
            check_type=check.check_type,
            result=check.result,
        )


class InstructorEndorsementViewSet(viewsets.mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """Instructor endorsements with electronic signatures.

    Create + read only, by design: a signed endorsement is immutable (model
    ``clean`` and the serializer both refuse edits). Signers must hold an
    instruction-authority role; the student being endorsed can never sign.
    """

    queryset = InstructorEndorsement.objects.select_related(
        "student", "instructor", "flight_log", "training_check"
    ).all()
    serializer_class = InstructorEndorsementSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action == "create":
            return [IsAuthenticated()]
        return [IsAuthenticated()]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not can_edit_records(user):
            qs = qs.filter(student=user)
        else:
            student_id = self.request.query_params.get("student")
            if student_id:
                qs = qs.filter(student_id=student_id)
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        if not may_sign_endorsements(user):
            # Fail closed: the signature must come from an instruction role.
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Only instructors, chief flight instructors, coordinators or "
                "administrators may sign endorsements."
            )
        # The signer is ALWAYS the caller — never a body-supplied id. That is
        # the "signer identity" half of the e-signature requirement.
        endorsement = serializer.save(instructor=user)
        _audit(
            "aviation.endorsement_signed",
            "instructor_endorsement",
            endorsement.id,
            user,
            student_id=endorsement.student_id,
            endorsement_type=endorsement.endorsement_type,
            signature_method=endorsement.signature_method,
        )


class TrainingRecordViewSet(viewsets.ViewSet):
    """GET /training-records/{student_id}/ — the single traceable record.

    Your own record, or anyone's if you are training staff. Everyone else
    gets a 403 — the read rule in ``services.training_record`` is the only
    place that decides, so the API, the export and the tests cannot drift.
    """

    permission_classes = [IsAuthenticated]

    def retrieve(self, request, pk=None):
        from accounts.models.custom_user import CustomUser

        student = get_object_or_404(CustomUser, pk=pk)
        if not can_view_record(request.user, student):
            return Response(
                {"detail": "You do not have access to this training record."},
                status=status.HTTP_403_FORBIDDEN,
            )
        record = build_training_record(student, viewer=request.user)
        _audit(
            "aviation.training_record_viewed",
            "training_record",
            student.id,
            request.user,
            viewer_is_student=(request.user.id == student.id),
        )
        return Response(record)


# ---------------------------------------------------------------------------
# Sprint 9 — CBTA
# ---------------------------------------------------------------------------


class CompetencyFrameworkViewSet(viewsets.ReadOnlyModelViewSet):
    """Read + import competency frameworks.

    Import is a service call (``import_easa_100ksa``) exposed as an action:
    it versions, supersedes and seeds the reference EASA Area 100 KSA
    framework atomically. Hand-editing framework rows via the API is
    deliberately not offered — amendments come in as a new version through
    the import path (or management commands later).
    """

    queryset = (
        CompetencyFramework.objects.select_related(
            "institution", "stage_gate", "based_on", "created_by"
        )
        .prefetch_related("competencies__observable_behaviours")
        .all()
    )
    serializer_class = CompetencyFrameworkSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("active") in ("1", "true"):
            qs = qs.filter(is_active=True)
        return qs

    @action(detail=False, methods=["post"], url_path="import_easa_100ksa")
    def import_easa_100ksa_view(self, request):
        """POST /competency-frameworks/import_easa_100ksa/

        Body (optional): {"stage_gate": <TrainingStage id>, "institution":
        <Institution id>}. Program-owner or scheduler authority —
        importing a framework is authoring the institution's competency
        offer, same gate as syllabus authoring. ``institution`` matters
        when a tenant runs several schools: the framework belongs to one
        of them, so without it the tenant's first institution is used.
        """
        from core_platform.rbac import has_permission

        user = request.user
        if not (
            has_permission(user, Permission.COURSE_CREATE)
            or has_permission(user, Permission.SCHEDULE_MANAGE)
        ):
            return Response(
                {"detail": "Only program owners may import competency frameworks."},
                status=status.HTTP_403_FORBIDDEN,
            )
        stage_gate = None
        gate_id = request.data.get("stage_gate")
        if gate_id:
            stage_gate = get_object_or_404(TrainingStage, pk=gate_id)
        institution = resolve_write_institution(
            explicit_id=(
                request.data.get("institution") or request.query_params.get("institution")
            ),
            refusal="No institution exists to import into.",
        )
        framework = import_easa_100ksa(institution=institution, actor=user, stage_gate=stage_gate)
        _audit(
            "aviation.cbta_framework_imported",
            "competency_framework",
            framework.id,
            user,
            code=framework.code,
            version=framework.version,
        )
        return Response(
            self.get_serializer(framework).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["get"])
    def progress(self, request, pk=None):
        """GET /competency-frameworks/{id}/progress/?student=N

        The per-competency dashboard payload: OB averages, standard verdict.
        Students may read their own; staff may read anyone's.
        """
        from accounts.models.custom_user import CustomUser

        framework = self.get_object()
        student_id = request.query_params.get("student")
        if not student_id:
            return Response(
                {"detail": "student query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        student = get_object_or_404(CustomUser, pk=student_id)
        if not can_view_record(request.user, student):
            return Response(
                {"detail": "You do not have access to this student's competency progress."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(competency_progress(student, framework))

    @action(detail=True, methods=["get"], url_path="report")
    def report(self, request, pk=None):
        """GET /competency-frameworks/{id}/report/?student=N

        The Competency Progress Report (§5.1): grading scale + progression
        status in one JSON document (PDF renderer lands in Phase 4).
        """
        from accounts.models.custom_user import CustomUser

        framework = self.get_object()
        student_id = request.query_params.get("student")
        if not student_id:
            return Response(
                {"detail": "student query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        student = get_object_or_404(CustomUser, pk=student_id)
        if not can_view_record(request.user, student):
            return Response(
                {"detail": "You do not have access to this student's competency report."},
                status=status.HTTP_403_FORBIDDEN,
            )
        report = build_competency_report(student, framework, viewer=request.user)
        _audit(
            "aviation.cbta_report_exported",
            "competency_report",
            framework.id,
            request.user,
            student_id=student.id,
        )
        return Response(report)


class CompetencyAssessmentViewSet(viewsets.mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """Session grading: one row per observed behaviour.

    Create + read only — a recorded grade is history, corrections are new
    rows (the dashboard aggregates latest-per-OB). Grading authority mirrors
    Sprint 8 endorsements: instruction-authority roles only, never the
    student themselves.
    """

    queryset = CompetencyAssessment.objects.select_related(
        "student",
        "instructor",
        "observable_behaviour__competency__framework",
        "level__scale",
        "flight_log",
        "training_check",
    ).all()
    serializer_class = CompetencyAssessmentSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action == "create":
            return [MayGrade()]
        return [IsAuthenticated()]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not can_edit_records(user):
            qs = qs.filter(student=user)
        else:
            student_id = self.request.query_params.get("student")
            if student_id:
                qs = qs.filter(student_id=student_id)
        framework_id = self.request.query_params.get("framework")
        if framework_id:
            qs = qs.filter(observable_behaviour__competency__framework_id=framework_id)
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        if not may_grade(user):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Only instructors, chief flight instructors, coordinators or "
                "administrators may record competency assessments."
            )
        # The grader is ALWAYS the caller — grading on someone else's behalf
        # would break the "instructor assessment prompts at the point of
        # grading" requirement.
        assessment = serializer.save(instructor=user)
        _audit(
            "aviation.cbta_assessment_recorded",
            "competency_assessment",
            assessment.id,
            user,
            student_id=assessment.student_id,
            ob_code=assessment.observable_behaviour.code,
            level=assessment.level.value,
        )
