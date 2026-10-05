"""
Tenant custom roles admin API (TG-6.4).

Endpoints (tenant admin only):
- GET/POST       /api/roles/                 list/create custom roles
- GET/PUT/DELETE /api/roles/{id}/            detail/update/delete
- POST           /api/roles/{id}/permissions/ {permissions: ["course.view", ...]}
- POST           /api/roles/{id}/assign/     {user_ids: [1, 2, 3]}
- POST           /api/roles/{id}/unassign/   {user_ids: [...]}

Permission strings are validated against the canonical Permission catalogue;
role assignments take effect immediately through the RBAC engine
(core_platform.rbac.has_permission consults custom roles on every check).
"""

from django.contrib.auth import get_user_model
from rest_framework import serializers, viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.models.custom_role import (
    CustomRole,
    CustomRolePermission,
    CustomUserRoleAssignment,
)
from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, require_perm


class CustomRoleSerializer(serializers.ModelSerializer):
    permissions = serializers.SerializerMethodField()
    user_count = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(
        source="created_by.get_full_name", read_only=True, allow_null=True
    )

    class Meta:
        model = CustomRole
        fields = [
            "id", "name", "description", "base_role", "is_active",
            "permissions", "user_count", "created_by", "created_by_name",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def get_permissions(self, obj) -> list[str]:
        return sorted(obj.permissions.values_list("permission", flat=True))

    def get_user_count(self, obj) -> int:
        return obj.user_assignments.count()

    def validate_base_role(self, value):
        from core_platform.rbac import ROLE_PERMISSIONS, resolve_role_slug

        # Retired slugs (`registrar`, `observer`, ...) resolve through
        # RETIRED_ROLE_MAP so a pre-existing CustomRole row keeps validating
        # on an unrelated PUT instead of 400-ing.
        if value and resolve_role_slug(value) not in ROLE_PERMISSIONS:
            raise serializers.ValidationError(
                f"Unknown base role '{value}'."
            )
        return value


class SetPermissionsSerializer(serializers.Serializer):
    permissions = serializers.ListField(
        child=serializers.CharField(), allow_empty=True
    )


class AssignUsersSerializer(serializers.Serializer):
    user_ids = serializers.ListField(
        child=serializers.IntegerField(), allow_empty=True
    )


class CustomRoleViewSet(viewsets.ModelViewSet):
    """Tenant-scoped custom role management."""

    serializer_class = CustomRoleSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = CustomRole.objects.select_related("tenant", "created_by")
        tenant = getattr(self.request, "tenant", None)
        if tenant is not None:
            from django.db.models import Q

            qs = qs.filter(Q(tenant=tenant) | Q(tenant__isnull=True))
        return qs

    @require_perm(Permission.TENANT_MANAGE)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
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

    def perform_create(self, serializer):
        role = serializer.save(created_by=self.request.user)
        _audit("role.created", role, self.request.user, {})

    def perform_update(self, serializer):
        role = serializer.save()
        _audit("role.updated", role, self.request.user, {})

    def perform_destroy(self, instance):
        _audit("role.deleted", instance, self.request.user, {})
        instance.delete()

    @action(detail=True, methods=["post"])
    @require_perm(Permission.TENANT_MANAGE)
    def permissions(self, request, pk=None):
        """POST /roles/{id}/permissions/ — replace the permission set."""
        role = self.get_object()
        ser = SetPermissionsSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from django.core.exceptions import ValidationError

        perms = []
        try:
            for perm_string in ser.validated_data["permissions"]:
                obj, _ = CustomRolePermission.objects.get_or_create(
                    permission=perm_string
                )
                obj.full_clean()  # validates against Permission catalogue
                perms.append(obj)
        except ValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        role.permissions.set(perms)
        _audit("role.permissions_updated", role, request.user,
               {"permissions": sorted(p.permission for p in perms)})
        return Response({"permissions": sorted(p.permission for p in perms)})

    @action(detail=True, methods=["post"])
    @require_perm(Permission.TENANT_MANAGE)
    def assign(self, request, pk=None):
        """POST /roles/{id}/assign/ — grant the role to users."""
        role = self.get_object()
        ser = AssignUsersSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        User = get_user_model()
        created = 0
        for uid in ser.validated_data["user_ids"]:
            _, was_created = CustomUserRoleAssignment.objects.get_or_create(
                user_id=uid, role=role, defaults={"assigned_by": request.user}
            )
            if was_created:
                created += 1
        _audit("role.assigned", role, request.user,
               {"user_ids": ser.validated_data["user_ids"]})
        return Response({"assigned": created})

    @action(detail=True, methods=["post"])
    @require_perm(Permission.TENANT_MANAGE)
    def unassign(self, request, pk=None):
        """POST /roles/{id}/unassign/ — revoke the role from users."""
        role = self.get_object()
        ser = AssignUsersSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        deleted, _ = CustomUserRoleAssignment.objects.filter(
            role=role, user_id__in=ser.validated_data["user_ids"]
        ).delete()
        _audit("role.unassigned", role, request.user,
               {"user_ids": ser.validated_data["user_ids"]})
        return Response({"unassigned": deleted})


def _audit(action: str, role: CustomRole, actor, metadata: dict) -> None:
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type="custom_role",
            target_id=role.id,
            metadata={"role": role.name, **metadata},
        )
    except Exception:
        pass
