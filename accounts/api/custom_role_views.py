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
from core_platform.rbac import Permission, ROLE_PERMISSIONS, require_perm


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


# ---------------------------------------------------------------------------
# Permission catalogue (granular, grouped by app) + system role catalogue
# ---------------------------------------------------------------------------

#: App-group labels for the permission catalogue, keyed on the first dot-
#: segment of the permission string. Unknown apps fall back to a humanized
#: label, so adding a permission to the enum never breaks this endpoint.
PERMISSION_APP_LABELS: dict[str, str] = {
    "platform": "Platform",
    "tenant": "Tenant & Users",
    "course": "Courses & Content",
    "enrollment": "Enrollments",
    "assessment": "Assessments",
    "gradebook": "Gradebook",
    "file": "Files",
    "audit": "Audit",
    "certificate": "Certificates",
    "ai": "AI Services",
    "flags": "Feature Flags",
    "transcript": "Transcripts",
    "classroom": "Classrooms",
    "simulator": "Simulators",
    "instructor": "Instructor Scheduling",
    "schedule": "Scheduling",
    "workflow": "Workflows",
    "system": "System",
    "hospitality": "Hospitality",
    "inventory": "Inventory",
}

#: Friendly labels for the permission verbs used as the last segment.
_VERB_LABELS = {
    "manage": "Manage", "view": "View", "create": "Create", "edit": "Edit",
    "delete": "Delete", "publish": "Publish", "grade": "Grade",
    "upload": "Upload", "download": "Download", "export": "Export",
    "generate": "Generate", "verify": "Verify",
    "request": "Request", "approve": "Approve", "record": "Record",
}

#: Curated labels for the handful of permissions whose dotted form does not
#: decompose cleanly into verb + noun. Anything not listed falls back to the
#: humanized heuristic, so a new permission never renders as raw code.
_PERMISSION_LABELS: dict[str, str] = {
    "platform.view_tenants": "View all organisations",
    "platform.manage_tenants": "Provision and suspend organisations",
    "tenant.manage": "Manage tenant settings",
    "tenant.view_users": "View tenant users",
    "tenant.manage_users": "Invite and deactivate users",
    "tenant.view_analytics": "View tenant analytics",
    "course.content.build": "Edit course modules and content",
    "course.grade.mark": "Grade submissions",
    "course.discussion.moderate": "Moderate course discussions",
    "course.live_session.manage": "Manage live class sessions",
    "ai.providers.manage": "Manage AI provider keys",
    "ai.budget.manage": "Manage AI token budgets",
    "ai.audit.view": "View AI usage audit log",
    "flags.manage": "Manage feature flags",
    "workflow.manage": "Manage workflow templates and events",
    "system.settings.manage": "Manage system settings",
    "instructor.availability.manage": "Manage instructor availability",
    "certificate.record_results": "Record final exam results",
    "hospitality.manage": "Manage hospitality & property desk",
    "inventory.manage": "Manage inventory & stock desk",
}


def _humanize(phrase: str) -> str:
    return phrase.replace("_", " ").strip().capitalize()


def _permission_label(value: str) -> str:
    """Curated label when available; otherwise a humanized fallback."""
    if value in _PERMISSION_LABELS:
        return _PERMISSION_LABELS[value]
    parts = value.split(".")
    if len(parts) < 2:
        return _humanize(value)
    verb = _VERB_LABELS.get(parts[-1], _humanize(parts[-1]))
    noun = _humanize(" ".join(parts[1:-1]) or parts[0])
    return f"{verb} {noun}".strip()


def _permission_catalogue() -> list[dict]:
    """Every canonical permission, grouped by app — the granular set an
    admin can attach to a custom role or check against a user profile."""
    groups: dict[str, list[dict]] = {}
    for perm in Permission:
        app = perm.value.split(".", 1)[0]
        groups.setdefault(app, []).append(
            {"value": perm.value, "label": _permission_label(perm.value)}
        )
    return [
        {
            "app": app,
            "label": PERMISSION_APP_LABELS.get(app, _humanize(app)),
            "permissions": sorted(groups[app], key=lambda p: p["value"]),
        }
        for app in sorted(groups)
    ]


def _system_roles_catalogue() -> list[dict]:
    """The built-in system roles with their code-defined permission sets.

    Names/descriptions come from the ``accounts.Role`` catalogue rows when
    they have been seeded; otherwise the slug is humanized. Permissions are
    always resolved from ``ROLE_PERMISSIONS`` in code — never the DB — so a
    tampered row cannot widen a built-in role here either.
    """
    from accounts.models.role import Role

    rows: dict[str, "Role"] = {}
    try:
        rows = {r.slug: r for r in Role.objects.all()}
    except Exception:
        pass  # catalogue table not migrated yet — humanize slugs instead
    out = []
    for slug, perms in ROLE_PERMISSIONS.items():
        row = rows.get(slug)
        out.append(
            {
                "slug": slug,
                "name": row.name if row else _humanize(slug),
                "description": row.description if row else "",
                "permissions": sorted(p.value for p in perms),
            }
        )
    return out


class CustomRoleViewSet(viewsets.ModelViewSet):
    """Custom role management."""

    serializer_class = CustomRoleSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return CustomRole.objects.select_related("created_by")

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

    @action(detail=False, methods=["get"])
    @require_perm(Permission.TENANT_MANAGE)
    def catalogue(self, request, pk=None):
        """GET /admin/roles/catalogue/ — system roles + permission groups."""
        return Response(
            {
                "system_roles": _system_roles_catalogue(),
                "permissions": _permission_catalogue(),
            }
        )

    @action(detail=True, methods=["get"])
    @require_perm(Permission.TENANT_MANAGE)
    def members(self, request, pk=None):
        """GET /roles/{id}/members/ — users holding this custom role."""
        role = self.get_object()
        users = [
            {
                "id": a.user_id,
                "email": a.user.email,
                "name": a.user.get_full_name() or a.user.email,
                "primary_role": a.user.role,
                "assigned_at": a.assigned_at,
            }
            for a in role.user_assignments.select_related("user").order_by(
                "user__email"
            )
        ]
        return Response({"members": users})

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
