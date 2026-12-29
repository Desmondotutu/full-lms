"""
DRF ViewSets for Academic models (TG-2.2, TG-2.3, TG-2.4, TG-2.5).

All endpoints are deny-by-default — each action is decorated with the
appropriate RBAC permission via @require_perm.
"""
from decimal import Decimal
import logging

from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, Subquery
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.api.serializers import avatar_url_for
from rest_framework import status, viewsets, filters
from rest_framework.views import APIView
from rest_framework.response import Response as DRFResponse
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from academic.models import (
    Course, CourseOffering, CourseModule, ContentItem, ContentBlock, CourseVersion,
    CourseFavorite,
    Enrollment, AddDropRequest,
    AssessmentComponent, ScoreEntry, GradeRecord,
    GradingScale, GradePoint,
    Institution, Department, Program,
    AcademicSession, Term,
)
from accounts.models.custom_user import CustomUser
from academic.models.gradebook import GradeCalculator
from academic.services.enrollment_service import EnrollmentService
from academic.api.phase_f_views import OfferingFreezeMixin
from academic.api.course_access_permissions import (
    IsCourseMember,
    require_course_perm,
    restrict_to_member_courses,
)
from academic.services.course_access import can_create_courses, can_delete_courses
from core_platform.audit import AuditEventAction, AuditLogger
from core_platform.ferpa_guard import (
    guard_record_access, guard_record_bulk_access,
    guard_record_export,
)
from core_platform.rbac import (
    AuthContext,
    Permission,
    PolicyViolation,
    authorize,
    effective_system_roles,
    has_permission,
    require_perm,
)
from core_platform.tenant_context import get_current_tenant_schema

from .course_serializers import (
    CourseSerializer, CourseListSerializer, CourseOfferingSerializer,
    CourseModuleSerializer, ContentItemSerializer, CourseVersionSerializer,
    ContentBlockSerializer,
)
from .enrollment_serializers import EnrollmentSerializer, AddDropRequestSerializer
from .gradebook_serializers import (
    AssessmentComponentSerializer, ScoreEntrySerializer,
    GradeRecordSerializer, GradingScaleSerializer, GradePointSerializer,
)

logger = logging.getLogger(__name__)


def _guard_sensitive_read(request):
    """Frequency guard for sensitive gradebook list reads.

    A ``?student_id=`` filter targets one student's records
    (full per-student guard, like the education-record
    endpoints); any other list is a bulk read spanning
    many students, so only the actor's budget applies.
    """
    student_id = request.query_params.get("student_id")
    if student_id:
        student = CustomUser.objects.filter(id=student_id).first()
        if student is not None:
            return (
                guard_record_access(
                    request.user, student, request),
                student,
            )
    return guard_record_bulk_access(request.user, request), None


def _audit_sensitive_read(
    *, actor, target_user, record_type, scope,
    frequency, **extra,
):
    """Record a FERPA-style access event for a sensitive
    student-data read (gradebook, transcript, progress).

    The event carries the guard's access-frequency
    counters, and logging must never break the read —
    same contract as the education-record pipeline
    (academic.api.education_record_views).
    """
    try:
        AuditLogger().log(
            actor=actor,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_type="user",
            target_id=(
                target_user.id if target_user is not None
                else actor.id
            ),
            metadata={
                "record_type": record_type,
                "scope": scope,
                "access_frequency": frequency,
                **extra,
            },
        )
    except Exception:
        logger.debug(
            "sensitive-read audit failed for %s",
            record_type, exc_info=True,
        )


# ---------------------------------------------------------------------------
# Course Catalog ViewSets (TG-2.2)
# ---------------------------------------------------------------------------

