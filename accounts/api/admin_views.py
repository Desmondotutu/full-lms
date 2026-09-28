"""
Admin DRF ViewSets for User, Group, and Permission management.

These endpoints mirror what the Django admin sites expose and are
intended for the React admin frontend to consume.
"""
from django.contrib.auth.models import Group, Permission
from rest_framework import viewsets, filters
from rest_framework.permissions import IsAuthenticated

from accounts.models.custom_user import CustomUser
from core_platform.rbac import require_perm, Permission as Perm

from .admin_serializers import (
    AdminUserSerializer, AdminUserCreateSerializer,
    GroupSerializer, PermissionSerializer,
)


class AdminUserViewSet(viewsets.ModelViewSet):
    """
    Full CRUD for users — mirrors Django admin UserAdmin.

    GET/POST  /api/admin/users/
    GET/PUT/PATCH/DELETE /api/admin/users/{id}/
    """
    queryset = CustomUser.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["staff_id", "email", "first_name", "last_name"]
    ordering_fields = ["email", "first_name", "last_name", "role", "is_staff", "is_active", "date_joined"]
    ordering = ["-date_joined"]

    def get_serializer_class(self):
        if self.action == "create":
            return AdminUserCreateSerializer
        return AdminUserSerializer

    @require_perm(Perm.TENANT_VIEW_USERS)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Perm.TENANT_VIEW_USERS)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class AdminGroupViewSet(viewsets.ModelViewSet):
    """
    CRUD for auth Groups — mirrors Django admin Group admin.
    """
    queryset = Group.objects.all()
    serializer_class = GroupSerializer

    @require_perm(Perm.TENANT_VIEW_USERS)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Perm.TENANT_VIEW_USERS)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class AdminPermissionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only view for auth Permissions — mirrors Django admin Permission admin.
    """
    queryset = Permission.objects.all()
    serializer_class = PermissionSerializer

    @require_perm(Perm.TENANT_VIEW_USERS)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Perm.TENANT_VIEW_USERS)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)
