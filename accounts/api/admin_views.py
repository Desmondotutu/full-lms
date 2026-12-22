"""
Admin DRF ViewSets for User, Group, and Permission management.

These endpoints mirror what the Django admin sites expose and are
intended for the React admin frontend to consume.

Sprint 2 (Unified Upgrade) additions on the user console:
- Deactivation vs. deletion: DELETE deactivates by default; ``?permanent=true``
  hard-deletes and is reserved for platform admins. Both are audited.
- POST /api/admin/users/import/ — CSV bulk import (max 500 rows).
- POST /api/admin/users/{id}/login-as/ — audited impersonation with a
  mandatory reason; exit via POST /api/auth/login-as/exit/.
- FERPA: every education-record access (retrieve) is audit-logged.
"""
import csv
import io

from django.contrib.auth import login as auth_login
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from rest_framework import status, viewsets, filters
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.models.custom_user import CustomUser
from core_platform.audit import AuditLogger, AuditEventSeverity, AuditEventAction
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
    POST      /api/admin/users/import/
    POST      /api/admin/users/{id}/login-as/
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
        # FERPA: inspecting an education record is itself an auditable access.
        AuditLogger().log(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_type="user",
            target_id=kwargs.get("pk"),
            request=request,
            metadata={"via": "admin_console"},
        )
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
        """Deactivation by default; ``?permanent=true`` hard-deletes
        (platform admins only). Both paths are audited."""
        target = self.get_object()
        if target.id == request.user.id:
            return Response(
                {"detail": "You cannot deactivate or delete your own account."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        permanent = str(request.query_params.get("permanent", "")).lower() in (
            "1", "true", "yes",
        )
        if permanent:
            if not (request.user.is_superuser or request.user.role == "platform_admin"):
                return Response(
                    {"detail": "Permanent deletion is restricted to platform admins. "
                               "Omit ?permanent=true to deactivate instead."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            AuditLogger().log(
                actor=request.user,
                action=AuditEventAction.USER_DELETED,
                target_type="user",
                target_id=target.id,
                severity=AuditEventSeverity.WARNING,
                request=request,
                metadata={"email": target.email, "role": target.role},
            )
            target.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        target.is_active = False
        target.save(update_fields=["is_active"])
        AuditLogger().log(
            actor=request.user,
            action=AuditEventAction.USER_DEACTIVATED,
            target_type="user",
            target_id=target.id,
            request=request,
            metadata={"email": target.email},
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    @action(detail=False, methods=["post"], url_path="import")
    def import_users(self, request):
        """POST /api/admin/users/import/ — CSV bulk import (Unified Upgrade,
        Sprint 2 task 1).

        Accepts multipart ``file`` (CSV with header:
        email,first_name,last_name,role[,staff_id]) or JSON ``{"rows": [...]}``.
        Imported users start with unusable passwords — send them the existing
        invitation/reset flow to set credentials. Valid rows are imported;
        invalid rows are reported individually (never silently skipped).
        """
        rows = []
        upload = request.FILES.get("file")
        if upload is not None:
            try:
                text = upload.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                return Response({"file": ["File must be UTF-8 encoded."]},
                                status=status.HTTP_400_BAD_REQUEST)
            rows = list(csv.DictReader(io.StringIO(text)))
        elif isinstance(request.data, dict) and request.data.get("rows"):
            rows = request.data["rows"]
            if not isinstance(rows, list):
                return Response({"rows": ["Must be a list of row objects."]},
                                status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response(
                {"detail": "Provide a CSV 'file' upload or a JSON 'rows' list."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not rows:
            return Response({"detail": "No rows to import."},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(rows) > 500:
            return Response({"detail": "Maximum 500 rows per import."},
                            status=status.HTTP_400_BAD_REQUEST)

        valid_roles = {choice for choice, _ in CustomUser.ROLE_CHOICES}
        created, errors = [], []
        for idx, raw in enumerate(rows, start=2):  # header is row 1
            row = raw if isinstance(raw, dict) else {}
            email = str(row.get("email") or "").strip().lower()
            first = str(row.get("first_name") or "").strip()
            last = str(row.get("last_name") or "").strip()
            role = str(row.get("role") or "student").strip().lower()
            staff_id = str(row.get("staff_id") or "").strip() or None

            problems = []
            if "@" not in email or email.startswith("@") or email.endswith("@"):
                problems.append("a valid email is required")
            if not first or not last:
                problems.append("first_name and last_name are required")
            if role not in valid_roles:
                problems.append(f"unknown role '{role}'")
            if problems:
                errors.append({"row": idx, "email": email, "errors": problems})
                continue

            try:
                with transaction.atomic():
                    if CustomUser.objects.filter(email=email).exists():
                        raise ValueError("user with this email already exists")
                    user = CustomUser(
                        email=email, first_name=first, last_name=last,
                        role=role, staff_id=staff_id, is_active=True,
                    )
                    user.set_unusable_password()  # credentials arrive via invite
                    user.full_clean(exclude=["password"])
                    user.save()
            except ValueError as exc:
                errors.append({"row": idx, "email": email,
                               "errors": [str(exc)]})
                continue
            except Exception as exc:  # unique staff_id, DB-level issues
                errors.append({"row": idx, "email": email, "errors": [str(exc)]})
                continue
            created.append({"row": idx, "id": user.id,
                            "email": user.email, "role": user.role})

        AuditLogger().log(
            actor=request.user,
            action=AuditEventAction.USER_BULK_IMPORTED,
            target_type="user",
            target_id=f"batch:{len(created)}",
            request=request,
            metadata={"created": len(created), "errors": len(errors)},
        )
        return Response({
            "created_count": len(created),
            "error_count": len(errors),
            "created": created,
            "errors": errors,
        }, status=status.HTTP_200_OK)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    @action(detail=False, methods=["post"], url_path="batch-delete")
    def batch_delete(self, request):
        """POST /api/admin/users/batch-delete/ — batch user deletion (P3 H5).

        Body: {"user_ids": [...], "confirm": true, "permanent": false}.
        Follows the single-user DELETE semantics: deactivation by
        default, permanent hard-delete only for platform admins.
        Safeguards, reported per user (the rest of the batch still runs):
        confirmation is mandatory; you cannot delete yourself; superadmin
        (superuser/platform_admin) accounts cannot be batch-deleted; the
        last active administrator cannot be removed; legal-hold accounts
        cannot be permanently deleted. Every outcome is audit-logged.
        """
        user_ids = request.data.get("user_ids")
        if not isinstance(user_ids, list) or not user_ids:
            return Response({"user_ids": ["Provide a non-empty list of user ids."]},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(user_ids) > 500:
            return Response({"user_ids": ["Maximum 500 users per batch."]},
                            status=status.HTTP_400_BAD_REQUEST)
        if request.data.get("confirm") is not True:
            return Response(
                {"confirm": ["Confirmation required: resend with "
                             "\"confirm\": true to proceed."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        permanent = request.data.get("permanent") is True
        if permanent and not (
            request.user.is_superuser or request.user.role == "platform_admin"
        ):
            return Response(
                {"detail": "Permanent deletion is restricted to platform "
                           "admins. Omit \"permanent\" to deactivate instead."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # De-duplicate, preserving order; non-integer ids are row errors.
        seen, ordered_ids, errors = set(), [], []
        for raw in user_ids:
            try:
                uid = int(raw)
            except (TypeError, ValueError):
                errors.append({"id": raw, "errors": ["not a valid user id"]})
                continue
            if uid not in seen:
                seen.add(uid)
                ordered_ids.append(uid)

        targets = {
            u.id: u for u in CustomUser.objects.filter(id__in=ordered_ids)
        }
        admin_roles = ("platform_admin", "institution_admin")
        # Active admins who survive this batch; removing admins is only
        # allowed while at least one active administrator remains.
        remaining_admins = CustomUser.objects.filter(
            is_active=True, role__in=admin_roles,
        ).exclude(id__in=ordered_ids).count()

        deleted, deactivated = [], []
        for uid in ordered_ids:
            target = targets.get(uid)
            if target is None:
                errors.append({"id": uid, "errors": ["user not found"]})
                continue
            if target.id == request.user.id:
                errors.append({"id": uid, "email": target.email,
                               "errors": ["you cannot delete your own account"]})
                continue
            if target.is_superuser or target.role == "platform_admin":
                errors.append({"id": uid, "email": target.email,
                               "errors": ["superadmin accounts cannot be "
                                          "batch-deleted"]})
                continue
            if permanent and target.legal_hold:
                errors.append({"id": uid, "email": target.email,
                               "errors": ["account is under legal hold"]})
                continue
            is_active_admin = target.is_active and target.role in admin_roles
            if is_active_admin and remaining_admins < 1:
                errors.append({"id": uid, "email": target.email,
                               "errors": ["cannot remove the last active "
                                          "administrator"]})
                continue
            email, role = target.email, target.role
            if permanent:
                target.delete()
                deleted.append({"id": uid, "email": email})
                action = AuditEventAction.USER_DELETED
            else:
                if target.is_active:
                    target.is_active = False
                    target.save(update_fields=["is_active"])
                deactivated.append({"id": uid, "email": email})
                action = AuditEventAction.USER_DEACTIVATED
            AuditLogger().log(
                actor=request.user,
                action=action,
                target_type="user",
                target_id=uid,
                severity=AuditEventSeverity.WARNING,
                request=request,
                metadata={"email": email, "role": role, "batch": True,
                          "permanent": permanent},
            )

        AuditLogger().log(
            actor=request.user,
            action=AuditEventAction.USER_BATCH_DELETED,
            target_type="user",
            target_id=f"batch:{len(deleted) + len(deactivated)}",
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={"deleted": len(deleted),
                      "deactivated": len(deactivated),
                      "errors": len(errors), "permanent": permanent},
        )
        return Response({
            "deleted_count": len(deleted),
            "deactivated_count": len(deactivated),
            "error_count": len(errors),
            "deleted": deleted,
            "deactivated": deactivated,
            "errors": errors,
            "permanent": permanent,
        }, status=status.HTTP_200_OK)

    @require_perm(Perm.TENANT_MANAGE_USERS)
    @action(detail=True, methods=["post"], url_path="login-as")
    def login_as(self, request, pk=None):
        """POST /api/admin/users/{id}/login-as/ {reason} — audited impersonation
        (Sprint 2 task 2). The reason is MANDATORY and lands in the immutable
        audit trail together with who/whose/when. Exit via
        POST /api/auth/login-as/exit/.
        """
        target = self.get_object()
        reason = str(request.data.get("reason") or "").strip()
        if len(reason) < 5:
            return Response(
                {"reason": ["A reason of at least 5 characters is mandatory for Login As."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if target.id == request.user.id:
            return Response({"detail": "You are already signed in as yourself."},
                            status=status.HTTP_400_BAD_REQUEST)
        if request.session.get("login_as"):
            return Response(
                {"detail": "Already impersonating — exit the current Login As session first."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if (target.is_superuser or target.role == "platform_admin") and not (
            request.user.is_superuser or request.user.role == "platform_admin"
        ):
            return Response(
                {"detail": "Only platform admins may impersonate platform admins."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not target.is_active:
            return Response({"detail": "Cannot impersonate an inactive user."},
                            status=status.HTTP_400_BAD_REQUEST)

        admin = request.user
        audit_payload = {
            "who": admin.email,
            "whose_account": target.email,
            "why": reason[:500],
        }
        auth_login(request, target)  # rotates the session key
        request.session["login_as"] = {
            "original_user_id": admin.id,
            "original_email": admin.email,
            "reason": reason[:500],
            "target_id": target.id,
        }
        AuditLogger().log(
            actor=admin,
            action=AuditEventAction.LOGIN_AS,
            target_type="user",
            target_id=target.id,
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata=audit_payload,
        )
        return Response({
            "detail": f"Now signed in as {target.email}.",
            "impersonation": audit_payload,
        })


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