class CourseViewSet(viewsets.ModelViewSet):
    """CRUD for Course objects. List uses compact serializer.

    The catalogue stays open to any authenticated user by design — students
    browse before they enroll — but the *content* endpoints (modules, items,
    announcements, gradebook) are membership-gated in their own viewsets.
    """
    queryset = Course.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["code", "title", "description"]
    ordering_fields = ["code", "title", "created_at"]
    ordering = ["code"]

    def get_serializer_class(self):
        if self.action == "list":
            return CourseListSerializer
        return CourseSerializer

    def get_queryset(self):
        """Prefetch the offerings the list card renders from.

        ``to_attr="card_offerings"`` is what
        ``CourseListSerializer.PREFETCH_ATTR`` reads, so the banner/section
        fields cost no extra queries on a 500-course page.
        """
        qs = super().get_queryset()
        if self.action == "list":
            # program_code/program_name on the card serializer (P3 A9).
            qs = qs.select_related("program", "department", "institution")
            qs = qs.prefetch_related(
                Prefetch(
                    "offerings",
                    queryset=CourseOffering.objects.select_related("term")
                    .order_by("-updated_at"),
                    to_attr="card_offerings",
                )
            )
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if getattr(self.request, "user", None) and self.request.user.is_authenticated:
            ctx["favorite_course_ids"] = set(
                CourseFavorite.objects.filter(user=self.request.user)
                .values_list("course_id", flat=True)
            )
            # Enrolled/teaching course ids so catalogue cards for closed
            # courses stay openable by their members.
            from academic.models import Enrollment
            from academic.models.teaching import TeachingAssignment
            member_ids = set(
                Enrollment.objects.filter(
                    student=self.request.user, status="active",
                ).values_list("course_offering__course_id", flat=True)
            )
            member_ids |= set(
                TeachingAssignment.objects.filter(user=self.request.user)
                .values_list("offering__course_id", flat=True)
            )
            member_ids |= set(
                CourseOffering.objects.filter(instructor=self.request.user)
                .values_list("course_id", flat=True)
            )
            ctx["member_course_ids"] = member_ids
        return ctx

    @action(detail=True, methods=["post", "delete"], url_path="favorite")
    def favorite(self, request, pk=None):
        """POST/DELETE /api/courses/{id}/favorite/ — the catalogue star
        toggle (Global Views spec §4). Favorited courses list under
        ``Favorites`` first and persist per user."""
        if request.method == "POST":
            CourseFavorite.objects.get_or_create(user=request.user, course_id=pk)
            return Response({"favorited": True})
        deleted, _ = CourseFavorite.objects.filter(
            user=request.user, course_id=pk,
        ).delete()
        return Response({"favorited": False, "removed": bool(deleted)})

    @action(detail=True, methods=["post"])
    def self_enroll(self, request, pk=None):
        """
        POST /api/offerings/{id}/self_enroll/ — direct student enrollment
        (Blackboard parity row #12). Body: {"access_code": "…"} when the
        offering requires one.
        """
        from academic.services.self_enrollment_service import self_enroll
        from django.core.exceptions import ValidationError as DjangoValidationError

        offering = self.get_object()
        try:
            enrollment = self_enroll(
                offering=offering,
                student=request.user,
                access_code=request.data.get("access_code", ""),
            )
        except DjangoValidationError as exc:
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response(
            {"detail": "Enrolled.", "enrollment_id": enrollment.id},
            status=status.HTTP_201_CREATED,
        )

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    def _not_catalogue_manager(self, request, action: str, code: str = ""):
        return Response(
            {
                "detail": (
                    f"Only an administrator can {action} a course in the "
                    f"catalogue{': ' + code if code else ''}. Course staff "
                    "author modules and content inside a course; the course "
                    "record itself is managed by a Course Admin or "
                    "administrator."
                ),
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    def create(self, request, *args, **kwargs):
        """POST /api/courses/ — add a course to the catalogue.

        Two gates, not one. ``authorize(COURSE_CREATE)`` still runs, so the
        tenant's ``allow_instructor_course_creation`` feature flag keeps
        working as an explicit opt-in. On top of it, ``catalogue_manager``
        requires a *system* role that owns the catalogue: holding a course
        role (instructor of one section, TA, grader) must never be enough to
        mint an institution-wide catalogue entry.
        """
        ctx = AuthContext(
            user=request.user,
            tenant_schema=get_current_tenant_schema(),
            tenant=getattr(request, "tenant", None),
        )
        try:
            authorize(Permission.COURSE_CREATE, ctx)
        except PolicyViolation as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        if not can_create_courses(request.user, getattr(request, "tenant", None)):
            return self._not_catalogue_manager(request, "create")
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        """DELETE /api/courses/{id}/ — remove a course from the catalogue.

        Course staff are refused explicitly rather than by an opaque
        permission name: a TA deleting modules and a TA deleting the whole
        course are very different acts, and the second one destroys every
        other section's content, enrollments and grades.
        """
        course = self.get_object()
        if not can_delete_courses(request.user):
            return self._not_catalogue_manager(
                request, "delete", course.code,
            )
        return super().destroy(request, *args, **kwargs)

    # ── version workflow ──────────────────────────────────────────

    @action(detail=True, methods=["post"])
    @require_perm(Permission.COURSE_CREATE)
    def version_create(self, request, pk=None):
        """POST /courses/{id}/version_create/ — snapshot course as a new version."""
        course = self.get_object()
        existing = CourseVersion.objects.filter(course=course).count()
        version = CourseVersion.objects.create(
            course=course,
            version_number=existing + 1,
            state="draft",
            snapshot={
                "title": course.title,
                "description": course.description,
                "learning_objectives": course.learning_objectives,
                "credits": course.credits,
                "level": course.level,
                "module_count": course.modules.count(),
            },
            created_by=request.user,
        )
        serializer = CourseVersionSerializer(version)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="version/(?P<version_id>[^/.]+)/submit")
    @require_perm(Permission.COURSE_CREATE)
    def version_submit(self, request, pk=None, version_id=None):
        """POST /courses/{id}/version/{vid}/submit/ — submit version for review."""
        version_obj = get_object_or_404(
            CourseVersion, course_id=pk, id=version_id,
        )
        version_obj.transition("review", request.user, notes=request.data.get("notes", ""))
        serializer = CourseVersionSerializer(version_obj)
        return Response(serializer.data)

    @action(detail=True, methods=["post"], url_path="version/(?P<version_id>[^/.]+)/publish")
    @require_perm(Permission.COURSE_PUBLISH)
    def version_publish(self, request, pk=None, version_id=None):
        """POST /courses/{id}/version/{vid}/publish/ — publish a reviewed version."""
        version_obj = get_object_or_404(
            CourseVersion, course_id=pk, id=version_id,
        )
        version_obj.transition("published", request.user)
        serializer = CourseVersionSerializer(version_obj)
        return Response(serializer.data)

    @action(detail=True, methods=["post"], url_path="version/(?P<version_id>[^/.]+)/archive")
    @require_perm(Permission.COURSE_PUBLISH)
    def version_archive(self, request, pk=None, version_id=None):
        """POST /courses/{id}/version/{vid}/archive/ — archive a published version."""
        version_obj = get_object_or_404(
            CourseVersion, course_id=pk, id=version_id,
        )
        version_obj.transition("archived", request.user)
        serializer = CourseVersionSerializer(version_obj)
        return Response(serializer.data)


class CourseOfferingViewSet(OfferingFreezeMixin, viewsets.ModelViewSet):
    """CRUD for CourseOffering (sections of a course in a term).

    Offerings marked 'complete' are frozen: PUT/PATCH/DELETE respond
    409 until the offering is reopened (read-only archive state).
    """
    queryset = CourseOffering.objects.select_related("course", "term")
    serializer_class = CourseOfferingSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["course__code", "course__title", "section"]
    ordering_fields = ["course__code", "term__start_date", "created_at"]
    ordering = ["-term__start_date"]

    def get_queryset(self):
        qs = super().get_queryset()
        # Which section is *the caller's*? The course view lists every section
        # of a course, so it needs the one this person teaches or attends —
        # not whichever row the database returned first. Two correlated
        # lookups answer it without a query per offering; the serializer
        # exposes the result as `viewer_role`.
        user = self.request.user
        if user and user.is_authenticated:
            from academic.models.teaching import TeachingAssignment

            qs = qs.annotate(
                viewer_teaching_role=Subquery(
                    TeachingAssignment.objects.filter(
                        offering=OuterRef("pk"), user=user,
                    ).values("role")[:1]
                ),
                viewer_is_enrolled=Exists(
                    Enrollment.objects.filter(
                        course_offering=OuterRef("pk"),
                        student=user,
                        status="active",
                    )
                ),
            )
        term_id = self.request.query_params.get("term_id")
        if term_id:
            qs = qs.filter(term_id=term_id)
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        instructor_id = self.request.query_params.get("instructor_id")
        if instructor_id:
            qs = qs.filter(instructor_id=instructor_id)
        # `?member=1` keeps only the courses the caller belongs to, using the
        # same gate the gradebook applies (course_access: an active enrollment,
        # a course assignment, or a records role). The student gradebook uses
        # it so its picker cannot offer a section whose gradebook answers 403 —
        # and does not hide one the caller can legitimately open, which an
        # enrollment-status filter got wrong in both directions. The catalog
        # still sees every offering because it never passes this.
        if self.request.query_params.get("member") in ("1", "true", "me"):
            if not self.request.user.is_authenticated:
                return qs.none()
            from academic.services.course_access import course_access

            accessible = {
                course_id
                for course_id in qs.values_list("course_id", flat=True).distinct()
                if course_access(self.request.user, course_id).is_member
            }
            qs = qs.filter(course_id__in=accessible)
        return qs

    @action(
        detail=True,
        methods=["get", "patch"],
        url_path="display-settings",
        parser_classes=[MultiPartParser, FormParser, JSONParser],
    )
    def display_settings(self, request, pk=None):
        """GET/PATCH /api/offerings/{id}/display-settings/ — the Display
        Settings panel (Instructor Course View spec §7).

        GET: staff → full settings; students → only what the course view
        needs (banner + alt text + roster visibility). PATCH: staff-only,
        multipart or JSON, with remove_banner / remove_image flags for
        reliable replace/remove (same bar as the Phase-0 avatar fix).
        """
        from academic.api.course_serializers import (
            CourseOfferingSerializer,
            CourseOfferingDisplaySettingsSerializer,
        )
        from academic.services.content_delivery_service import is_course_staff

        offering = self.get_object()
        staff = is_course_staff(request.user, offering.course)
        if request.method == "GET":
            data = CourseOfferingSerializer(offering).data
            if staff:
                return Response(data)
            allowed = {
                "id", "banner_image", "banner_alt_text", "banner_is_decorative",
                "roster_visible_to_students", "theme_color", "banner_style",
            }
            return Response({k: v for k, v in data.items() if k in allowed})

        if not staff:
            return Response(
                {"detail": "Only course staff can change display settings."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = CourseOfferingDisplaySettingsSerializer(
            offering, data=request.data, partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(CourseOfferingSerializer(offering).data)

    @action(detail=True, methods=["post"])
    def self_enroll(self, request, pk=None):
        """
        POST /api/offerings/{id}/self_enroll/ — direct student enrollment
        (Blackboard parity row #12). Body: {"access_code": "…"} when the
        offering requires one.
        """
        from academic.services.self_enrollment_service import self_enroll
        from django.core.exceptions import ValidationError as DjangoValidationError

        offering = self.get_object()
        try:
            enrollment = self_enroll(
                offering=offering,
                student=request.user,
                access_code=request.data.get("access_code", ""),
            )
        except DjangoValidationError as exc:
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        return Response(
            {"detail": "Enrolled.", "enrollment_id": enrollment.id},
            status=status.HTTP_201_CREATED,
        )

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    # An offering is a section *of* a course, so it follows the course's
    # editing authority rather than the catalogue's: the instructors of a
    # course run its sections, while only a catalogue owner creates the
    # course those sections belong to. Gating this on COURSE_CREATE would
    # have left teachers unable to open a second section of a course they
    # already teach.
    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_DELETE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class CourseModuleViewSet(viewsets.ModelViewSet):
    """CRUD for CourseModule (modules within a course).

    Membership-gated: COURSE_VIEW alone is held by every student for every
    course, so it cannot be the only check here — otherwise any student
    could read another course's whole outline by editing ``?course_id=``.
    ``IsCourseMember`` 403s a request that names a course the caller does
    not belong to, and the queryset scoping drops foreign rows from an
    unfiltered list.
    """
    queryset = CourseModule.objects.prefetch_related("content_items").all()
    serializer_class = CourseModuleSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "title", "created_at"]
    ordering = ["order"]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(qs, self.request.user, course_lookup="course")
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    # Course-scoped rather than system-scoped: a Student who is this
    # course's instructor or course builder authors content here without
    # holding COURSE_EDIT institution-wide. CONTENT_BUILD is the course-level
    # spelling of the same authority.
    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="convert")
    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def convert(self, request, pk=None):
        """Convert between Folder and Learning Module (§2.4.1 CON-03/04)."""
        from academic.models.course import CourseModule
        from academic.api.course_serializers import CourseModuleSerializer
        module = self.get_object()
        target = request.data.get("to")
        if target not in ("folder", "learning_module"):
            return Response({"detail": "target must be 'folder' or 'learning_module'."}, status=400)
        if target == "folder":
            module.container_type = "folder"
            module.forced_sequence = False
            module.progress_tracking_enabled = False
            module.thumbnail = None
        else:
            module.container_type = "learning_module"
            from django.conf import settings as _s
            if getattr(_s, "PROGRESS_TRACKING_DEFAULT", False):
                module.progress_tracking_enabled = True
        module.save()
        return Response(CourseModuleSerializer(module).data)


# ---------------------------------------------------------------------------
# Student Experience Views (TG-2.5)
# ---------------------------------------------------------------------------

class StudentDashboardViewSet(viewsets.ViewSet):
    """Student-facing dashboard and reporting endpoints."""

    @require_perm(Permission.GRADEBOOK_VIEW)
    @action(detail=False, methods=["get"])
    def dashboard(self, request):
        """GET /api/student/dashboard/ — aggregated student dashboard."""
        from academic.services.student_service import StudentDashboardService
        data = StudentDashboardService.get_dashboard(request.user)
        return Response(data)

    @require_perm(Permission.GRADEBOOK_VIEW)
    @action(detail=False, methods=["get"])
    def transcript(self, request):
        """GET /api/student/transcript/ — generate PDF transcript."""
        from academic.services.student_service import TranscriptService
        frequency = guard_record_access(
            request.user, request.user, request)
        _audit_sensitive_read(
            actor=request.user,
            target_user=request.user,
            record_type="transcript",
            scope="self",
            frequency=frequency,
        )
        pdf_bytes = TranscriptService.generate_pdf(request.user)
        filename = f"transcript_{request.user.staff_id or request.user.id}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @require_perm(Permission.GRADEBOOK_VIEW)
    @action(detail=False, methods=["get"])
    def export_csv(self, request):
        """GET /api/student/export-csv/ — export grades as CSV."""
        from academic.services.student_service import TranscriptService
        # A grade CSV is a complete document export — the
        # strongest bulk-collection signal, so it draws on
        # the export budget (ferpa_guard).
        burst = guard_record_export(request.user, request.user, request)
        try:
            AuditLogger().log(
                actor=request.user,
                action=AuditEventAction.EDUCATION_RECORD_EXPORTED,
                target_type="user",
                target_id=request.user.id,
                metadata={
                    "record_type": "grades_csv",
                    "scope": "self",
                    "export_frequency": burst,
                },
            )
        except Exception:
            logger.debug(
                "grades CSV export audit failed", exc_info=True)
        buffer = TranscriptService.generate_csv(request.user)
        filename = f"grades_{request.user.staff_id or request.user.id}.csv"
        response = HttpResponse(buffer.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @require_perm(Permission.GRADEBOOK_VIEW)
    @action(detail=False, methods=["get"], url_path="transcript/(?P<student_id>[^/.]+)")
    def transcript_for(self, request, student_id=None):
        """GET /api/student/transcript/{student_id}/ — admin/instructor transcript view."""
        from accounts.models.custom_user import CustomUser
        from academic.services.student_service import TranscriptService

        student = get_object_or_404(CustomUser, id=student_id)
        frequency = guard_record_access(
            request.user, student, request)
        _audit_sensitive_read(
            actor=request.user,
            target_user=student,
            record_type="transcript",
            scope="staff",
            frequency=frequency,
            viewer_role=request.user.role,
        )
        pdf_bytes = TranscriptService.generate_pdf(student)
        filename = f"transcript_{student.staff_id or student.id}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["get"])
    def my_courses(self, request):
        """GET /api/student/my-courses/ — enrolled courses with modules and content.

        Content is filtered through the conditional-availability engine
        (release windows + availability rules). Locked items are returned
        inline with a lock_reason so students see course structure without
        accessing locked material (Blackboard Ultra behaviour).

        Staff in student-preview mode (session flag) additionally get the
        previewed course rendered with learner eyes (no staff bypass, no
        progress) appended to the response.
        """
        from academic.services.content_delivery_service import visible_content_for_user

        enrollments = (
            Enrollment.objects
            .filter(
                student=request.user,
                status="active",
            )
            .exclude(course_offering__status__in=["complete", "cancelled"])
            .select_related("course_offering__course")
            .order_by("course_offering__course__code")
        )
        courses_data = []
        for enrollment in enrollments:
            offering = enrollment.course_offering
            course = offering.course
            visible = visible_content_for_user(course, request.user)
            modules_data = [
                {
                    "id": mod["id"],
                    "title": mod["title"],
                    "order": mod["order"],
                    "description": mod["description"],
                    "parent": mod.get("parent"),
                    "container_type": mod.get("container_type"),
                    "forced_sequence": mod.get("forced_sequence", False),
                    "progress_tracking_enabled": mod.get(
                        "progress_tracking_enabled", False),
                    "content_items": [
                        {
                            "id": item["id"],
                            "title": item["title"],
                            "content_type": item["content_type"],
                            "order": item["order"],
                            "is_formative": item["is_formative"],
                            "locked": item["locked"],
                            "lock_reason": item["lock_reason"],
                            "progress_status": item["progress_status"],
                        }
                        for item in mod["content_items"]
                    ],
                }
                for mod in visible["modules"]
            ]
            courses_data.append({
                "enrollment_id": enrollment.id,
                "course_id": course.id,
                "course_code": course.code,
                "course_title": course.title,
                "offering_id": offering.id,
                "section": offering.section,
                "instructor_name": (
                    offering.instructor.get_full_name()
                    if offering.instructor else None
                ),
                "schedule": f"{offering.schedule_days} {offering.schedule_start_time}-{offering.schedule_end_time}" if offering.schedule_days else "",
                "location": offering.location,
                "progress_tracking_enabled": course.progress_tracking_enabled,
                "modules": modules_data,
            })

        response_data = {"role": "student", "enrolled_courses": courses_data}

        # Student preview: if the session has an active preview course that
        # this staff member may see, append the learner-eyes rendering.
        preview_course_id = request.session.get("student_preview_course_id")
        if preview_course_id:
            from academic.api.content_delivery_views import (
                _learner_view_for_preview,
            )
            from academic.models.course import Course
            from academic.services.content_delivery_service import is_course_staff

            preview_course = Course.objects.filter(pk=preview_course_id).first()
            if preview_course and is_course_staff(request.user, preview_course):
                offering = preview_course.offerings.first()
                response_data["student_preview"] = {
                    "course_id": preview_course.id,
                    "course_code": preview_course.code,
                    "course_title": preview_course.title,
                    "offering_id": offering.id if offering else None,
                    "section": offering.section if offering else "",
                    "instructor_name": (
                        offering.instructor.get_full_name()
                        if offering and offering.instructor else None
                    ),
                    "schedule": (
                        f"{offering.schedule_days} {offering.schedule_start_time}-{offering.schedule_end_time}"
                        if offering and offering.schedule_days else ""
                    ),
                    "location": offering.location if offering else "",
                    "modules": _learner_view_for_preview(preview_course),
                }
        return Response(response_data)


class ContentItemViewSet(viewsets.ModelViewSet):
    """CRUD for ContentItem (individual content pieces within a module).

    Membership-gated like modules; the course is reached through
    ``module__course``, which is also why ``select_related("module")`` was
    already there.
    """
    queryset = ContentItem.objects.select_related("module").all()
    serializer_class = ContentItemSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "title", "created_at"]
    ordering = ["order"]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(
            qs, self.request.user, course_lookup="module__course",
        )
        module_id = self.request.query_params.get("module_id")
        if module_id:
            qs = qs.filter(module_id=module_id)
        # Content title search (Blackboard parity row #19)
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(title__icontains=search)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    # Course-scoped, exactly like modules: a Student who is this course's
    # instructor or course_builder authors items inside it without holding
    # COURSE_EDIT institution-wide, and an `instructor` whose system role
    # grants COURSE_EDIT still cannot write into a course they do not teach.
    # The item's course is reached through `module`, which the payload names.
    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="move")
    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def move(self, request, pk=None):
        """Move/reorder an item between modules/folders of the same course.

        Body: {module_id, order?}. Siblings in the target container are
        renumbered around the inserted position; the source container keeps
        its remaining order values (gaps are harmless — ordering is relative).
        """
        item = self.get_object()
        target_id = request.data.get("module_id") or request.data.get("module")
        target = CourseModule.objects.filter(pk=target_id).first()
        if target is None:
            return Response({"detail": "Target module not found."}, status=404)
        if target.course_id != item.module.course_id:
            return Response(
                {"detail": "Items can only move within their course."},
                status=400)
        siblings = list(
            target.content_items.exclude(pk=item.pk).order_by("order", "id"))
        order = request.data.get("order")
        position = len(siblings) if order is None else max(
            0, min(int(order) - 1, len(siblings)))
        siblings.insert(position, item)
        with transaction.atomic():
            for index, sibling in enumerate(siblings, start=1):
                if sibling.pk == item.pk:
                    sibling.module = target
                sibling.order = index
                sibling.save(update_fields=["module", "order", "updated_at"]
                             if sibling.pk == item.pk
                             else ["order", "updated_at"])
        item.refresh_from_db()
        return Response(ContentItemSerializer(
            item, context={"request": request}).data)

    def perform_create(self, serializer):
        item = serializer.save()
        # Auto-link a discussion channel to every new "activity" item
        # (Blackboard Ultra conversation-per-activity parity).
        if item.content_type == "activity":
            try:
                from academic.services import chat_link_service
                chat_link_service.ensure_item_channel(item, actor=self.request.user)
            except Exception:
                logger.debug("item chat auto-link failed", exc_info=True)


class ContentBlockViewSet(viewsets.ModelViewSet):
    """CRUD for ContentBlock (block-based document editing within content items)."""
    queryset = ContentBlock.objects.all()
    serializer_class = ContentBlockSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "block_type", "created_at"]
    ordering = ["order"]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(
            qs, self.request.user,
            course_lookup="content_item__module__course",
        )
        content_item_id = self.request.query_params.get("content_item_id")
        if content_item_id:
            qs = qs.filter(content_item_id=content_item_id)
        return qs

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.COURSE_EDIT, Permission.CONTENT_BUILD)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


