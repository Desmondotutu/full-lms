"""
Read-only EnrollmentAudit ViewSet (moved from tenant_admin_views.py).

- EnrollmentAuditViewSet: read-only audit trail (append-only by design).
"""
from rest_framework import viewsets, filters

from academic.models import EnrollmentAudit
from core_platform.rbac import require_perm, Permission as Perm

from .admin_serializers import EnrollmentAuditSerializer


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
