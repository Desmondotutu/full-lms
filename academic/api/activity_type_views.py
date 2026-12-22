"""API views for Phase 3 Assignment and Lesson activities."""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import F, Q
from django.http import FileResponse
from django.utils.dateparse import parse_datetime
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import (
    Assignment,
    AssignmentExtension,
    AssignmentFile,
    AssignmentGrade,
    AssignmentSubmission,
    Lesson,
    LessonAttempt,
    LessonOverride,
    LessonPage,
)
from academic.services import assignment_file_service, assignment_service, lesson_service
from academic.services.assignment_service import (
    is_assignment_staff,
    released_grade_for_student,
)
from academic.services.lesson_service import is_lesson_staff
from accounts.models import CustomUser

from .activity_type_serializers import (
    AssignmentExtensionSerializer,
    AssignmentFileSerializer,
    AssignmentGradeSerializer,
    AssignmentSerializer,
    AssignmentSubmissionSerializer,
    LessonAnswerStaffSerializer,
    LessonAttemptSerializer,
    LessonOverrideSerializer,
    LessonPageSerializer,
    LessonSerializer,
)
from .course_access_permissions import restrict_to_member_courses

STAFF_ROLES = ("instructor", "institution_admin", "platform_admin")


def _error(exc):
    if isinstance(exc, PermissionError):
        return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    if isinstance(exc, DjangoValidationError):
        return Response(
            {"detail": exc.message_dict if hasattr(exc, "message_dict") else exc.messages},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if isinstance(exc, ValueError):
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    raise exc


def _is_staff_role(user):
    return getattr(user, "is_authenticated", False) and user.role in STAFF_ROLES


def _can_manage_offering(user, offering):
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return user.role in STAFF_ROLES or (
        offering is not None and offering.instructor_id == user.id
    )


def _files_payload(request):
    """`files` is a JSON metadata list; an uploaded file sent under that
    name (instead of `file`) must not reach the JSON field (500)."""
    files = request.data.get("files")
    if files is None or isinstance(files, (list, dict)):
        if isinstance(files, list) and any(hasattr(f, "read") for f in files):
            return None
        return files
    return None

class AssignmentViewSet(viewsets.ModelViewSet):
    queryset = Assignment.objects.select_related(
        "offering", "offering__course",
    ).prefetch_related("rubrics").all()
    serializer_class = AssignmentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user, course_lookup="offering__course_id",
        )
        if user.role == "student":
            qs = qs.filter(is_published=True)
        offering_id = self.request.query_params.get("offering_id") or self.request.query_params.get("offering")
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        return qs.order_by("-created_at", "-id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        offering = serializer.validated_data["offering"]
        if not _can_manage_offering(request.user, offering):
            return Response(
                {"detail": "Only course staff can create assignments."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer.save(created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_assignment_staff(request.user, instance):
            return Response(
                {"detail": "Only course staff can edit assignments."},
                status=status.HTTP_403_FORBIDDEN,
            )
        offering = request.data.get("offering")
        if offering is not None and int(offering) != instance.offering_id:
            if not _can_manage_offering(request.user, instance.offering):
                return Response(
                    {"detail": "Only course staff can move assignments."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_assignment_staff(request.user, instance):
            return Response(
                {"detail": "Only course staff can edit assignments."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_assignment_staff(request.user, instance):
            return Response(
                {"detail": "Only course staff can delete assignments."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().destroy(request, *args, **kwargs)

    @action(
        detail=True, methods=["post"], url_path="save-draft",
        parser_classes=[MultiPartParser, FormParser, JSONParser],
    )
    def save_draft(self, request, pk=None):
        assignment = self.get_object()
        try:
            submission = assignment_service.save_draft(
                assignment, request.user,
                text_content=request.data.get("text_content"),
                files=_files_payload(request),
                upload=request.FILES.get("file"),
            )
        except Exception as exc:
            return _error(exc)
        return Response(AssignmentSubmissionSerializer(
            submission, context={"request": request},
        ).data)

    @action(
        detail=True, methods=["post"], url_path="submit",
        parser_classes=[MultiPartParser, FormParser, JSONParser],
    )
    def submit(self, request, pk=None):
        assignment = self.get_object()
        try:
            submission = assignment_service.submit_assignment(
                assignment, request.user,
                text_content=request.data.get("text_content"),
                files=_files_payload(request),
                statement_ack=bool(request.data.get("statement_ack", False)),
                upload=request.FILES.get("file"),
            )
        except Exception as exc:
            return _error(exc)
        return Response(AssignmentSubmissionSerializer(
            submission, context={"request": request},
        ).data)

    @action(detail=True, methods=["get"], url_path="my-submission")
    def my_submission(self, request, pk=None):
        assignment = self.get_object()
        try:
            submission = assignment_service.latest_submission(assignment, request.user)
        except Exception as exc:
            return _error(exc)
        if submission is None:
            return Response(
                {"detail": "No submission yet."}, status=status.HTTP_404_NOT_FOUND,
            )
        return Response(AssignmentSubmissionSerializer(
            submission, context={"request": request},
        ).data)

    @action(detail=True, methods=["get"], url_path="submissions")
    def submissions(self, request, pk=None):
        assignment = self.get_object()
        if not is_assignment_staff(request.user, assignment):
            return Response(
                {"detail": "Only course staff can view submissions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        qs = AssignmentSubmission.objects.filter(
            assignment=assignment,
        ).select_related("assignment", "assignment__offering", "student", "group")
        return Response(AssignmentSubmissionSerializer(
            qs.order_by("-created_at", "-id"), many=True,
            context={"request": request},
        ).data)

    @action(detail=True, methods=["post"], url_path="reopen")
    def reopen(self, request, pk=None):
        assignment = self.get_object()
        if not is_assignment_staff(request.user, assignment):
            return Response(
                {"detail": "Only course staff can reopen submissions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        submission = AssignmentSubmission.objects.filter(
            pk=request.data.get("submission"), assignment=assignment,
        ).first()
        if submission is None:
            return Response(
                {"detail": "submission not found."}, status=status.HTTP_404_NOT_FOUND,
            )
        try:
            submission = assignment_service.reopen_submission(submission, request.user)
        except Exception as exc:
            return _error(exc)
        return Response(AssignmentSubmissionSerializer(
            submission, context={"request": request},
        ).data)

    @action(detail=True, methods=["post"], url_path="grade")
    def grade(self, request, pk=None):
        assignment = self.get_object()
        if not is_assignment_staff(request.user, assignment):
            return Response(
                {"detail": "Only course staff can grade submissions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        submission = AssignmentSubmission.objects.filter(
            pk=request.data.get("submission"), assignment=assignment,
        ).first()
        if submission is None:
            return Response(
                {"detail": "submission not found."}, status=status.HTTP_404_NOT_FOUND,
            )
        if "raw_grade" not in request.data and not request.data.get("rubric_scores"):
            return Response(
                {"detail": "raw_grade or rubric_scores is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            grades = assignment_service.grade_submission(
                submission, request.user,
                raw_grade=request.data.get("raw_grade"),
                penalty_pct=request.data.get("penalty_pct", 0),
                feedback_comment=request.data.get("feedback_comment", ""),
                feedback_files=request.data.get("feedback_files"),
                release=bool(request.data.get("release", False)),
                rubric_scores=request.data.get("rubric_scores"),
            )
        except Exception as exc:
            return _error(exc)
        return Response(AssignmentGradeSerializer(
            grades, many=True, context={"request": request},
        ).data)

    @action(detail=True, methods=["post"], url_path="extensions")
    def extensions(self, request, pk=None):
        assignment = self.get_object()
        if not is_assignment_staff(request.user, assignment):
            return Response(
                {"detail": "Only course staff can add extensions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        student = CustomUser.objects.filter(pk=request.data.get("student")).first()
        if student is None:
            return Response(
                {"detail": "student not found."}, status=status.HTTP_400_BAD_REQUEST,
            )
        new_due = request.data.get("new_due_at")
        due = parse_datetime(new_due) if isinstance(new_due, str) else None
        if due is None:
            return Response(
                {"detail": "new_due_at must be an ISO datetime."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        extension, _ = AssignmentExtension.objects.update_or_create(
            assignment=assignment, student=student,
            defaults={
                "new_due_at": due,
                "reason": request.data.get("reason", ""),
                "created_by": request.user,
            },
        )
        return Response(AssignmentExtensionSerializer(extension).data,
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="my-grade")
    def my_grade(self, request, pk=None):
        assignment = self.get_object()
        grade = released_grade_for_student(assignment, request.user)
        if grade is None:
            return Response(
                {"detail": "No released grade."}, status=status.HTTP_404_NOT_FOUND,
            )
        return Response(AssignmentGradeSerializer(
            grade, context={"request": request},
        ).data)

    @action(detail=True, methods=["post"], url_path="allocate")
    def allocate(self, request, pk=None):
        assignment = self.get_object()
        if not is_assignment_staff(request.user, assignment):
            return Response(
                {"detail": "Only course staff can allocate graders."},
                status=status.HTTP_403_FORBIDDEN,
            )
        submission = AssignmentSubmission.objects.filter(
            pk=request.data.get("submission"), assignment=assignment,
        ).first()
        if submission is None:
            return Response(
                {"detail": "submission not found."}, status=status.HTTP_404_NOT_FOUND,
            )
        grader = CustomUser.objects.filter(pk=request.data.get("grader")).first()
        if grader is None:
            return Response(
                {"detail": "grader not found."}, status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            grades = assignment_service.allocate_grader(
                submission, grader, request.user,
            )
        except Exception as exc:
            return _error(exc)
        return Response(AssignmentGradeSerializer(
            grades, many=True, context={"request": request},
        ).data)


class AssignmentSubmissionViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AssignmentSubmissionSerializer
    permission_classes = [IsAuthenticated]

    @action(
        detail=True, methods=["post"], url_path="attachments",
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload_attachment(self, request, pk=None):
        submission = self.get_object()
        try:
            attachment = assignment_file_service.upload_submission_file(
                submission, request.user, request.FILES.get("file"),
            )
        except Exception as exc:
            return _error(exc)
        return Response(
            AssignmentFileSerializer(attachment).data,
            status=status.HTTP_201_CREATED,
        )

    def get_queryset(self):
        qs = AssignmentSubmission.objects.select_related(
            "assignment", "assignment__offering", "student", "group",
        )
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user, course_lookup="assignment__offering__course_id",
        )
        if user.role == "student" or not _is_staff_role(user):
            qs = qs.filter(
                Q(student=user)
                | Q(
                    group__memberships__enrollment__student=user,
                    group__memberships__enrollment__course_offering=(
                        F("assignment__offering")
                    ),
                )
            ).distinct()
        assignment_id = self.request.query_params.get("assignment_id")
        if assignment_id:
            qs = qs.filter(assignment_id=assignment_id)
        return qs.order_by("-created_at", "-id")


class AssignmentGradeViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AssignmentGradeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = AssignmentGrade.objects.select_related(
            "assignment", "assignment__offering", "submission", "student", "grader",
        )
        user = self.request.user
        if _is_staff_role(user):
            qs = restrict_to_member_courses(
                qs, user, course_lookup="assignment__offering__course_id",
            )
        else:
            accessible = restrict_to_member_courses(
                Assignment.objects.all(), user,
                course_lookup="offering__course_id",
            )
            qs = qs.filter(
                assignment__in=accessible, student=user,
                workflow_state="released",
            )
        # ?assignment=<id> (alias ?assignment_id=) scopes the list to one
        # assignment server-side (13b) so grading UIs no longer page
        # through every grade and filter client-side.
        assignment_id = (
            self.request.query_params.get("assignment")
            or self.request.query_params.get("assignment_id")
        )
        if assignment_id:
            qs = qs.filter(assignment_id=assignment_id)
        return qs

    def _transition(self, request, target):
        grade = self.get_object()
        if not is_assignment_staff(request.user, grade.assignment):
            return Response(
                {"detail": "Only course staff can change grade workflow."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            grade = assignment_service.transition_grade_workflow(
                grade, target, request.user,
            )
        except Exception as exc:
            return _error(exc)
        return Response(AssignmentGradeSerializer(
            grade, context={"request": request},
        ).data)

    @action(detail=True, methods=["post"], url_path="transition")
    def transition(self, request, pk=None):
        target = request.data.get("workflow_state") or request.data.get("target")
        if not target:
            return Response(
                {"detail": "workflow_state is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._transition(request, target)

    @action(detail=True, methods=["post"], url_path="release")
    def release(self, request, pk=None):
        return self._transition(request, "released")

    @action(
        detail=True, methods=["post"], url_path="feedback-files",
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload_feedback_file(self, request, pk=None):
        grade = self.get_object()
        try:
            attachment = assignment_file_service.upload_feedback_file(
                grade, request.user, request.FILES.get("file"),
            )
        except Exception as exc:
            return _error(exc)
        return Response(
            AssignmentFileSerializer(attachment).data,
            status=status.HTTP_201_CREATED,
        )


class AssignmentFileDownloadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        attachment = AssignmentFile.objects.select_related(
            "submission__assignment__offering",
            "grade__assignment__offering",
        ).filter(pk=pk).first()
        if attachment is None or not attachment.file:
            return Response(
                {"detail": "File not found."}, status=status.HTTP_404_NOT_FOUND,
            )
        if not assignment_file_service.can_download_file(attachment, request.user):
            return Response(
                {"detail": "You cannot download this file."},
                status=status.HTTP_403_FORBIDDEN,
            )
        response = FileResponse(
            attachment.file.open("rb"), as_attachment=True,
            filename=attachment.original_name,
        )
        if attachment.content_type:
            response["Content-Type"] = attachment.content_type
        return response


class AssignmentExtensionViewSet(viewsets.ModelViewSet):
    queryset = AssignmentExtension.objects.select_related("assignment", "student").all()
    serializer_class = AssignmentExtensionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = restrict_to_member_courses(
            super().get_queryset(), self.request.user,
            course_lookup="assignment__offering__course_id",
        )
        user = self.request.user
        if not _is_staff_role(user):
            qs = qs.filter(student=user)
        return qs

    def create(self, request, *args, **kwargs):
        assignment = Assignment.objects.filter(pk=request.data.get("assignment")).first()
        if assignment is None:
            return Response(
                {"detail": "assignment not found."}, status=status.HTTP_400_BAD_REQUEST,
            )
        if not is_assignment_staff(request.user, assignment):
            return Response(
                {"detail": "Only course staff can add extensions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def _check_instance(self, request, instance):
        if not is_assignment_staff(request.user, instance.assignment):
            return Response(
                {"detail": "Only course staff can edit extensions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def update(self, request, *args, **kwargs):
        denied = self._check_instance(request, self.get_object())
        return denied or super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        denied = self._check_instance(request, self.get_object())
        return denied or super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self._check_instance(request, self.get_object())
        return denied or super().destroy(request, *args, **kwargs)


class LessonViewSet(viewsets.ModelViewSet):
    queryset = Lesson.objects.select_related("offering", "offering__course").all()
    serializer_class = LessonSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user, course_lookup="offering__course_id",
        )
        if user.role == "student" or not _is_staff_role(user):
            qs = qs.filter(status__in=["published", "closed"])
        offering_id = self.request.query_params.get("offering_id") or self.request.query_params.get("offering")
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        return qs.order_by("-created_at", "-id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        offering = serializer.validated_data["offering"]
        if not _can_manage_offering(request.user, offering):
            return Response(
                {"detail": "Only course staff can create lessons."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer.save(created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance):
            return Response(
                {"detail": "Only course staff can edit lessons."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance):
            return Response(
                {"detail": "Only course staff can edit lessons."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance):
            return Response(
                {"detail": "Only course staff can delete lessons."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="validate")
    def validate_graph(self, request, pk=None):
        lesson = self.get_object()
        if not is_lesson_staff(request.user, lesson):
            return Response(
                {"detail": "Only course staff can validate lessons."},
                status=status.HTTP_403_FORBIDDEN,
            )
        errors = lesson_service.validate_lesson_graph(lesson)
        if errors:
            return Response(
                {"valid": False, "errors": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"valid": True, "errors": []})

    @action(detail=True, methods=["post"], url_path="publish")
    def publish(self, request, pk=None):
        lesson = self.get_object()
        if not is_lesson_staff(request.user, lesson):
            return Response(
                {"detail": "Only course staff can publish lessons."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            lesson = lesson_service.publish_lesson(lesson, request.user)
        except Exception as exc:
            return _error(exc)
        return Response(LessonSerializer(lesson).data)

    @action(detail=True, methods=["post"], url_path="start")
    def start(self, request, pk=None):
        lesson = self.get_object()
        try:
            attempt, resumed = lesson_service.start_lesson_attempt(
                lesson, request.user, password=request.data.get("password"),
            )
        except Exception as exc:
            return _error(exc)
        data = LessonAttemptSerializer(attempt, context={"request": request}).data
        data["resumed"] = resumed
        return Response(data, status=status.HTTP_200_OK if resumed else status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="my-progress")
    def my_progress(self, request, pk=None):
        lesson = self.get_object()
        attempt = LessonAttempt.objects.filter(
            lesson=lesson, student=request.user,
        ).order_by("-attempt_number").first()
        grade = lesson.grades.filter(student=request.user).first()
        return Response({
            "lesson": lesson.id,
            "has_attempt": attempt is not None,
            "attempt": LessonAttemptSerializer(
                attempt, context={"request": request},
            ).data if attempt else None,
            "grade": str(grade.grade) if grade else None,
            "max_grade": str(lesson.max_grade),
            "passed": grade.passed if grade else None,
        })


class LessonPageViewSet(viewsets.ModelViewSet):
    queryset = LessonPage.objects.select_related(
        "lesson", "lesson__offering", "prev_page", "next_page",
    ).all()
    serializer_class = LessonPageSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        qs = restrict_to_member_courses(
            qs, self.request.user, course_lookup="lesson__offering__course_id",
        )
        lesson_id = self.request.query_params.get("lesson_id") or self.request.query_params.get("lesson")
        if lesson_id:
            qs = qs.filter(lesson_id=lesson_id)
        return qs.order_by("lesson_id", "order", "id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        lesson = serializer.validated_data["lesson"]
        if not is_lesson_staff(request.user, lesson):
            return Response(
                {"detail": "Only course staff can edit lesson pages."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance.lesson):
            return Response(
                {"detail": "Only course staff can edit lesson pages."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance.lesson):
            return Response(
                {"detail": "Only course staff can edit lesson pages."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance.lesson):
            return Response(
                {"detail": "Only course staff can delete lesson pages."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().destroy(request, *args, **kwargs)


class LessonAnswerViewSet(viewsets.ModelViewSet):
    queryset = LessonPage.objects.none()  # replaced below
    serializer_class = LessonAnswerStaffSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from academic.models import LessonAnswer
        qs = LessonAnswer.objects.select_related(
            "page", "page__lesson", "page__lesson__offering", "jump_to",
        )
        qs = restrict_to_member_courses(
            qs, self.request.user,
            course_lookup="page__lesson__offering__course_id",
        )
        if self.request.user.role == "student":
            qs = qs.none()
        page_id = self.request.query_params.get("page_id") or self.request.query_params.get("page")
        if page_id:
            qs = qs.filter(page_id=page_id)
        return qs.order_by("page_id", "sort_order", "id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        page = serializer.validated_data["page"]
        if not is_lesson_staff(request.user, page.lesson):
            return Response(
                {"detail": "Only course staff can edit lesson answers."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance.page.lesson):
            return Response(
                {"detail": "Only course staff can edit lesson answers."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance.page.lesson):
            return Response(
                {"detail": "Only course staff can edit lesson answers."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if not is_lesson_staff(request.user, instance.page.lesson):
            return Response(
                {"detail": "Only course staff can edit lesson answers."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().destroy(request, *args, **kwargs)


def _safe_page(page):
    if page is None:
        return None
    data = {
        "id": page.id,
        "lesson": page.lesson_id,
        "title": page.title,
        "page_type": page.page_type,
        "content": page.content,
        "order": page.order,
        "next_page": page.next_page_id,
    }
    if page.page_type == "question":
        data["answers"] = [
            {"id": a.id, "answer": a.answer, "sort_order": a.sort_order}
            for a in page.answers.all()
        ]
    return data


class LessonAttemptViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = LessonAttemptSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = LessonAttempt.objects.select_related(
            "lesson", "lesson__offering", "student", "timer", "current_page",
        )
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user, course_lookup="lesson__offering__course_id",
        )
        if not _is_staff_role(user):
            qs = qs.filter(student=user)
        return qs.order_by("-started_at", "-id")

    @action(detail=True, methods=["post"], url_path="navigate")
    def navigate(self, request, pk=None):
        attempt = self.get_object()
        try:
            result = lesson_service.navigate_lesson(
                attempt,
                page_id=request.data.get("page"),
                direction=request.data.get("direction"),
            )
        except Exception as exc:
            return _error(exc)
        page = result["page"]
        page_data = (
            LessonPageSerializer(page, context={"request": request}).data
            if _is_staff_role(request.user) or is_lesson_staff(request.user, attempt.lesson)
            else _safe_page(page)
        )
        return Response({
            "page": page_data,
            "finished": result["finished"],
            "state": lesson_service.lesson_attempt_state(result["attempt"]),
        })

    @action(detail=True, methods=["post"], url_path="answer")
    def answer(self, request, pk=None):
        attempt = self.get_object()
        if "page" not in request.data:
            return Response(
                {"detail": "page is required."}, status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            result = lesson_service.answer_lesson_question(
                attempt, request.data.get("page"),
                answer_id=request.data.get("answer"),
                user_answer=request.data.get("user_answer", ""),
            )
        except Exception as exc:
            return _error(exc)
        row = result["answer"]
        return Response({
            "answer": row.id,
            "is_correct": result["is_correct"],
            "score": str(result["score"]),
            "feedback": result["feedback"],
            "next_page": result["next_page"],
            "finished": result["finished"],
            "state": lesson_service.lesson_attempt_state(result["attempt"]),
        })

    @action(detail=True, methods=["post"], url_path="finish")
    def finish(self, request, pk=None):
        attempt = self.get_object()
        attempt = lesson_service.finish_lesson_attempt(attempt)
        return Response(lesson_service.lesson_attempt_state(attempt))

    @action(detail=True, methods=["get"], url_path="review")
    def review(self, request, pk=None):
        attempt = self.get_object()
        try:
            payload = lesson_service.review_payload(attempt, user=request.user)
        except Exception as exc:
            return _error(exc)
        return Response(payload)


class LessonOverrideViewSet(viewsets.ModelViewSet):
    queryset = LessonOverride.objects.select_related("lesson", "user").all()
    serializer_class = LessonOverrideSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return restrict_to_member_courses(
            super().get_queryset(), self.request.user,
            course_lookup="lesson__offering__course_id",
        )

    def _denied(self, request, lesson):
        if not is_lesson_staff(request.user, lesson):
            return Response(
                {"detail": "Only course staff can manage lesson overrides."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def list(self, request, *args, **kwargs):
        if not _is_staff_role(request.user):
            return Response(
                {"detail": "Only course staff can view lesson overrides."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return super().list(request, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = self._denied(request, instance.lesson)
        if denied:
            return denied
        return Response(self.get_serializer(instance).data)

    def create(self, request, *args, **kwargs):
        lesson = Lesson.objects.filter(pk=request.data.get("lesson")).first()
        if lesson is None:
            return Response(
                {"detail": "lesson not found."}, status=status.HTTP_400_BAD_REQUEST,
            )
        denied = self._denied(request, lesson)
        if denied:
            return denied
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = self._denied(request, instance.lesson)
        return denied or super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = self._denied(request, instance.lesson)
        return denied or super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        denied = self._denied(request, instance.lesson)
        return denied or super().destroy(request, *args, **kwargs)