# ---------------------------------------------------------------------------
# Enrollment ViewSets (TG-2.3)
# ---------------------------------------------------------------------------


def _scope_enrollment_qs(qs, user):
    """Row-scope enrolment reads (28 Dec 2026 ruling).

    ``enrollment.view`` alone used to list *every* enrolment — a
    student holds it, so any learner could enumerate the whole
    institution's roster. Now: ``enrollment.manage`` holders and the
    course-wide oversight roles see all; everyone else sees their own
    enrolments plus rosters of offerings they teach (offering
    instructor or a non-learner TeachingAssignment), which keeps the
    course-roster surface working for instructors.

    Learner exception (29 Dec 2026): a user whose system roles are
    only learner roles (student/guest) sees their own enrolments
    only, even with a TeachingAssignment (e.g. TA) on an offering or
    as its named instructor. Roster visibility requires a genuine
    staff system role or an explicit ``enrollment.manage`` grant —
    a senior-student TA does not get the roster through this surface.
    """
    if has_permission(user, Permission.ENROLLMENT_MANAGE):
        return qs
    from academic.services.course_access import (
        COURSE_WIDE_SYSTEM_ROLES,
        LEARNER_SYSTEM_ROLES,
    )

    roles = set(effective_system_roles(user))
    if roles & COURSE_WIDE_SYSTEM_ROLES:
        return qs
    if roles and roles <= LEARNER_SYSTEM_ROLES:
        return qs.filter(student=user)
    from academic.models.teaching import TeachingAssignment

    taught = TeachingAssignment.objects.filter(user=user).exclude(
        role__in=("student", "guest")
    )
    return qs.filter(
        Q(student=user)
        | Q(course_offering__instructor=user)
        | Q(course_offering__teaching_assignments__in=taught)
    ).distinct()


