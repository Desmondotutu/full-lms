"""
Course Map API Views

API endpoints for Course Map functionality (UTOP §7):
- GET /api/course-map/student/?course_id=<id>
- GET /api/course-map/instructor/?course_id=<id>
- GET /api/course-map/cohort/?course_id=<id>
"""

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.viewsets import ViewSet

from academic.models.course import Course
from academic.services.course_map_service import DEFAULT_COVERED_RULE, CourseMapService
from core_platform.rbac import Permission, require_perm


class CourseMapViewSet(ViewSet):
    """
    Course Map API endpoints for instructor, student, and admin dashboards.

    Each endpoint returns a course map computed by CourseMapService.
    The "covered" rule is configurable via the query parameter:
    ?covered_rule=optionA|optionB|optionC (default: optionA)
    """

    def get_course(self, course_id):
        """Helper: resolve course from ID."""
        return get_object_or_404(Course, pk=course_id)

    @action(detail=False, methods=["get"], url_path="student")
    @require_perm(Permission.COURSE_VIEW)
    def student_map(self, request):
        """
        GET /api/course-map/student/?course_id=<id>
        Return a course map for the requesting student.

        Query parameters:
        - covered_rule: "optionA|optionB|optionC" (default: optionA)
        """
        course_id = request.query_params.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        course = self.get_course(course_id)
        covered_rule = request.query_params.get("covered_rule", DEFAULT_COVERED_RULE)

        if covered_rule not in ("optionA", "optionB", "optionC"):
            return Response(
                {"detail": "covered_rule must be 'optionA', 'optionB', or 'optionC'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        service = CourseMapService(covered_rule=covered_rule)
        map_data = service.for_student(course, request.user)
        return Response(map_data)

    @action(detail=False, methods=["get"], url_path="instructor")
    @require_perm(Permission.COURSE_VIEW)
    def instructor_map(self, request):
        """
        GET /api/course-map/instructor/?course_id=<id>
        Return a course map for instructor dashboard (per-learner view).

        Query parameters:
        - covered_rule: "optionA|optionB|optionC" (default: optionA)
        """
        course_id = request.query_params.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        course = self.get_course(course_id)
        covered_rule = request.query_params.get("covered_rule", DEFAULT_COVERED_RULE)

        if covered_rule not in ("optionA", "optionB", "optionC"):
            return Response(
                {"detail": "covered_rule must be 'optionA', 'optionB', or 'optionC'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        service = CourseMapService(covered_rule=covered_rule)
        map_data = service.for_instructor(course, request.user)
        return Response(map_data)

    @action(detail=False, methods=["get"], url_path="cohort")
    @require_perm(Permission.COURSE_VIEW)
    def cohort_map(self, request):
        """
        GET /api/course-map/cohort/?course_id=<id>
        Return a cohort-level course map for admin dashboard.

        Query parameters:
        - covered_rule: "optionA|optionB|optionC" (default: optionA)
        """
        course_id = request.query_params.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        course = self.get_course(course_id)
        covered_rule = request.query_params.get("covered_rule", DEFAULT_COVERED_RULE)

        if covered_rule not in ("optionA", "optionB", "optionC"):
            return Response(
                {"detail": "covered_rule must be 'optionA', 'optionB', or 'optionC'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        service = CourseMapService(covered_rule=covered_rule)
        map_data = service.for_course_cohort(course)
        return Response(map_data)

    @action(detail=False, methods=["get"], url_path="admin")
    @require_perm(Permission.TENANT_MANAGE)
    def admin_dashboard_map(self, request):
        """
        GET /api/course-map/admin/?covered_rule=optionA|optionB|optionC

        Institutional admin dashboard: all active courses with per-student
        and per-instructor completion rates and status.
        """
        from academic.services.course_map_service import CourseMapService

        covered_rule = request.query_params.get("covered_rule", "optionA")
        if covered_rule not in ("optionA", "optionB", "optionC"):
            return Response(
                {"detail": "covered_rule must be 'optionA', 'optionB', or 'optionC'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        service = CourseMapService(covered_rule=covered_rule)
        return Response(service.admin_dashboard_map(covered_rule=covered_rule))

    @action(detail=False, methods=["get"], url_path="preview")
    @require_perm(Permission.COURSE_VIEW)
    def preview_map(self, request):
        """
        GET /api/course-map/preview/?course_id=<id>
        Return a course map for instructor preview (what a learner would see).

        Query parameters:
        - covered_rule: "optionA|optionB|optionC" (default: optionA)
        """
        course_id = request.query_params.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        course = self.get_course(course_id)
        covered_rule = request.query_params.get("covered_rule", DEFAULT_COVERED_RULE)

        if covered_rule not in ("optionA", "optionB", "optionC"):
            return Response(
                {"detail": "covered_rule must be 'optionA', 'optionB', or 'optionC'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        service = CourseMapService(covered_rule=covered_rule)
        # The preview uses the learner view (no enrollment, no staff bypass)
        learner_view = service._learner_view_for_preview(course)
        return Response(
            {
                "course_id": course.id,
                "course_code": course.code,
                "course_title": course.title,
                "preview": True,
                "modules": learner_view,
            }
        )
