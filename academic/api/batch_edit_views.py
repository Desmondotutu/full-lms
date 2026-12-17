"""
Batch Edit (Blackboard parity — T-BB-01).

Bulk edit of content items: one action applies to many items at once.
Supported operations (scope §2 B, "Batch Edit"):
  - shift dates: shift release_at / hide_at by N days
  - visibility:  publish / unpublish (is_published)
  - dates:       set release_at / hide_at explicitly
  - delete:      delete the selected items (requires confirmation flag)

Every bulk mutation is audited per item and wrapped in a transaction, so a
partial failure applies no changes (all-or-nothing).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.api.course_access_permissions import (
    IsCourseMember,
    require_course_permission,
)
from academic.models import ContentItem, CourseModule
from core_platform.audit import AuditLogger
from core_platform.rbac import Permission

logger = logging.getLogger(__name__)


def _audit(*, actor, action, target_type, target_id, metadata=None):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("audit log failed for %s", action, exc_info=True)


class BatchEditView(APIView):
    """
    POST /api/batch-edit/
        Body:
          {
            "course_id": 1,
            "item_ids": [1, 2, 3],
            "action": "update" | "delete",
            "changes": {                       # for action=update
                "release_at": "...",          # optional
                "hide_at": "...",             # optional
                "is_published": true,         # optional
                "module_id": 7                # optional (move to module)
            },
            "shift_days": 7,                   # optional; shift release/hide
            "confirm_delete": true             # required for action=delete
          }
    """

    permission_classes = [IsCourseMember]

    def post(self, request):
        item_ids = request.data.get("item_ids") or []
        action_kind = request.data.get("action")
        changes = request.data.get("changes") or {}
        course_id = request.data.get("course_id")

        if not course_id:
            return Response(
                {"detail": "course_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(item_ids, list) or not item_ids:
            return Response(
                {"detail": "item_ids must be a non-empty list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if action_kind not in ("update", "delete"):
            return Response(
                {"detail": "action must be 'update' or 'delete'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Course-scoped permission gate (COURSE_EDIT or CONTENT_BUILD in that
        # course — the course-level equivalent of the system-permission check).
        if not require_course_permission(
            request, int(course_id), Permission.COURSE_EDIT
        ) and not require_course_permission(request, int(course_id), Permission.CONTENT_BUILD):
            return Response(
                {"detail": "Your role in this course does not grant edit rights."},
                status=status.HTTP_403_FORBIDDEN,
            )

        items = ContentItem.objects.select_related("module__course").filter(id__in=item_ids)
        found = set(items.values_list("id", flat=True))
        missing = [i for i in item_ids if i not in found]
        if missing:
            return Response(
                {"detail": f"Unknown item id(s): {missing}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Every item must belong to the named course.
        courses = set(items.values_list("module__course_id", flat=True))
        if courses != {int(course_id)}:
            return Response(
                {"detail": "All items in a batch must belong to the named course."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate / prepare the update payload once.
        update_fields = {}
        shift_days = None
        if action_kind == "update":
            try:
                update_fields, shift_days = self._validate_update(
                    changes, request.data.get("shift_days")
                )
            except ValidationError as exc:
                return Response(
                    {"detail": " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        with transaction.atomic():
            if action_kind == "delete":
                if not request.data.get("confirm_delete"):
                    return Response(
                        {"detail": "confirm_delete: true is required to delete."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                for item in items:
                    item.delete()
                    _audit(
                        actor=request.user,
                        action="content.batch_deleted",
                        target_type="content_item",
                        target_id=item.pk,
                        metadata={"batch": True},
                    )
                return Response(
                    {
                        "deleted": len(item_ids),
                        "action": "delete",
                    }
                )

            # update
            for item in items:
                for field, value in update_fields.items():
                    setattr(item, field, value)
                if shift_days:
                    for field in ("release_at", "hide_at"):
                        current = getattr(item, field)
                        if current is not None:
                            setattr(item, field, current + timedelta(days=shift_days))
                item.save()
                _audit(
                    actor=request.user,
                    action="content.batch_updated",
                    target_type="content_item",
                    target_id=item.pk,
                    metadata={"changes": update_fields, "shift_days": shift_days},
                )
            return Response(
                {
                    "updated": len(item_ids),
                    "action": "update",
                    "changes": update_fields,
                    "shift_days": shift_days,
                }
            )

    def _validate_update(self, changes: dict, shift_days):
        """Return (validated_field_dict, shift_days) or raise 400."""
        allowed = {"release_at", "hide_at", "is_published", "module_id"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValidationError(f"Unknown change field(s): {sorted(unknown)}")

        out = {}
        for key in ("release_at", "hide_at"):
            if key in changes and changes[key] is not None:
                from django.utils.dateparse import parse_datetime

                parsed = parse_datetime(changes[key])
                if parsed is None:
                    raise ValidationError(f"Invalid datetime for {key}: {changes[key]}")
                out[key] = parsed
        if "is_published" in changes:
            out["is_published"] = bool(changes["is_published"])
        if "module_id" in changes:
            module_id = changes["module_id"]
            if not CourseModule.objects.filter(pk=module_id).exists():
                raise ValidationError(f"Unknown module_id: {module_id}")
            out["module_id"] = module_id

        shift = None
        if shift_days is not None:
            try:
                shift = int(shift_days)
            except (TypeError, ValueError):
                raise ValidationError("shift_days must be an integer.")

        return out, shift