class EnrollmentViewSet(viewsets.ModelViewSet):
    """CRUD for Enrollment records."""
    queryset = Enrollment.objects.select_related(
        "student", "course_offering__course",
    ).all()
    serializer_class = EnrollmentSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["enrolled_at", "status", "created_at"]
    ordering = ["-enrolled_at"]

    def get_queryset(self):
        qs = _scope_enrollment_qs(super().get_queryset(), self.request.user)
        student_id = self.request.query_params.get("student_id")
        if student_id:
            qs = qs.filter(student_id=student_id)
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        instructor_id = self.request.query_params.get("instructor_id")
        if instructor_id:
            qs = qs.filter(course_offering__instructor_id=instructor_id)
        return qs

    @require_perm(Permission.ENROLLMENT_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_MANAGE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_MANAGE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_MANAGE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ENROLLMENT_MANAGE)
    def drop(self, request, pk=None):
        """POST /enrollments/{id}/drop/ — drop a student from a course."""
        enrollment = self.get_object()
        service = EnrollmentService()
        try:
            service.drop_enrollment(
                enrollment=enrollment,
                actor=request.user,
                reason=request.data.get("reason", ""),
            )
        except (ValueError, TypeError) as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(enrollment)
        return Response(serializer.data)


class AddDropRequestViewSet(viewsets.ModelViewSet):
    """CRUD for Add/Drop requests submitted by students."""
    queryset = AddDropRequest.objects.select_related(
        "student", "course_offering__course",
    ).all()
    serializer_class = AddDropRequestSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["created_at", "status"]
    ordering = ["-created_at"]

    def get_queryset(self):
        qs = _scope_enrollment_qs(super().get_queryset(), self.request.user)
        status_filter = self.request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        student_id = self.request.query_params.get("student_id")
        if student_id:
            qs = qs.filter(student_id=student_id)
        instructor_id = self.request.query_params.get("instructor_id")
        if instructor_id:
            qs = qs.filter(course_offering__instructor_id=instructor_id)
        return qs

    @require_perm(Permission.ENROLLMENT_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_VIEW)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        # A learner files for themselves only; naming another student
        # needs enrollment.manage. (The payload's student field is
        # otherwise trusted verbatim.)
        if has_permission(self.request.user, Permission.ENROLLMENT_MANAGE):
            serializer.save()
        else:
            serializer.save(student=self.request.user)

    # Update was undecorated: any authenticated user could PATCH a
    # request's status/student. It is a manage operation.
    @require_perm(Permission.ENROLLMENT_MANAGE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.ENROLLMENT_MANAGE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ENROLLMENT_MANAGE)
    def approve(self, request, pk=None):
        """POST /add-drop-requests/{id}/approve/ — approve an add/drop request."""
        add_drop = self.get_object()
        service = EnrollmentService()
        try:
            service.process_add_drop_request(
                request_obj=add_drop,
                actor=request.user,
                action="approve",
                notes=request.data.get("notes", ""),
            )
        except (ValueError, TypeError) as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(add_drop)
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ENROLLMENT_MANAGE)
    def deny(self, request, pk=None):
        """POST /add-drop-requests/{id}/deny/ — deny an add/drop request."""
        add_drop = self.get_object()
        service = EnrollmentService()
        try:
            service.process_add_drop_request(
                request_obj=add_drop,
                actor=request.user,
                action="deny",
                notes=request.data.get("notes", ""),
            )
        except (ValueError, TypeError) as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(add_drop)
        return Response(serializer.data)


# ---------------------------------------------------------------------------
# Gradebook ViewSets (TG-2.4)
# ---------------------------------------------------------------------------

