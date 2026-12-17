"""
Group set API — course groups (Blackboard parity rows #43–47).
"""

import logging

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.models import (
    CourseGroup,
    CourseOffering,
    Enrollment,
    GroupMembership,
    GroupSet,
)
from academic.services import group_service
from core_platform.rbac import Permission, require_perm

logger = logging.getLogger(__name__)


def _is_staff(user, offering) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role == "institution_admin":
        return True
    if user.id == offering.instructor_id:
        return True
    from academic.models.teaching import TeachingAssignment

    return TeachingAssignment.objects.filter(
        offering=offering,
        user=user,
    ).exists()


def _active_enrollment(offering, user):
    return Enrollment.objects.filter(
        student=user,
        course_offering=offering,
        status="active",
    ).first()


def _taught_or_enrolled_offering_ids(user) -> set[int]:
    from academic.models.teaching import TeachingAssignment

    ids = set(user.courses_taught.values_list("id", flat=True))
    ids |= set(
        Enrollment.objects.filter(student=user, status="active").values_list(
            "course_offering_id", flat=True
        )
    )
    ids |= set(
        TeachingAssignment.objects.filter(user=user).values_list(
            "offering_id",
            flat=True,
        )
    )
    return ids


class GroupMembershipSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="enrollment.student.get_full_name",
        read_only=True,
    )
    student_id = serializers.IntegerField(
        source="enrollment.student.id",
        read_only=True,
    )
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = GroupMembership
        fields = [
            "id",
            "group",
            "enrollment",
            "student_name",
            "student_id",
            "avatar_url",
            "joined_at",
        ]

    def get_avatar_url(self, obj) -> str:
        from accounts.api.serializers import avatar_url_for

        return avatar_url_for(obj.enrollment.student)


class CourseGroupSerializer(serializers.ModelSerializer):
    memberships = GroupMembershipSerializer(many=True, read_only=True)
    member_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = CourseGroup
        fields = [
            "id",
            "group_set",
            "name",
            "description",
            "member_count",
            "memberships",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "group_set", "created_at", "updated_at"]


class GroupSetSerializer(serializers.ModelSerializer):
    groups = CourseGroupSerializer(many=True, read_only=True)

    class Meta:
        model = GroupSet
        fields = [
            "id",
            "offering",
            "name",
            "enroll_type",
            "max_group_size",
            "self_enroll_from",
            "self_enroll_until",
            "is_active",
            "groups",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class GroupSetViewSet(viewsets.ModelViewSet):
    """
    Course group sets.

    Staff actions: add_group, distribute (random enroll), copy (reuse), assign.
    Student actions: join / leave / my_group (self_enrollment sets only).
    """

    serializer_class = GroupSetSerializer

    def get_queryset(self):
        user = self.request.user
        qs = GroupSet.objects.select_related("offering").prefetch_related(
            "groups__memberships__enrollment__student",
        )
        offering_id = self.request.query_params.get("offering")
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        if user.role != "institution_admin":
            qs = qs.filter(offering_id__in=_taught_or_enrolled_offering_ids(user))
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        offering_id = request.data.get("offering")
        if offering_id:
            offering = get_object_or_404(
                CourseOffering,
                pk=offering_id,
            )
            if not _is_staff(request.user, offering):
                return Response(
                    {"detail": "Only course staff can create group sets."},
                    status=status.HTTP_403_FORBIDDEN,
                )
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

    # ── Staff actions ───────────────────────────────────────────────────

    @require_perm(Permission.COURSE_EDIT)
    @action(detail=True, methods=["post"])
    def add_group(self, request, pk=None):
        group_set = self.get_object()
        name = (request.data.get("name") or "").strip()
        if not name:
            return Response(
                {"detail": "name is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            group = group_service.add_group(
                group_set=group_set,
                name=name,
                description=request.data.get("description", ""),
                actor=request.user,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            CourseGroupSerializer(group).data,
            status=status.HTTP_201_CREATED,
        )

    @require_perm(Permission.COURSE_EDIT)
    @action(detail=True, methods=["post"])
    def distribute(self, request, pk=None):
        """Random enroll: split ungrouped students across N new groups."""
        group_set = self.get_object()
        try:
            count = int(request.data.get("group_count", 0))
        except (TypeError, ValueError):
            count = 0
        if count < 1 or count > 50:
            return Response(
                {"detail": "group_count must be between 1 and 50."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            groups = group_service.distribute_randomly(
                group_set=group_set,
                group_count=count,
                actor=request.user,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            CourseGroupSerializer(groups, many=True).data,
            status=status.HTTP_201_CREATED,
        )

    @require_perm(Permission.COURSE_EDIT)
    @action(detail=True, methods=["post"])
    def copy(self, request, pk=None):
        """Reuse: duplicate the set with its groups (not members)."""
        group_set = self.get_object()
        new_name = (request.data.get("name") or "").strip()
        if not new_name:
            return Response(
                {"detail": "name for the new set is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            new_set = group_service.copy_set(
                group_set=group_set,
                new_name=new_name,
                actor=request.user,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            GroupSetSerializer(new_set).data,
            status=status.HTTP_201_CREATED,
        )

    @require_perm(Permission.COURSE_EDIT)
    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        """Manual assign: {"group_id": …, "enrollment_ids": […]}."""
        group_set = self.get_object()
        group = get_object_or_404(
            CourseGroup,
            pk=request.data.get("group_id"),
            group_set=group_set,
        )
        ids = request.data.get("enrollment_ids") or []
        enrollments = list(Enrollment.objects.filter(id__in=ids, status="active"))
        if len(enrollments) != len(set(ids)):
            return Response(
                {"detail": "One or more enrollments are invalid or inactive."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            memberships = group_service.assign_members(
                group=group,
                enrollments=enrollments,
                actor=request.user,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            GroupMembershipSerializer(memberships, many=True).data,
        )

    # ── Student actions ─────────────────────────────────────────────────

    @action(detail=True, methods=["post"])
    def join(self, request, pk=None):
        """Student self-join: {"group_id": …}."""
        group_set = self.get_object()
        group = get_object_or_404(
            CourseGroup,
            pk=request.data.get("group_id"),
            group_set=group_set,
        )
        try:
            group_service.self_join(
                group=group,
                student=request.user,
                actor=request.user,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"status": "joined", "group_id": group.id})

    @action(detail=True, methods=["post"])
    def leave(self, request, pk=None):
        """Student leaves their group in this set."""
        group_set = self.get_object()
        enrollment = _active_enrollment(group_set.offering, request.user)
        if not enrollment:
            return Response(
                {"detail": "You are not enrolled in this offering."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        membership = GroupMembership.objects.filter(
            enrollment=enrollment,
            group__group_set=group_set,
        ).first()
        if not membership:
            return Response(
                {"detail": "You are not in a group in this set."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        membership.delete()
        return Response({"status": "left"})

    @action(detail=True, methods=["get"])
    def my_group(self, request, pk=None):
        group_set = self.get_object()
        enrollment = _active_enrollment(group_set.offering, request.user)
        membership = (
            GroupMembership.objects.filter(
                enrollment=enrollment,
                group__group_set=group_set,
            )
            .select_related("group")
            .first()
            if enrollment
            else None
        )
        return Response(
            {
                "group": (
                    {"id": membership.group.id, "name": membership.group.name}
                    if membership
                    else None
                ),
            }
        )
