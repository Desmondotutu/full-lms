"""
Admin ViewSets for Tenant management and EnrollmentAudit.

- AdminTenantViewSet: mirrors the Tenant admin on the super admin site.
- EnrollmentAuditViewSet: read-only audit trail (append-only by design).
"""
from rest_framework import viewsets, filters
from rest_framework.permissions import IsAuthenticated

from tenants.models import Tenant
from academic.models import EnrollmentAudit
from core_platform.rbac import require_perm, Permission as Perm

from .admin_serializers import TenantSerializer, EnrollmentAuditSerializer


class AdminTenantViewSet(viewsets.ModelViewSet):
    """
    CRUD for Tenants — mirrors Django super admin Tenant admin.

    GET/POST  /api/admin/tenants/
    GET/PUT/PATCH/DELETE /api/admin/tenants/{id}/
    """
    queryset = Tenant.objects.all()
    serializer_class = TenantSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["organization_name", "subdomain", "organization_email"]
    ordering_fields = ["organization_name", "subdomain", "status", "is_active", "id"]
    ordering = ["-id"]

    def get_queryset(self):
        # In tenant schema context, return only current tenant
        if hasattr(self.request, 'tenant') and self.request.tenant:
            return Tenant.objects.filter(id=self.request.tenant.id)
        # In public schema (super admin), return all
        return Tenant.objects.all()

    @require_perm(Perm.PLATFORM_VIEW_TENANTS)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Perm.PLATFORM_VIEW_TENANTS)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Perm.PLATFORM_MANAGE_TENANTS)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Perm.PLATFORM_MANAGE_TENANTS)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Perm.PLATFORM_MANAGE_TENANTS)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Perm.PLATFORM_MANAGE_TENANTS)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)


class EnrollmentAuditViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only audit trail for enrollment changes.

    GET /api/admin/enrollment-audits/
    GET /api/admin/enrollment-audits/{id}/

    Append-only by design — no create/update/delete.
    """
    queryset = (
        EnrollmentAudit.objects
        .select_related("enrollment", "enrollment__student",
                        "enrollment__course_offering__course", "actor")
        .order_by("-timestamp")
    )
    serializer_class = EnrollmentAuditSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        "enrollment__student__email",
        "enrollment__student__first_name",
        "enrollment__student__last_name",
        "enrollment__course_offering__course__code",
        "action",
    ]
    ordering_fields = ["timestamp", "action"]
    ordering = ["-timestamp"]

    def get_queryset(self):
        qs = super().get_queryset()
        # Filter by enrollment_id if provided
        enrollment_id = self.request.query_params.get("enrollment_id")
        if enrollment_id:
            qs = qs.filter(enrollment_id=enrollment_id)
        # Filter by action if provided
        action = self.request.query_params.get("action")
        if action:
            qs = qs.filter(action=action)
        return qs

    @require_perm(Perm.ENROLLMENT_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Perm.ENROLLMENT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)
