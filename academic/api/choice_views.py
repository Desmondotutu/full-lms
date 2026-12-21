"""API views for Phase 5 Choice activities."""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import Choice, ChoiceOption
from academic.services import choice_service
from academic.services.course_delivery_service import place_choice

from .choice_serializers import ChoiceOptionSerializer, ChoiceSerializer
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


class ChoiceViewSet(viewsets.ModelViewSet):
    queryset = Choice.objects.select_related(
        "offering", "offering__course", "activity_placement__section",
    ).prefetch_related("options").all()
    serializer_class = ChoiceSerializer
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

    def _deny_non_staff(self, request, choice, verb):
        if not choice_service.is_choice_staff(request.user, choice):
            return Response(
                {"detail": f"Only course staff can {verb} choices."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        offering = serializer.validated_data["offering"]
        if not _can_manage_offering(request.user, offering):
            return Response(
                {"detail": "Only course staff can create choices."},
                status=status.HTTP_403_FORBIDDEN,
            )
        section = serializer.validated_data.pop("section", None)
        choice = serializer.save(created_by=request.user)
        if section is not None:
            try:
                place_choice(choice, section)
            except ValueError as exc:
                return _error(exc)
            choice.refresh_from_db()
            serializer = self.get_serializer(choice)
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
        choice = serializer.save()
        if section is not None:
            try:
                place_choice(choice, section)
            except ValueError as exc:
                return _error(exc)
            choice.refresh_from_db()
            serializer = self.get_serializer(choice)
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
        choice = self.get_object()
        raw_ids = request.data.get("options")
        if raw_ids is None:
            raw_ids = request.data.get("option")
        if raw_ids is None:
            return Response(
                {"detail": "option or options is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            choice_service.submit_choice(choice, request.user, raw_ids)
        except Exception as exc:
            return _error(exc)
        return Response(ChoiceSerializer(
            choice, context={"request": request},
        ).data)

    @action(detail=True, methods=["get"], url_path="results")
    def results(self, request, pk=None):
        choice = self.get_object()
        if not choice_service.results_visible(choice, request.user):
            return Response(
                {"detail": "Results are not available yet."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response({"choice": choice.id, **choice_service.results_for(choice)})


class ChoiceOptionViewSet(viewsets.ModelViewSet):
    queryset = ChoiceOption.objects.select_related(
        "choice", "choice__offering",
    ).all()
    serializer_class = ChoiceOptionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = restrict_to_member_courses(
            qs, user, course_lookup="choice__offering__course_id",
        )
        if not _is_staff_role(user):
            qs = qs.filter(choice__offering__instructor_id=user.id)
        choice_id = (
            self.request.query_params.get("choice_id")
            or self.request.query_params.get("choice")
        )
        if choice_id:
            qs = qs.filter(choice_id=choice_id)
        return qs.order_by("choice_id", "sort_order", "id")

    def _deny(self, request, choice):
        if not choice_service.is_choice_staff(request.user, choice):
            return Response(
                {"detail": "Only course staff can edit choice options."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        choice = serializer.validated_data["choice"]
        denied = self._deny(request, choice)
        if denied:
            return denied
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().choice)
        return denied or super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().choice)
        return denied or super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self._deny(request, self.get_object().choice)
        return denied or super().destroy(request, *args, **kwargs)
