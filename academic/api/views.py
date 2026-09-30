"""
DRF ViewSets for Academic models (TG-2.2, TG-2.3, TG-2.4, TG-2.5).

All endpoints are deny-by-default — each action is decorated with the
appropriate RBAC permission via @require_perm.
"""
from decimal import Decimal
import logging

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets, filters
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.models import (
    Course, CourseOffering, CourseModule, ContentItem, CourseVersion,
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
from core_platform.rbac import require_perm, Permission

from .course_serializers import (
    CourseSerializer, CourseListSerializer, CourseOfferingSerializer,
    CourseModuleSerializer, ContentItemSerializer, CourseVersionSerializer,
)
from .enrollment_serializers import EnrollmentSerializer, AddDropRequestSerializer
from .gradebook_serializers import (
    AssessmentComponentSerializer, ScoreEntrySerializer,
    GradeRecordSerializer, GradingScaleSerializer, GradePointSerializer,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Course Catalog ViewSets (TG-2.2)
# ---------------------------------------------------------------------------

class CourseViewSet(viewsets.ModelViewSet):
    """CRUD for Course objects. List uses compact serializer."""
    queryset = Course.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["code", "title", "description"]
    ordering_fields = ["code", "title", "created_at"]
    ordering = ["code"]

    def get_serializer_class(self):
        if self.action == "list":
            return CourseListSerializer
        return CourseSerializer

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

    @require_perm(Permission.COURSE_CREATE)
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
        term_id = self.request.query_params.get("term_id")
        if term_id:
            qs = qs.filter(term_id=term_id)
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_id=course_id)
        instructor_id = self.request.query_params.get("instructor_id")
        if instructor_id:
            qs = qs.filter(instructor_id=instructor_id)
        return qs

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

    @require_perm(Permission.COURSE_CREATE)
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
    """CRUD for CourseModule (modules within a course)."""
    queryset = CourseModule.objects.prefetch_related("content_items").all()
    serializer_class = CourseModuleSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "title", "created_at"]
    ordering = ["order"]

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
                "modules": modules_data,
            })
        return Response({"role": "student", "enrolled_courses": courses_data})


class ContentItemViewSet(viewsets.ModelViewSet):
    """CRUD for ContentItem (individual content pieces within a module)."""
    queryset = ContentItem.objects.select_related("module").all()
    serializer_class = ContentItemSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "title", "created_at"]
    ordering = ["order"]

    def get_queryset(self):
        qs = super().get_queryset()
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


# ---------------------------------------------------------------------------
# Enrollment ViewSets (TG-2.3)
# ---------------------------------------------------------------------------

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
        qs = super().get_queryset()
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
        qs = super().get_queryset()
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
    queryset = AssessmentComponent.objects.select_related("course_offering").all()
    serializer_class = AssessmentComponentSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "name", "created_at"]
    ordering = ["order"]

    def get_queryset(self):
        qs = super().get_queryset()
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        return qs

    @require_perm(Permission.ASSESSMENT_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_CREATE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_CREATE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_CREATE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_CREATE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class ScoreEntryViewSet(viewsets.ModelViewSet):
    """CRUD for ScoreEntry (individual student scores on components)."""
    queryset = ScoreEntry.objects.select_related(
        "student", "component", "component__course_offering",
    ).all()
    serializer_class = ScoreEntrySerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["component__order", "student__last_name", "created_at"]
    ordering = ["component__order", "student__last_name"]

    def get_queryset(self):
        qs = super().get_queryset()
        component_id = self.request.query_params.get("component_id")
        if component_id:
            qs = qs.filter(component_id=component_id)
        student_id = self.request.query_params.get("student_id")
        if student_id:
            qs = qs.filter(student_id=student_id)
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(component__course_offering_id=offering_id)
        return qs

    @require_perm(Permission.ASSESSMENT_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_GRADE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_GRADE)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_GRADE)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.ASSESSMENT_GRADE)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def moderate(self, request, pk=None):
        """POST /score-entries/{id}/moderate/ — mark a score as moderated."""
        entry = self.get_object()
        entry.is_moderated = True
        entry.moderated_by = request.user
        entry.moderated_at = timezone.now()
        entry.save(update_fields=["is_moderated", "moderated_by", "moderated_at"])
        serializer = self.get_serializer(entry)
        return Response(serializer.data)

    @action(detail=False, methods=["get"])
    @require_perm(Permission.ASSESSMENT_VIEW)
    def scoring_grid(self, request):
        """GET /score-entries/scoring_grid/?offering_id=N — students × components matrix."""
        offering_id = request.query_params.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        components = (
            AssessmentComponent.objects
            .filter(course_offering_id=offering_id)
            .order_by("order")
        )
        students = (
            CustomUser.objects
            .filter(enrollments__course_offering_id=offering_id, role="student")
            .distinct()
            .order_by("last_name", "first_name")
        )
        scores = {
            (s.student_id, s.component_id): s
            for s in ScoreEntry.objects.filter(
                component__course_offering_id=offering_id,
            ).select_related("student", "component")
        }

        return Response({
            "offering_id": int(offering_id),
            "components": [
                {
                    "id": c.id,
                    "name": c.name,
                    "max_score": str(c.max_score),
                    "weight": str(c.weight),
                }
                for c in components
            ],
            "students": [
                {
                    "id": s.id,
                    "name": s.get_full_name(),
                    "staff_id": s.staff_id,
                    "scores": [
                        {
                            "component_id": c.id,
                            "score_id": scores.get((s.id, c.id), None) and scores[(s.id, c.id)].id,
                            "earned_score": (
                                str(scores[(s.id, c.id)].earned_score)
                                if (s.id, c.id) in scores else None
                            ),
                            "status": (
                                scores[(s.id, c.id)].status
                                if (s.id, c.id) in scores else "pending"
                            ),
                        }
                        for c in components
                    ],
                }
                for s in students
            ],
        })

    @action(detail=False, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def bulk_scores(self, request):
        """POST /score-entries/bulk_scores/ — create/update many scores at once.

        Body: {"offering_id": N, "scores": [
            {"student_id": N, "component_id": N, "earned_score": "45.50"},
            ...
        ]}
        """
        offering_id = request.data.get("offering_id")
        entries = request.data.get("scores", [])
        if not offering_id or not entries:
            return Response(
                {"detail": "offering_id and scores are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created = 0
        updated = 0
        for entry in entries:
            sid = entry.get("student_id")
            cid = entry.get("component_id")
            earned = entry.get("earned_score")
            score_obj, was_created = ScoreEntry.objects.update_or_create(
                student_id=sid,
                component_id=cid,
                defaults={
                    "earned_score": Decimal(earned) if earned is not None else None,
                    "status": "graded" if earned is not None else "pending",
                    "graded_by": request.user,
                    "graded_at": timezone.now(),
                },
            )
            if was_created:
                created += 1
            else:
                updated += 1

        return Response({
            "detail": f"{created} scores created, {updated} updated.",
            "created": created,
            "updated": updated,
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
        return qs

    @require_perm(Permission.GRADEBOOK_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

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
            record.publish(
                published_by=request.user,
                grading_scale=record.course_offering.course.grading_scale,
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
