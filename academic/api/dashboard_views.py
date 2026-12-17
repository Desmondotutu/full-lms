"""
Role-aware dashboard API endpoints.

GET /api/dashboard/ — returns dashboard data appropriate to the user's role:
  - platform_admin / institution_admin: system counts (users, courses, enrollments)
  - instructor: their course offerings with enrollment counts
  - student: enrolled courses, grades, GPA (delegates to StudentDashboardService)

Export endpoints:
  - GET /api/dashboard/roster_csv/?offering_id=N — download course roster as CSV
  - GET /api/dashboard/grades_csv/?offering_id=N — download grade report as CSV
  - GET /api/dashboard/enrollment_report_csv/ — download full enrollment report as CSV
"""

import csv
import io

from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.models import (
    Course,
    CourseOffering,
    Enrollment,
    GradeRecord,
)
from accounts.models import CustomUser
from core_platform.rbac import Permission, require_perm


class DashboardViewSet(viewsets.ViewSet):
    """Role-aware dashboard with CSV export actions."""

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """GET /api/dashboard/summary/"""
        user = request.user
        if user.role == "platform_admin":
            return Response(self._platform_dashboard())
        elif user.role == "institution_admin":
            return Response(self._admin_dashboard())
        elif user.role == "instructor":
            return Response(self._instructor_dashboard(user))
        else:
            return Response(self._student_dashboard(user))

    # ------------------------------------------------------------------
    # CSV Export actions (TASK-2.5.5)
    # ------------------------------------------------------------------

    @action(detail=False, methods=["get"])
    @require_perm(Permission.ENROLLMENT_VIEW)
    def roster_csv(self, request):
        """GET /api/dashboard/roster_csv/?offering_id=N — download course roster CSV."""
        offering_id = request.query_params.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id query parameter is required."},
                status=400,
            )

        offering = get_object_or_404(CourseOffering, id=offering_id)
        enrollments = (
            Enrollment.objects.filter(course_offering=offering)
            .select_related("student")
            .order_by("student__last_name", "student__first_name")
        )

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "Student Name",
                "Email",
                "Staff ID",
                "Status",
                "Enrolled At",
                "Dropped At",
            ]
        )
        for e in enrollments:
            writer.writerow(
                [
                    e.student.get_full_name(),
                    e.student.email,
                    e.student.staff_id or "",
                    e.status,
                    str(e.enrolled_at),
                    str(e.dropped_at) if e.dropped_at else "",
                ]
            )

        filename = f"roster_{offering.course.code}_{offering.section}.csv"
        response = HttpResponse(buffer.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @action(detail=False, methods=["get"])
    @require_perm(Permission.GRADEBOOK_VIEW)
    def grades_csv(self, request):
        """GET /api/dashboard/grades_csv/?offering_id=N — download grade report CSV."""
        offering_id = request.query_params.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id query parameter is required."},
                status=400,
            )

        offering = get_object_or_404(CourseOffering, id=offering_id)
        grades = (
            GradeRecord.objects.filter(course_offering=offering)
            .select_related("student")
            .order_by("student__last_name", "student__first_name")
        )

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "Student Name",
                "Email",
                "Staff ID",
                "Total Score (%)",
                "Letter Grade",
                "State",
                "Published At",
            ]
        )
        for g in grades:
            writer.writerow(
                [
                    g.student.get_full_name(),
                    g.student.email,
                    g.student.staff_id or "",
                    str(g.total_score),
                    g.letter_grade,
                    g.state,
                    str(g.published_at) if g.published_at else "",
                ]
            )

        filename = f"grades_{offering.course.code}_{offering.section}.csv"
        response = HttpResponse(buffer.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @action(detail=False, methods=["get"])
    @require_perm(Permission.ENROLLMENT_VIEW)
    def enrollment_report_csv(self, request):
        """GET /api/dashboard/enrollment_report_csv/ — full enrollment report with filters."""
        term_id = request.query_params.get("term_id")
        dept_id = request.query_params.get("department_id")

        qs = Enrollment.objects.select_related(
            "student",
            "course_offering__course",
            "course_offering__term",
            "course_offering__course__department",
        ).order_by(
            "course_offering__term__start_date",
            "course_offering__course__code",
            "student__last_name",
        )

        if term_id:
            qs = qs.filter(course_offering__term_id=term_id)
        if dept_id:
            qs = qs.filter(course_offering__course__department_id=dept_id)

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "Student Name",
                "Email",
                "Staff ID",
                "Course Code",
                "Course Title",
                "Section",
                "Term",
                "Department",
                "Status",
                "Enrolled At",
                "Source",
            ]
        )
        for e in qs:
            writer.writerow(
                [
                    e.student.get_full_name(),
                    e.student.email,
                    e.student.staff_id or "",
                    e.course_offering.course.code,
                    e.course_offering.course.title,
                    e.course_offering.section,
                    e.course_offering.term.name,
                    e.course_offering.course.department.name
                    if e.course_offering.course.department
                    else "",
                    e.status,
                    str(e.enrolled_at),
                    e.enrollment_source,
                ]
            )

        filename = f"enrollment_report_{timezone.now().strftime('%Y%m%d')}.csv"
        response = HttpResponse(buffer.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    # ------------------------------------------------------------------
    # Platform admin dashboard (global view)
    # ------------------------------------------------------------------

    def _platform_dashboard(self):
        """Dashboard for platform admins — the whole single-app deployment."""
        total_users = CustomUser.objects.filter(is_active=True, is_global_user=False).count()

        return {
            "role": "platform_admin",
            "counts": {
                "total_users": total_users,
                "total_courses": Course.objects.count(),
                "total_offerings": CourseOffering.objects.count(),
                "total_enrollments": Enrollment.objects.count(),
                "active_enrollments": Enrollment.objects.filter(status="active").count(),
            },
            "recent_users": list(
                CustomUser.objects.order_by("-id")[:10].values("id", "email", "role", "is_active")
            ),
        }

    # ------------------------------------------------------------------
    # Admin dashboard
    # ------------------------------------------------------------------

    def _admin_dashboard(self, user=None):
        user_counts = dict(
            CustomUser.objects.filter(is_global_user=False)
            .values("role")
            .annotate(count=Count("id"))
            .values_list("role", "count")
        )
        total_users = sum(user_counts.values())
        total_courses = Course.objects.count()
        total_offerings = CourseOffering.objects.count()
        total_enrollments = Enrollment.objects.count()
        active_enrollments = Enrollment.objects.filter(status="active").count()

        # Per-offering enrollment breakdown
        offerings = (
            CourseOffering.objects.select_related("course", "instructor")
            .annotate(enrolled=Count("enrollments"))
            .order_by("course__code", "section")
        )[:20]

        recent_enrollments = list(
            Enrollment.objects.select_related("student", "course_offering__course")
            .order_by("-enrolled_at")[:10]
            .values(
                "id",
                "student__first_name",
                "student__last_name",
                "course_offering__course__code",
                "course_offering__course__title",
                "status",
                "enrolled_at",
            )
        )

        # Enrollment by term (for dashboards)
        enrollment_by_term = list(
            Enrollment.objects.values("course_offering__term__name")
            .annotate(count=Count("id"))
            .order_by("course_offering__term__start_date")
        )

        # Grade distribution
        grade_distribution = list(
            GradeRecord.objects.filter(state__in=["published", "corrected"])
            .values("letter_grade")
            .annotate(count=Count("id"))
            .order_by("letter_grade")
        )

        return {
            "role": "institution_admin",
            "counts": {
                "total_users": total_users,
                "users_by_role": {
                    role: user_counts.get(role, 0)
                    for role in (
                        "institution_admin",
                        "instructor",
                        "student",
                        "transcript_officer",
                        "guest",
                    )
                },
                "total_courses": total_courses,
                "total_offerings": total_offerings,
                "total_enrollments": total_enrollments,
                "active_enrollments": active_enrollments,
            },
            "offerings": [
                {
                    "id": o.id,
                    "course_code": o.course.code,
                    "course_title": o.course.title,
                    "section": o.section,
                    "instructor_name": o.instructor.get_full_name() if o.instructor else None,
                    "status": o.status,
                    "enrollment_count": o.enrolled,
                    "capacity": o.capacity,
                }
                for o in offerings
            ],
            "recent_enrollments": [
                {
                    "id": e["id"],
                    "student_name": f"{e['student__first_name']} {e['student__last_name']}",
                    "course_code": e["course_offering__course__code"],
                    "course_title": e["course_offering__course__title"],
                    "status": e["status"],
                    "enrolled_at": str(e["enrolled_at"]),
                }
                for e in recent_enrollments
            ],
            "enrollment_by_term": [
                {"term": e["course_offering__term__name"], "count": e["count"]}
                for e in enrollment_by_term
            ],
            "grade_distribution": [
                {"grade": g["letter_grade"], "count": g["count"]} for g in grade_distribution
            ],
        }

    # ------------------------------------------------------------------
    # Instructor dashboard
    # ------------------------------------------------------------------

    def _instructor_dashboard(self, user):
        my_offerings = (
            CourseOffering.objects.filter(instructor=user)
            .select_related("course", "term")
            .annotate(enrolled=Count("enrollments"))
            .order_by("course__code", "section")
        )

        # Students in instructor's courses
        my_enrollments = (
            Enrollment.objects.filter(course_offering__instructor=user, status="active")
            .select_related("student", "course_offering__course")
            .order_by("course_offering__course__code", "student__last_name")
        )

        total_students = (
            Enrollment.objects.filter(course_offering__instructor=user, status="active")
            .values("student")
            .distinct()
            .count()
        )

        return {
            "role": "instructor",
            "instructor_name": user.get_full_name(),
            "total_offerings": my_offerings.count(),
            "total_students": total_students,
            "my_courses": [
                {
                    "offering_id": o.id,
                    "course_code": o.course.code,
                    "course_title": o.course.title,
                    "section": o.section,
                    "term": o.term.name,
                    "status": o.status,
                    "enrollment_count": o.enrolled,
                    "capacity": o.capacity,
                    "schedule": f"{o.schedule_days} {o.schedule_start_time}-{o.schedule_end_time}"
                    if o.schedule_days
                    else "",
                    "location": o.location,
                }
                for o in my_offerings
            ],
            "students": [
                {
                    "enrollment_id": e.id,
                    "student_id": e.student_id,
                    "student_name": e.student.get_full_name(),
                    "course_code": e.course_offering.course.code,
                    "course_title": e.course_offering.course.title,
                    "status": e.status,
                }
                for e in my_enrollments
            ],
        }

    # ------------------------------------------------------------------
    # Student dashboard (delegates to existing service)
    # ------------------------------------------------------------------

    def _student_dashboard(self, user):
        from academic.services.student_service import StudentDashboardService

        data = StudentDashboardService.get_dashboard(user)
        data["role"] = "student"
        return data
