"""API views for Phase 5 Feedback activities."""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import Feedback, FeedbackOption, FeedbackQuestion
from academic.services import feedback_service
from academic.services.course_delivery_service import place_feedback

from .course_access_permissions import restrict_to_member_courses
from .feedback_serializers import (
    FeedbackOptionSerializer,
    FeedbackQuestionSerializer,
    FeedbackSerializer,
)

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


class FeedbackViewSet(viewsets.ModelViewSet):
    queryset = Feedback.objects.select_related(
        "offering", "offering__course", "activity_placement__section",
    ).prefetch_related("questions__options").all()
    serializer_class = FeedbackSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user, course_lookup="offering__course_id",
        )
        if not _is_staff_role(user):
            qs = qs.filter(
                Q(is_published=True) | Q(offering__instructor_id=user.id),
            )
        offering_id = (
            self.request.query_params.get("offering_id")
            or self.request.query_params.get("offering")
        )
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        return qs.order_by("-created_at", "-id")

    def _deny_non_staff(self, request, feedback, verb):
        if not feedback_service.is_feedback_staff(request.user, feedback):
            return Response(
                {"detail": f"Only course staff can {verb} feedback."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        offering = serializer.validated_data["offering"]
        if not _can_manage_offering(request.user, offering):
            return Response(
                {"detail": "Only course staff can create feedback."},
                status=status.HTTP_403_FORBIDDEN,
            )
        section = serializer.validated_data.pop("section", None)
        feedback = serializer.save(created_by=request.user)
        if section is not None:
            try:
                place_feedback(feedback, section)
            except ValueError as exc:
                return _error(exc)
            feedback.refresh_from_db()
            serializer = self.get_serializer(feedback)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def _update_with_section(self, request, partial, **kwargs):
        instance = self.get_object()
        denied = self._deny_non_staff(request, instance, "edit")
        if denied:
            return denied
        serializer = self.get_serializer(
            instance, data=request.data, partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        section = serializer.validated_data.pop("section", None)
        feedback = serializer.save()
        if section is not None:
            try:
                place_feedback(feedback, section)
            except ValueError as exc:
                return _error(exc)
            feedback.refresh_from_db()
            serializer = self.get_serializer(feedback)
        return Response(serializer.data)

    def update(self, request, *args, **kwargs):
        return self._update_with_section(request, partial=False, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        return self._update_with_section(request, partial=True, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self._deny_non_staff(request, self.get_object(), "delete")
        return denied or super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="submit")
    def submit(self, request, pk=None):
        feedback = self.get_object()
        raw_answers = request.data.get("answers")
        if raw_answers is None:
            return Response(
                {"detail": "answers is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            feedback_service.submit_feedback(feedback, request.user, raw_answers)
        except Exception as exc:
            return _error(exc)
        return Response(FeedbackSerializer(
            feedback, context={"request": request},
        ).data)

    @action(detail=True, methods=["get"], url_path="results")
    def results(self, request, pk=None):
        feedback = self.get_object()
        if not feedback_service.is_feedback_staff(request.user, feedback):
            return Response(
                {"detail": "Only course staff can view feedback results."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(feedback_service.summary_for(feedback))


class FeedbackQuestionViewSet(viewsets.ModelViewSet):
    queryset = FeedbackQuestion.objects.select_related(
        "feedback", "feedback__offering",
    ).prefetch_related("options").all()
    serializer_class = FeedbackQuestionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user, course_lookup="feedback__offering__course_id",
        )
        if not _is_staff_role(user):
            qs = qs.filter(feedback__offering__instructor_id=user.id)
        feedback_id = (
            self.request.query_params.get("feedback_id")
            or self.request.query_params.get("feedback")
        )
        if feedback_id:
            qs = qs.filter(feedback_id=feedback_id)
        return qs.order_by("feedback_id", "sort_order", "id")

    def _deny(self, request, feedback):
        if not feedback_service.is_feedback_staff(request.user, feedback):
            return Response(
                {"detail": "Only course staff can edit feedback questions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        feedback = serializer.validated_data["feedback"]
        denied = self._deny(request, feedback)
        if denied:
            return denied
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().feedback)
        return denied or super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().feedback)
        return denied or super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().feedback)
        return denied or super().destroy(request, *args, **kwargs)


class FeedbackOptionViewSet(viewsets.ModelViewSet):
    queryset = FeedbackOption.objects.select_related(
        "question", "question__feedback", "question__feedback__offering",
    ).all()
    serializer_class = FeedbackOptionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user,
            course_lookup="question__feedback__offering__course_id",
        )
        if not _is_staff_role(user):
            qs = qs.filter(question__feedback__offering__instructor_id=user.id)
        question_id = (
            self.request.query_params.get("question_id")
            or self.request.query_params.get("question")
        )
        if question_id:
            qs = qs.filter(question_id=question_id)
        return qs.order_by("question_id", "sort_order", "id")

    def _deny(self, request, feedback):
        if not feedback_service.is_feedback_staff(request.user, feedback):
            return Response(
                {"detail": "Only course staff can edit feedback options."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        question = serializer.validated_data["question"]
        denied = self._deny(request, question.feedback)
        if denied:
            return denied
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().question.feedback)
        return denied or super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().question.feedback)
        return denied or super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().question.feedback)
        return denied or super().destroy(request, *args, **kwargs)