class AssessmentComponentViewSet(viewsets.ModelViewSet):
    """CRUD for AssessmentComponent (graded items within a course offering)."""
    queryset = AssessmentComponent.objects.select_related("course_offering__course").all()
    serializer_class = AssessmentComponentSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "name", "created_at"]
    ordering = ["order"]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(
            qs, self.request.user, course_lookup="course_offering__course",
        )
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        if getattr(self.request.user, "role", None) == "student":
            # Hidden items and items in hidden categories never leak to
            # students via list/retrieve (E10); staff are unaffected.
            from academic.services import gradebook_service

            qs = qs.filter(hidden=False).exclude(
                category_id__in=gradebook_service.hidden_category_ids(
                    offering_id,
                ),
            )
        return qs

    @require_perm(Permission.ASSESSMENT_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    # A component is course content, so the authority to add one comes from
    # the caller's role *in that course* — not from an institution-wide
    # ASSESSMENT_CREATE grant. The payload names `course_offering`, which
    # resolves to the course.
    @require_course_perm(
        Permission.ASSESSMENT_CREATE, Permission.CONTENT_BUILD,
        Permission.COURSE_EDIT,
    )
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_course_perm(
        Permission.ASSESSMENT_CREATE, Permission.CONTENT_BUILD,
        Permission.COURSE_EDIT,
    )
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_course_perm(
        Permission.ASSESSMENT_CREATE, Permission.CONTENT_BUILD,
        Permission.COURSE_EDIT,
    )
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(
        Permission.ASSESSMENT_CREATE, Permission.CONTENT_BUILD,
        Permission.COURSE_EDIT,
    )
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class ScoreEntryViewSet(viewsets.ModelViewSet):
    """CRUD for ScoreEntry (individual student scores on components)."""
    queryset = ScoreEntry.objects.select_related(
        "student", "component", "component__course_offering",
        "component__course_offering__course",
    ).all()
    serializer_class = ScoreEntrySerializer
    # Membership is checked on top of the FERPA guard, not instead of it:
    # the guard decides *whose* scores you may read inside a course you
    # belong to; this decides whether you belong at all.
    permission_classes = [IsAuthenticated, IsCourseMember]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["component__order", "student__last_name", "created_at"]
    ordering = ["component__order", "student__last_name"]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(
            qs, self.request.user,
            course_lookup="component__course_offering__course",
        )
        component_id = self.request.query_params.get("component_id")
        if component_id:
            qs = qs.filter(component_id=component_id)
        student_id = self.request.query_params.get("student_id")
        if student_id:
            qs = qs.filter(student_id=student_id)
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(component__course_offering_id=offering_id)
        if getattr(self.request.user, "role", None) == "student":
            # Post grades (E17) + hidden items (E10): a student only ever
            # reads their own posted grades on visible items, mirroring
            # assignment grade release. Staff views are unaffected.
            from academic.services import gradebook_service

            qs = qs.filter(
                student=self.request.user,
                is_posted=True,
                is_hidden=False,
                component__hidden=False,
            ).exclude(
                component__category_id__in=(
                    gradebook_service.hidden_category_ids(offering_id)
                ),
            )
        return qs

    @require_perm(Permission.ASSESSMENT_VIEW)
    def list(self, request, *args, **kwargs):
        frequency, student = _guard_sensitive_read(request)
        response = super().list(request, *args, **kwargs)
        _audit_sensitive_read(
            actor=request.user,
            target_user=student,
            record_type="score_entry",
            scope="student" if student is not None else "bulk",
            frequency=frequency,
            student_id=request.query_params.get("student_id"),
            offering_id=request.query_params.get("offering_id"),
        )
        return response

    @require_perm(Permission.ASSESSMENT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        entry = self.get_object()
        frequency = guard_record_access(
            request.user, entry.student, request)
        response = super().retrieve(request, *args, **kwargs)
        _audit_sensitive_read(
            actor=request.user,
            target_user=entry.student,
            record_type="score_entry",
            scope="record",
            frequency=frequency,
            score_entry_id=entry.id,
        )
        return response

    # Marking is the most sensitive write in the system, so it is scoped to
    # the course rather than to the role: `instructor` and `tenant_admin` hold
    # ASSESSMENT_GRADE institution-wide, but entering a score for a course you
    # were never assigned to is a FERPA disclosure regardless of how your role
    # is labelled. GRADE_MARK is the course-level spelling the grader/ta
    # roles carry.
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        from academic.services import gradebook_service
        entry = serializer.save()
        gradebook_service.log_grade_change(
            entry, "created", actor=self.request.user,
        )

    def perform_update(self, serializer):
        from academic.services import gradebook_service
        entry = serializer.instance
        old_score, old_status = entry.earned_score, entry.status
        old_overridden = entry.is_overridden
        updated = serializer.save()
        action = (
            "overridden" if updated.is_overridden and not old_overridden
            else "updated"
        )
        gradebook_service.log_grade_change(
            updated, action, actor=self.request.user,
            reason=updated.override_reason,
            old_score=old_score, old_status=old_status,
        )

    def perform_destroy(self, instance):
        from academic.services import gradebook_service
        gradebook_service.log_grade_change(
            instance, "deleted", actor=self.request.user,
        )
        instance.delete()

    def _locked_response(self, entry):
        if entry.is_locked:
            return Response(
                {"detail": "This grade is locked."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return None

    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def update(self, request, *args, **kwargs):
        blocked = self._locked_response(self.get_object())
        if blocked:
            return blocked
        return super().update(request, *args, **kwargs)

    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def partial_update(self, request, *args, **kwargs):
        blocked = self._locked_response(self.get_object())
        if blocked:
            return blocked
        return super().partial_update(request, *args, **kwargs)

    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def destroy(self, request, *args, **kwargs):
        blocked = self._locked_response(self.get_object())
        if blocked:
            return blocked
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def override(self, request, pk=None):
        """POST /score-entries/{id}/override/ — replace a grade with a reason."""
        from academic.services import gradebook_service
        entry = self.get_object()
        blocked = self._locked_response(entry)
        if blocked:
            return blocked
        raw = request.data.get("earned_score")
        if raw is None:
            return Response(
                {"earned_score": "This field is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            new_score = Decimal(str(raw))
        except Exception:
            return Response(
                {"earned_score": "Enter a valid number."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        max_score = Decimal(str(entry.component.max_score or 0))
        if new_score < 0 or new_score > max_score:
            return Response(
                {"earned_score": f"Score must be between 0 and {max_score}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        old_score, old_status = entry.earned_score, entry.status
        if not entry.is_overridden:
            entry.raw_earned_score = entry.earned_score
        entry.earned_score = new_score
        entry.status = "graded"
        entry.is_overridden = True
        entry.override_reason = str(request.data.get("reason", ""))
        entry.graded_by = request.user
        entry.graded_at = timezone.now()
        entry.save()
        gradebook_service.log_grade_change(
            entry, "overridden", actor=request.user,
            reason=entry.override_reason,
            old_score=old_score, old_status=old_status,
        )
        return Response(self.get_serializer(entry).data)

    @action(detail=True, methods=["post"])
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def exclude(self, request, pk=None):
        """POST /score-entries/{id}/exclude/ — exclude or include a grade."""
        from academic.services import gradebook_service
        entry = self.get_object()
        raw = request.data.get("excluded", True)
        excluded = str(raw).lower() in ("true", "1", "yes") if not isinstance(raw, bool) else raw
        if entry.is_locked and excluded != entry.is_excluded:
            return self._locked_response(entry)
        old_status = entry.status
        entry.is_excluded = excluded
        entry.save(update_fields=["is_excluded", "updated_at"])
        gradebook_service.log_grade_change(
            entry, "excluded" if excluded else "included",
            actor=request.user,
            reason=str(request.data.get("reason", "")),
            old_score=entry.earned_score, old_status=old_status,
        )
        return Response(self.get_serializer(entry).data)

    @action(detail=True, methods=["post"], url_path="lock")
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def entry_lock(self, request, pk=None):
        """POST /score-entries/{id}/lock/ — lock (default) or unlock a grade."""
        from academic.services import gradebook_service
        entry = self.get_object()
        raw = request.data.get("locked", True)
        locked = str(raw).lower() in ("true", "1", "yes") if not isinstance(raw, bool) else raw
        if entry.is_locked != locked:
            entry.is_locked = locked
            entry.save(update_fields=["is_locked", "updated_at"])
            gradebook_service.log_grade_change(
                entry, "locked" if locked else "unlocked",
                actor=request.user,
                reason=str(request.data.get("reason", "")),
                old_score=entry.earned_score, old_status=entry.status,
            )
        return Response(self.get_serializer(entry).data)

    @action(detail=True, methods=["post"])
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def moderate(self, request, pk=None):
        """POST /score-entries/{id}/moderate/ — mark a score as moderated."""
        entry = self.get_object()
        entry.is_moderated = True
        entry.moderated_by = request.user
        entry.moderated_at = timezone.now()
        entry.save(update_fields=["is_moderated", "moderated_by", "moderated_at"])
        serializer = self.get_serializer(entry)
        return Response(serializer.data)

    def _set_posted(self, request, entry, posted):
        """Post/unpost one grade (E17).

        Posting gates student visibility exactly like assignment grade
        release: unposted grades are absent from the student report,
        grid and list APIs and excluded from the student total; staff
        totals/views never change.
        """
        from academic.services import gradebook_service

        if entry.is_posted != posted:
            entry.is_posted = posted
            entry.posted_at = timezone.now() if posted else None
            entry.save(update_fields=["is_posted", "posted_at", "updated_at"])
            gradebook_service.log_grade_change(
                entry, "posted" if posted else "unposted",
                actor=request.user, old_score=entry.earned_score,
                old_status=entry.status,
            )
        return Response(self.get_serializer(entry).data)

    @action(detail=True, methods=["post"])
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def post(self, request, pk=None):
        """POST /score-entries/{id}/post/ — make a grade student-visible."""
        return self._set_posted(request, self.get_object(), True)

    @action(detail=True, methods=["post"])
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def unpost(self, request, pk=None):
        """POST /score-entries/{id}/unpost/ — withdraw student visibility."""
        return self._set_posted(request, self.get_object(), False)

    @action(detail=False, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def bulk_post(self, request):
        """POST /score-entries/bulk_post/ — post/unpost a whole column.

        Body: {"component_id": N, "posted": true|false}. Every entry in
        the column flips together; returns how many changed.
        """
        from academic.services import gradebook_service

        component_id = request.data.get("component_id")
        if not component_id:
            return Response(
                {"detail": "component_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        raw = request.data.get("posted", True)
        posted = (
            str(raw).lower() in ("true", "1", "yes")
            if not isinstance(raw, bool) else raw
        )
        entries = ScoreEntry.objects.filter(
            component_id=component_id,
        ).select_related("component")
        changed = 0
        for entry in entries:
            if entry.is_posted == posted:
                continue
            entry.is_posted = posted
            entry.posted_at = timezone.now() if posted else None
            entry.save(update_fields=["is_posted", "posted_at", "updated_at"])
            gradebook_service.log_grade_change(
                entry, "posted" if posted else "unposted",
                actor=request.user, reason="bulk post/unpost column",
                old_score=entry.earned_score, old_status=entry.status,
            )
            changed += 1
        return Response({
            "component_id": int(component_id),
            "posted": posted,
            "changed": changed,
        })

    @action(detail=True, methods=["post"])
    @require_course_perm(Permission.ASSESSMENT_GRADE, Permission.GRADE_MARK)
    def exempt(self, request, pk=None):
        """POST /score-entries/{id}/exempt/ — set/clear an exemption (E24).

        Body: {"exempt": true|false}. Exempt entries are excluded from
        totals and are never auto-zeroed. Clearing restores "graded"
        when a score exists, otherwise "pending".
        """
        from academic.services import gradebook_service

        entry = self.get_object()
        raw = request.data.get("exempt", True)
        exempt = (
            str(raw).lower() in ("true", "1", "yes")
            if not isinstance(raw, bool) else raw
        )
        old_status = entry.status
        if exempt:
            entry.status = "exempt"
        elif entry.status in ("exempt", "excused"):
            entry.status = (
                "graded" if entry.earned_score is not None else "pending"
            )
        if entry.status != old_status:
            entry.save(update_fields=["status", "updated_at"])
            gradebook_service.log_grade_change(
                entry, "exempted" if exempt else "exemption_cleared",
                actor=request.user, old_score=entry.earned_score,
                old_status=old_status,
            )
        return Response(self.get_serializer(entry).data)

    @action(detail=False, methods=["get"])
    @require_perm(Permission.ASSESSMENT_VIEW)
    def scoring_grid(self, request):
        """GET /score-entries/scoring_grid/?offering_id=N — students × components matrix.

        Course membership is required, and a non-staff caller receives only
        their own row. ASSESSMENT_VIEW is held by every student for every
        course, so without this the endpoint handed any student the entire
        class's grades for any offering they cared to name — a FERPA
        education-record disclosure, and the reason the in-course
        Gradebook tab must not show a learner the staff grid at all.
        """
        offering_id = request.query_params.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from academic.services.course_access import (
            course_access, course_id_for_offering,
        )

        course_id = course_id_for_offering(int(offering_id))
        access = course_access(request.user, course_id)
        if not access.is_member:
            return Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        sees_class = access.is_staff

        if sees_class:
            # One offering's whole students × components matrix
            # is a bulk read — actor-only frequency budget.
            frequency = guard_record_bulk_access(request.user, request)
        else:
            # A learner reading their own row is a single-record access.
            frequency = guard_record_access(
                request.user, request.user, request,
            )

        from academic.services import gradebook_service

        offering = CourseOffering.objects.filter(
            id=offering_id,
        ).select_related("course").first()
        if offering is None:
            return Response(
                {"detail": "Offering not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        # Automatic zeros materialise before the grid is read (E14).
        gradebook_service.apply_automatic_zeros(offering)

        students = list(
            CustomUser.objects
            .filter(enrollments__course_offering_id=offering_id, role="student")
            .distinct()
            .order_by("last_name", "first_name")
        )
        if not sees_class:
            students = [s for s in students if s.id == request.user.id]
        data = gradebook_service.load_gradebook_data(
            offering, student_ids=[s.id for s in students],
        )
        scale = gradebook_service.grading_scale_for(offering)
        hidden_cats = gradebook_service.hidden_category_ids(offering.id)

        components = data["components"]
        if not sees_class:
            # Hidden items / hidden-category items never leak (E10).
            components = [
                c for c in components
                if not c.hidden and c.category_id not in hidden_cats
            ]
        categories = data["categories"]
        if not sees_class:
            categories = [c for c in categories if c.id not in hidden_cats]
        calc_columns = data["calculation_columns"]
        if not sees_class:
            calc_columns = [c for c in calc_columns if c.is_published]

        student_rows = []
        for stu in students:
            result = gradebook_service.calculate_student(
                offering, stu, scale=scale, data=data,
                student_view=not sees_class,
            )
            entries = (data["entries_by_student"] or {}).get(stu.id, {})
            score_rows = []
            for comp in components:
                entry = entries.get(comp.id)
                # Unposted grades are invisible to students (E17).
                visible = entry is not None and (
                    sees_class or (entry.is_posted and not entry.is_hidden)
                )
                score_rows.append({
                    "component_id": comp.id,
                    "score_id": entry.id if visible else None,
                    "earned_score": (
                        str(entry.earned_score)
                        if visible and entry.earned_score is not None
                        else None
                    ),
                    "status": entry.status if visible else "pending",
                    "is_posted": bool(entry and entry.is_posted),
                    "is_excluded": bool(entry and entry.is_excluded),
                    # C6: SCORM completion/success ride in entry notes.
                    "notes": entry.notes if visible else "",
                })
            student_rows.append({
                "id": stu.id,
                "name": stu.get_full_name(),
                "staff_id": stu.staff_id,
                "avatar_url": avatar_url_for(stu),
                "scores": score_rows,
                "total": float(result["total"]),
                "letter_grade": result["letter_grade"],
                "points_earned": (
                    float(result["points_earned"])
                    if result["points_earned"] is not None else None
                ),
                "points_possible": (
                    float(result["points_possible"])
                    if result["points_possible"] is not None else None
                ),
                "calculation_values": {
                    str(info["id"]): (
                        float(info["percentage"])
                        if info["percentage"] is not None else None
                    )
                    for info in result["calculation_columns"]
                    if sees_class or info["is_published"]
                },
            })

        payload = {
            "offering_id": int(offering_id),
            "overall_grade_mode": offering.overall_grade_mode,
            "overall_grade_formula": offering.overall_grade_formula,
            "auto_zero_enabled": data["settings"].auto_zero_enabled,
            "aggregation": data["settings"].aggregation,
            "components": [
                {
                    "id": c.id,
                    "name": c.name,
                    "max_score": str(c.max_score),
                    "weight": str(c.weight),
                    "category_id": c.category_id,
                    "hidden": c.hidden,
                    "is_extra_credit": c.is_extra_credit,
                    "due_at": c.due_at.isoformat() if c.due_at else None,
                    "scorm_package_id": c.scorm_package_id,
                    "source": "scorm" if c.scorm_package_id else None,
                }
                for c in components
            ],
            "categories": [
                {
                    "id": c.id,
                    "name": c.name,
                    "parent_id": c.parent_id,
                    "weight": str(c.weight),
                    "aggregation": c.aggregation,
                    "hidden": c.hidden,
                }
                for c in categories
            ],
            "calculation_columns": [
                {
                    "id": c.id,
                    "name": c.name,
                    "formula": c.formula,
                    "is_published": c.is_published,
                    "weight": str(c.weight),
                }
                for c in calc_columns
            ],
            "students": student_rows,
        }
        _audit_sensitive_read(
            actor=request.user,
            # A learner's own row is a self-read, not an officer reading
            # someone else's record — auditing it as "bulk" would bury the
            # real burst signal this exists to catch.
            target_user=None if sees_class else request.user,
            record_type="score_grid",
            scope="offering" if sees_class else "student",
            frequency=frequency,
            offering_id=int(offering_id),
        )
        return Response(payload)

    @action(detail=False, methods=["get"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def csv_export(self, request):
        """GET /score-entries/csv_export/?offering_id=N — grading matrix CSV
        for offline spreadsheet editing (suggested-feature 4.1)."""
        import csv as csv_mod

        from academic.services.gradebook_csv_service import export_gradebook_csv

        offering = self._offering_for_csv(request)
        if offering is None:
            return Response(
                {"detail": "Valid offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        text = export_gradebook_csv(offering=offering)
        response = HttpResponse(text, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="gradebook-{offering.id}.csv"'
        )
        return response

    @action(detail=False, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def csv_diff(self, request):
        """POST /score-entries/csv_diff/?offering_id=N — inspect an uploaded
        CSV without committing. Body: {"csv": "..."} or multipart 'file'.
        Returns per-cell diffs for review (suggested-feature 4.1)."""
        from academic.services.gradebook_csv_service import diff_gradebook_csv

        offering = self._offering_for_csv(request)
        if offering is None:
            return Response(
                {"detail": "Valid offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        csv_text = request.data.get("csv")
        if not csv_text and request.FILES.get("file"):
            csv_text = request.FILES["file"].read().decode("utf-8-sig")
        if not csv_text:
            return Response(
                {"detail": "Provide the CSV body as 'csv' or a 'file' upload."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result = diff_gradebook_csv(offering=offering, csv_text=csv_text)
        return Response({
            "rows": result.rows,
            "updates": result.updates,
            "creates": result.creates,
            "skipped": result.skipped,
            "errors": result.errors,
            "cells": [
                {
                    "student_id": c.student_id,
                    "student_name": c.student_name,
                    "component_id": c.component_id,
                    "component_name": c.component_name,
                    "current_score": c.current_score,
                    "new_score": c.new_score,
                    "action": c.action,
                }
                for c in result.cells
            ],
        })

    @action(detail=False, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def csv_apply(self, request):
        """POST /score-entries/csv_apply/ — commit reviewed cells.
        Body: {"offering_id": N, "cells": [
            {"student_id": N, "component_id": N, "earned_score": "45.50"}, ...
        ]} (suggested-feature 4.1)."""
        from academic.services.gradebook_csv_service import apply_gradebook_csv

        offering = self._offering_for_csv(request)
        if offering is None:
            return Response(
                {"detail": "Valid offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        cells = request.data.get("cells") or []
        if not cells:
            return Response(
                {"detail": "cells are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result = apply_gradebook_csv(offering=offering, cells=cells, actor=request.user)
        return Response({
            "applied": result.applied,
            "rejected": result.rejected,
            "errors": result.errors,
        })

    @staticmethod
    def _offering_for_csv(request):
        from academic.models import CourseOffering

        try:
            offering_id = int(request.query_params.get("offering_id") or 0)
        except (TypeError, ValueError):
            return None
        return CourseOffering.objects.filter(id=offering_id).first()

    @action(detail=False, methods=["get", "post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def lock(self, request):
        """Grade-entry lock (suggested-feature 4.3).

        GET  /score-entries/lock/?offering_id=N — who currently holds it
             (status for the gradebook toolbar badge).
        POST /score-entries/lock/ {"offering_id": N} — hold it while editing;
             re-entrant for the holder. Returns 409 with lock_holder when
             another grader holds it.
        """
        from academic.services.grade_lock_service import (
            acquire_grade_lock, current_lock_holder, LOCK_TTL_SECONDS,
        )

        if request.method == "GET":
            raw = request.query_params.get("offering_id") or 0
            try:
                offering_id = int(raw)
            except (TypeError, ValueError):
                offering_id = 0
            if not offering_id:
                return Response(
                    {"detail": "offering_id is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            holder = current_lock_holder(offering_id=offering_id)
            me = f"user:{request.user.id}"
            return Response({
                "locked": holder is not None,
                "lock_holder": holder,
                "mine": holder == me,
            })

        offering_id = request.data.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        holder = f"user:{request.user.id}"
        if acquire_grade_lock(offering_id=offering_id, holder=holder):
            return Response({"locked": True, "ttl": LOCK_TTL_SECONDS})
        other = current_lock_holder(offering_id=offering_id) or "another grader"
        return Response(
            {
                "locked": False,
                "lock_holder": other,
                "detail": (
                    f"{other} is editing grades for this offering. "
                    "Try again when they are done."
                ),
            },
            status=status.HTTP_409_CONFLICT,
        )

    @action(detail=False, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def unlock(self, request):
        """POST /score-entries/unlock/ — release the lock when done editing.
        Body: {"offering_id": N}. Only the holder can release."""
        from academic.services.grade_lock_service import release_grade_lock

        offering_id = request.data.get("offering_id")
        if offering_id:
            release_grade_lock(offering_id=offering_id, holder=f"user:{request.user.id}")
        return Response({"locked": False})

    @action(detail=False, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def bulk_scores(self, request):
        """POST /score-entries/bulk_scores/ — create/update many scores at once.

        Body: {"offering_id": N, "scores": [
            {"student_id": N, "component_id": N, "earned_score": "45.50"},
            ...
        ]}

        Suggested-feature 4.3: concurrent grade-entry soft-lock. A short-lived
        Redis lock (academic.services.grade_lock_service) serializes bulk
        writes per offering — a second grader gets 409 instead of silently
        overwriting the first grader's cells. Pass force=true to bypass the
        lock (registrar corrections).
        """
        from academic.services.grade_lock_service import (
            GradebookLocked, acquire_grade_lock, current_lock_holder,
            release_grade_lock,
        )

        offering_id = request.data.get("offering_id")
        entries = request.data.get("scores", [])
        if not offering_id or not entries:
            return Response(
                {"detail": "offering_id and scores are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        holder = f"user:{request.user.id}"
        # Did the caller already hold the lock (explicit "Lock" control in
        # the UI)? If so this save must not release it afterwards — the
        # grader is still editing.
        pre_held = current_lock_holder(offering_id=offering_id) == holder
        force = str(request.data.get("force", "")).lower() in ("true", "1", "yes")
        if not force and not acquire_grade_lock(offering_id=offering_id, holder=holder):
            other = current_lock_holder(offering_id=offering_id) or "another grader"
            return Response(
                {
                    "detail": (
                        "Another grader is editing scores for this offering. "
                        "Retry in a few seconds or pass force=true to override."
                    ),
                    "lock_holder": other,
                },
                status=status.HTTP_409_CONFLICT,
            )

        try:
            created = 0
            updated = 0
            from academic.services import gradebook_service
            locked_skipped = 0
            for entry in entries:
                sid = entry.get("student_id")
                cid = entry.get("component_id")
                earned = entry.get("earned_score")
                existing = ScoreEntry.objects.filter(
                    student_id=sid, component_id=cid,
                ).first()
                if existing is not None and existing.is_locked:
                    locked_skipped += 1
                    continue
                old_score = existing.earned_score if existing else None
                old_status = existing.status if existing else ""
                requested_status = entry.get("status")
                if requested_status in ("exempt", "excused"):
                    defaults = {
                        "earned_score": None,
                        "status": requested_status,
                        "graded_by": request.user,
                        "graded_at": timezone.now(),
                    }
                else:
                    defaults = {
                        "earned_score": Decimal(earned) if earned is not None else None,
                        "status": "graded" if earned is not None else "pending",
                        "graded_by": request.user,
                        "graded_at": timezone.now(),
                    }
                score_obj, was_created = ScoreEntry.objects.update_or_create(
                    student_id=sid,
                    component_id=cid,
                    defaults=defaults,
                )
                gradebook_service.log_grade_change(
                    score_obj, "created" if was_created else "updated",
                    actor=request.user, reason="bulk score entry",
                    old_score=old_score, old_status=old_status,
                )
                if was_created:
                    created += 1
                else:
                    updated += 1
        finally:
            if not pre_held:
                release_grade_lock(offering_id=offering_id, holder=holder)

        return Response({
            "detail": (
                f"{created} scores created, {updated} updated, "
                f"{locked_skipped} locked skipped."
            ),
            "created": created,
            "updated": updated,
            "locked_skipped": locked_skipped,
        })


class GradeRecordViewSet(viewsets.ModelViewSet):
    """CRUD for GradeRecord with publish/correct workflow actions."""
    queryset = GradeRecord.objects.select_related(
        "student", "course_offering__course",
    ).all()
    serializer_class = GradeRecordSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["created_at", "total_score", "letter_grade"]
    ordering = ["-created_at"]

    def get_queryset(self):
        qs = super().get_queryset()
        student_id = self.request.query_params.get("student_id")
        if student_id:
            qs = qs.filter(student_id=student_id)
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        state_filter = self.request.query_params.get("state")
        if state_filter:
            qs = qs.filter(state=state_filter)
        if getattr(self.request.user, "role", None) == "student":
            # Students only see their own published grade records.
            qs = qs.filter(
                student=self.request.user,
                state__in=("published", "corrected"),
            )
        return qs

    @require_perm(Permission.GRADEBOOK_VIEW)
    def list(self, request, *args, **kwargs):
        frequency, student = _guard_sensitive_read(request)
        response = super().list(request, *args, **kwargs)
        _audit_sensitive_read(
            actor=request.user,
            target_user=student,
            record_type="grade_record",
            scope="student" if student is not None else "bulk",
            frequency=frequency,
            student_id=request.query_params.get("student_id"),
            offering_id=request.query_params.get("offering_id"),
            state=request.query_params.get("state"),
        )
        return response

    @require_perm(Permission.GRADEBOOK_VIEW)
    def retrieve(self, request, *args, **kwargs):
        record = self.get_object()
        frequency = guard_record_access(
            request.user, record.student, request)
        response = super().retrieve(request, *args, **kwargs)
        _audit_sensitive_read(
            actor=request.user,
            target_user=record.student,
            record_type="grade_record",
            scope="record",
            frequency=frequency,
            grade_record_id=record.id,
            letter_grade=record.letter_grade,
        )
        return response

    @require_perm(Permission.GRADEBOOK_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.GRADEBOOK_EDIT)
    def publish(self, request, pk=None):
        """POST /grade-records/{id}/publish/ — publish a grade record.

        Uses the course's bound grading scale (row #42): the scale is
        snapshotted into the record at publication time for audit.
        """
        record = self.get_object()
        try:
            from academic.services import gradebook_service

            record.publish(
                published_by=request.user,
                grading_scale=gradebook_service.grading_scale_for(
                    record.course_offering,
                ),
            )
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(record)
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.GRADEBOOK_EDIT)
    def correct(self, request, pk=None):
        """POST /grade-records/{id}/correct/ — create a corrected grade version."""
        record = self.get_object()
        new_total = request.data.get("total_score")
        new_letter = request.data.get("letter_grade", "")
        reason = request.data.get("reason", "")

        if new_total is None:
            return Response(
                {"detail": "total_score is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            corrected = record.correct(
                new_total_score=Decimal(str(new_total)),
                new_letter_grade=new_letter,
                authorized_by=request.user,
                reason=reason,
            )
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(corrected)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.GRADEBOOK_EDIT)
    def calculate(self, request, pk=None):
        """POST /grade-records/{id}/calculate/ — recalculate grade from scores."""
        record = self.get_object()
        result = GradeCalculator.from_scores_for_student(
            course_offering_id=record.course_offering_id,
            student_id=record.student_id,
        )
        record.total_score = result["total"]
        record.calculation_breakdown = result
        record.save(update_fields=["total_score", "calculation_breakdown"])
        serializer = self.get_serializer(record)
        return Response(serializer.data)


class GradingScaleViewSet(viewsets.ModelViewSet):
    """CRUD for GradingScale with nested GradePoints."""
    queryset = GradingScale.objects.prefetch_related("grade_points").all()
    serializer_class = GradingScaleSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["name", "created_at"]
    ordering = ["name"]

    def get_queryset(self):
        qs = super().get_queryset()
        institution_id = self.request.query_params.get("institution_id")
        if institution_id:
            qs = qs.filter(institution_id=institution_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class GradePointViewSet(viewsets.ModelViewSet):
    """CRUD for GradePoint (individual letter grades within a GradingScale)."""
    queryset = GradePoint.objects.select_related("grading_scale").all()
    serializer_class = GradePointSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["sort_order", "letter_grade"]
    ordering = ["sort_order"]

    def get_queryset(self):
        qs = super().get_queryset()
        scale_id = self.request.query_params.get("scale_id")
        if scale_id:
            qs = qs.filter(grading_scale_id=scale_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class CourseVersionViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only view for CourseVersion audit records."""
    queryset = CourseVersion.objects.select_related("course", "created_by").all()
    serializer_class = CourseVersionSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["version_number", "created_at"]
    ordering = ["-created_at"]

    def get_queryset(self):
        qs = super().get_queryset()
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)


# ---------------------------------------------------------------------------
# Reference Data ViewSets (TG-2.1)
# ---------------------------------------------------------------------------

class InstitutionViewSet(viewsets.ModelViewSet):
    queryset = Institution.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "short_name"]
    ordering_fields = ["name", "created_at"]
    ordering = ["name"]

    def get_serializer_class(self):
        from .reference_serializers import InstitutionSerializer
        return InstitutionSerializer

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class DepartmentViewSet(viewsets.ModelViewSet):
    queryset = Department.objects.select_related("institution", "head").all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "code"]
    ordering_fields = ["name", "code", "created_at"]
    ordering = ["institution", "name"]

    def get_serializer_class(self):
        from .reference_serializers import DepartmentSerializer
        return DepartmentSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        institution_id = self.request.query_params.get("institution_id")
        if institution_id:
            qs = qs.filter(institution_id=institution_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class ProgramViewSet(viewsets.ModelViewSet):
    queryset = Program.objects.select_related("institution", "department").all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "code"]
    ordering_fields = ["name", "code", "created_at"]
    ordering = ["institution", "code"]

    def get_serializer_class(self):
        from .reference_serializers import ProgramSerializer
        return ProgramSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        institution_id = self.request.query_params.get("institution_id")
        if institution_id:
            qs = qs.filter(institution_id=institution_id)
        dept_id = self.request.query_params.get("department_id")
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class AcademicSessionViewSet(viewsets.ModelViewSet):
    queryset = AcademicSession.objects.select_related("institution").all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "code"]
    ordering_fields = ["name", "code", "start_date"]
    ordering = ["-start_date"]

    def get_serializer_class(self):
        from .reference_serializers import AcademicSessionSerializer
        return AcademicSessionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        inst_id = self.request.query_params.get("institution_id")
        if inst_id:
            qs = qs.filter(institution_id=inst_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class TermViewSet(viewsets.ModelViewSet):
    queryset = Term.objects.select_related("session__institution").all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "code"]
    ordering_fields = ["name", "code", "start_date"]
    ordering = ["-start_date"]

    def get_serializer_class(self):
        from .reference_serializers import TermSerializer
        return TermSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        session_id = self.request.query_params.get("session_id")
        if session_id:
            qs = qs.filter(session_id=session_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

def _get_all_module_ids(course_id: int) -> set[int]:
    """Recursively collect all module IDs in a course, including nested modules.

    Walks the module tree via the ``parent`` ForeignKey so that content items
    living in deeply-nested modules are also indexed by the type-ahead search
    (SRCH-04).
    """
    visited: set[int] = set()

    def _walk(module_id: int):
        if module_id in visited:
            return
        visited.add(module_id)
        # Enrollee this module's children
        for child in CourseModule.objects.filter(parent_id=module_id):
            _walk(child.id)

    # Start with all top-level modules (parent IS NULL)
    for top in CourseModule.objects.filter(course_id=course_id, parent__isnull=True):
        _walk(top.id)

    return visited


class ContentSearchView(APIView):
    """Type-ahead title search across a course's full content tree (SRCH-01..04)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from academic.models.course import CourseModule, ContentItem
        from academic.services.course_access import course_access
        course_id = request.query_params.get("course_id")
        q = (request.query_params.get("q") or "").strip()
        if not course_id or not q:
            return DRFResponse([])
        try:
            course = CourseModule.objects.filter(course_id=course_id).first().course
        except Exception:
            course = None
        if course is not None:
            access = course_access(request.user, course.id)
            if not (access.is_member or access.is_staff):
                return DRFResponse({"detail": "not a member"}, status=403)
        # Optional filters (SRCH-02..04): content_type, module_id, and
        # searching inside the item body, not just the title.
        content_type = (request.query_params.get("content_type") or "").strip()
        module_id = request.query_params.get("module_id")
        search_body = request.query_params.get("search_body", "").lower() in ("1", "true", "yes")

        all_module_ids = _get_all_module_ids(int(course_id))
        qs = ContentItem.objects.filter(module_id__in=all_module_ids)
        if content_type:
            qs = qs.filter(content_type=content_type)
        if module_id:
            qs = qs.filter(module_id=module_id)
        if search_body:
            qs = qs.filter(
                Q(title__icontains=q) | Q(body__icontains=q)
            )
        else:
            qs = qs.filter(title__icontains=q)

        items = qs.select_related("module").order_by("module__order", "order")[:25]
        results = [
            {
                "id": ci.id,
                "title": ci.title,
                "content_type": ci.content_type,
                "module_id": ci.module_id,
                "module_title": ci.module.title,
                "module_order": ci.module.order,
                "snippet": (ci.body or "")[:120] if search_body else "",
            }
            for ci in items
        ]
        return DRFResponse(results)

class CourseMapView(APIView):
    """Course map: per-learner covered/remaining modules (§7)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from academic.services.course_map_service import (
            learner_course_map, instructor_course_map, admin_course_map,
        )
        from academic.models.course import Course
        from core_platform.rbac import has_permission, Permission
        course_id = request.query_params.get("course_id")
        if not course_id:
            return DRFResponse({"detail": "course_id required"}, status=400)
        user_id = request.query_params.get("user_id")
        try:
            course = Course.objects.get(pk=course_id)
        except Course.DoesNotExist:
            return DRFResponse({"detail": "course not found"}, status=404)
        # RBAC: learner sees own; instructor/admin can see others
        target_user = request.user
        if user_id and str(user_id) != str(request.user.id):
            if not (has_permission(request.user, Permission.COURSE_EDIT)
                    or has_permission(request.user, Permission.TENANT_MANAGE)):
                return DRFResponse({"detail": "forbidden"}, status=403)
            from accounts.models.custom_user import CustomUser
            target_user = CustomUser.objects.get(pk=user_id)
        # Admin/cohort view if requested
        view = request.query_params.get("view", "learner")
        if view == "cohort" and (has_permission(request.user, Permission.COURSE_EDIT)
                                 or has_permission(request.user, Permission.TENANT_MANAGE)):
            return DRFResponse(instructor_course_map(course.id))
        return DRFResponse(learner_course_map(course.id, target_user))
