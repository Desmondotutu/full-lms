"""Phase 4 gradebook APIs: categories, settings, report, history."""
from decimal import Decimal

from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import (
    CourseOffering,
    Enrollment,
    GradebookSettings,
    GradeCategory,
    GradeHistory,
)
from academic.services import gradebook_service
from academic.services.course_access import course_access

from .course_access_permissions import (
    IsCourseMember,
    restrict_to_member_courses,
)
from .gradebook_serializers import (
    GradebookSettingsSerializer,
    GradeCategorySerializer,
    GradeHistorySerializer,
)


def _can_edit_gradebook(user, course_id):
    if not course_id:
        return False
    return course_access(user, course_id).is_staff


def _lookup_offering_course(validated_data):
    offering = validated_data.get("course_offering")
    return offering.course_id if offering is not None else None


class GradeCategoryViewSet(viewsets.ModelViewSet):
    queryset = GradeCategory.objects.select_related(
        "course_offering__course", "parent",
    ).all()
    serializer_class = GradeCategorySerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = restrict_to_member_courses(
            super().get_queryset(), self.request.user,
            course_lookup="course_offering__course",
        )
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        course_id = _lookup_offering_course(serializer.validated_data)
        if not _can_edit_gradebook(request.user, course_id):
            return Response(
                {"detail": "You cannot edit this gradebook."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def _check_instance(self, request, instance):
        if not _can_edit_gradebook(
            request.user, instance.course_offering.course_id,
        ):
            return Response(
                {"detail": "You cannot edit this gradebook."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def update(self, request, *args, **kwargs):
        denied = self._check_instance(request, self.get_object())
        if denied:
            return denied
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        denied = self._check_instance(request, self.get_object())
        if denied:
            return denied
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self._check_instance(request, self.get_object())
        if denied:
            return denied
        return super().destroy(request, *args, **kwargs)


class GradebookSettingsViewSet(viewsets.ModelViewSet):
    """GET/PATCH the root aggregation setting for an offering."""

    queryset = GradebookSettings.objects.select_related("course_offering__course").all()
    serializer_class = GradebookSettingsSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = restrict_to_member_courses(
            super().get_queryset(), self.request.user,
            course_lookup="course_offering__course",
        )
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        course_id = _lookup_offering_course(serializer.validated_data)
        if not _can_edit_gradebook(request.user, course_id):
            return Response(
                {"detail": "You cannot edit this gradebook."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not _can_edit_gradebook(
            request.user, instance.course_offering.course_id,
        ):
            return Response(
                {"detail": "You cannot edit this gradebook."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not _can_edit_gradebook(
            request.user, instance.course_offering.course_id,
        ):
            return Response(
                {"detail": "You cannot edit this gradebook."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().partial_update(request, *args, **kwargs)


class GradeHistoryViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = GradeHistory.objects.select_related(
        "student", "component", "changed_by", "course_offering__course",
    ).all()
    serializer_class = GradeHistorySerializer
    permission_classes = [IsAuthenticated, IsCourseMember]

    def get_queryset(self):
        qs = restrict_to_member_courses(
            super().get_queryset(), self.request.user,
            course_lookup="course_offering__course",
        )
        params = self.request.query_params
        if params.get("offering_id"):
            qs = qs.filter(course_offering_id=params["offering_id"])
        if params.get("student_id"):
            qs = qs.filter(student_id=params["student_id"])
        if params.get("component_id"):
            qs = qs.filter(component_id=params["component_id"])
        # Students may only read their own history.
        is_staff = False
        if params.get("offering_id"):
            course_id = CourseOffering.objects.filter(
                id=params["offering_id"],
            ).values_list("course_id", flat=True).first()
            if course_id:
                is_staff = course_access(self.request.user, course_id).is_staff
        if not is_staff:
            qs = qs.filter(student=self.request.user)
        return qs


def _jsonable(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _jsonable(val) for key, val in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


class GradebookReportView(APIView):
    """GET /api/offerings/<id>/gradebook/report/?student_id=N"""

    permission_classes = [IsAuthenticated, IsCourseMember]

    def get(self, request, offering_id):
        offering = CourseOffering.objects.filter(id=offering_id).select_related(
            "course",
        ).first()
        if offering is None:
            return Response(
                {"detail": "Offering not found."}, status=status.HTTP_404_NOT_FOUND,
            )
        access = course_access(request.user, offering.course_id)
        if not access.is_member:
            return Response(
                {"detail": "You cannot view this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        student_param = request.query_params.get("student_id")
        if student_param:
            try:
                target_id = int(student_param)
            except (TypeError, ValueError):
                return Response(
                    {"student_id": "Enter a valid id."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if target_id != request.user.id and not access.is_staff:
                return Response(
                    {"detail": "You cannot view another student's grades."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            from accounts.models import CustomUser
            student = CustomUser.objects.filter(id=target_id).first()
            if student is None:
                return Response(
                    {"detail": "Student not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if not access.is_staff:
                report = gradebook_service.report_for_student(offering, student)
            else:
                report = gradebook_service.calculate_student(offering, student)
            return Response(_jsonable(report))
        if access.is_staff:
            students = [
                e.student for e in Enrollment.objects.filter(
                    course_offering=offering, status="active",
                ).select_related("student").order_by("student__last_name", "student_id")
            ]
            scale = gradebook_service.grading_scale_for(offering)
            rows = []
            aggregation = "weighted"
            for index, student in enumerate(students):
                result = gradebook_service.calculate_student(
                    offering, student, scale=scale,
                )
                if index == 0:
                    aggregation = result["aggregation"]
                rows.append({
                    "student": student.id,
                    "student_name": student.get_full_name(),
                    "total": float(result["total"]),
                    "letter_grade": result["letter_grade"],
                    "grade_point": result["grade_point"],
                    "grading_scale_name": result["grading_scale_name"],
                })
            return Response({
                "offering": offering.id,
                "aggregation": aggregation,
                "students": rows,
            })
        report = gradebook_service.report_for_student(offering, request.user)
        return Response(_jsonable(report))
