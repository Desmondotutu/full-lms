"""
Workflow engine API (T-WF-06/07 — authoring surface).

The engine and its services were reachable only from Python; these views give
the Admin Tools authoring screen a real HTTP surface:

* ``GET  /api/workflows/events/``                 closed trigger vocabulary
* ``GET  /api/workflows/templates/``              list templates
* ``POST /api/workflows/templates/``              create a template + v1
* ``GET  /api/workflows/templates/<id>/``         detail (with version history)
* ``PATCH /api/workflows/templates/<id>/``        metadata only (name/description/
                                                  department/is_active)
* ``GET  /api/workflows/templates/<id>/versions/`` version history
* ``POST /api/workflows/templates/<id>/versions/`` publish a new version
* ``GET  /api/workflows/rules/``                  live rules
* ``POST /api/workflows/rules/``                  instantiate a rule from a version
* ``PATCH /api/workflows/rules/<id>/``            enable / disable
* ``GET  /api/workflows/executions/``             execution history

Design rules held here (T-WF-01, D3 ruling):

* **A version is never edited.** The only mutation path is publishing a new
  version, which demotes the previous one. Live rules keep pointing at the
  version they were instantiated from, so authoring cannot change behaviour in
  production behind anyone's back. There is deliberately no PATCH on a version.
* ``PATCH`` on a template touches metadata only — never its definitions.
* Authoring is permission/role-gated: holders of ``workflow.manage``
  (institution_admin, and platform_admin as the super role) always pass;
  head_of_training / quality_manager pass via the ``workflow_authoring_roles``
  allowlist. See ``services._can_author_workflow``.
* Every mutation is audited. The audit writer never throws.
"""
from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditLogger

from .models import (
    EVENT_LABELS,
    KNOWN_EVENTS,
    WorkflowRule,
    WorkflowRuleExecution,
    WorkflowTemplate,
    WorkflowVersion,
)
from .services import _can_author_workflow, create_new_version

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


def _version_json(version: WorkflowVersion) -> dict:
    return {
        "id": version.pk,
        "version_number": version.version_number,
        "definition": version.definition or {},
        "is_current": version.is_current,
        "created_by": version.created_by_id,
        "created_by_name": getattr(version.created_by, "full_name", None) or (
            getattr(version.created_by, "email", "") or None
        ),
        "created_at": version.created_at,
    }


def _template_json(template: WorkflowTemplate, *, include_versions: bool = False) -> dict:
    current = template.current_version
    data = {
        "id": template.pk,
        "name": template.name,
        "description": template.description,
        "department": template.department,
        "is_active": template.is_active,
        "author": template.author_id,
        "author_name": getattr(template.author, "full_name", None) or (
            getattr(template.author, "email", "") or None
        ),
        "current_version": _version_json(current) if current else None,
        "version_count": template.versions.count(),
        "rule_count": WorkflowRule.objects.filter(version__template=template).count(),
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }
    if include_versions:
        data["versions"] = [
            _version_json(v) for v in template.versions.select_related("created_by").order_by("-version_number")
        ]
    return data


def _rule_json(rule: WorkflowRule) -> dict:
    return {
        "id": rule.pk,
        "name": rule.name,
        "version": rule.version_id,
        "version_number": rule.version.version_number,
        "template": rule.version.template_id,
        "template_name": rule.version.template.name,
        "context_kind": rule.context_kind,
        "context_id": rule.context_id,
        "enabled": rule.enabled,
        "definition": rule.definition,
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


def _execution_json(execution: WorkflowRuleExecution) -> dict:
    return {
        "id": execution.pk,
        "rule": execution.rule_id,
        "rule_name": execution.rule.name,
        "version": execution.rule.version_id,
        "template_name": execution.rule.version.template.name,
        "event_id": execution.event_id,
        "event_key": execution.event_key,
        "status": execution.status,
        "result": execution.result,
        "created_at": execution.created_at,
    }


def _definition_error(exc: ValidationError) -> Response:
    if hasattr(exc, "message_dict"):
        detail = {key: list(values) for key, values in exc.message_dict.items()}
    elif hasattr(exc, "messages"):
        detail = {"detail": " ".join(exc.messages)}
    else:
        detail = {"detail": str(exc)}
    return Response(detail, status=status.HTTP_400_BAD_REQUEST)


class WorkflowAuthorView(APIView):
    """Authoring surface: authenticated *and* authorised to author workflows."""

    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not _can_author_workflow(request.user):
            raise PermissionDenied(
                "Workflow authoring is limited to platform and institution "
                "admins, heads of training and quality managers."
            )


class WorkflowEventListView(WorkflowAuthorView):
    """The closed trigger vocabulary — a template may only reference these."""

    def get(self, request):
        return Response(
            [
                {"key": key, "label": EVENT_LABELS.get(key, key)}
                for key in sorted(KNOWN_EVENTS)
            ]
        )


class WorkflowTemplateListView(WorkflowAuthorView):
    def get(self, request):
        templates = WorkflowTemplate.objects.select_related("author").prefetch_related("versions")
        return Response({"count": templates.count(), "results": [_template_json(t) for t in templates]})

    def post(self, request):
        name = (request.data.get("name") or "").strip()
        if not name:
            return Response({"name": ["This field is required."]}, status=status.HTTP_400_BAD_REQUEST)
        definition = request.data.get("definition") or {}
        if not isinstance(definition, dict):
            return Response(
                {"definition": ["Must be an object with events, conditions and actions."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            with transaction.atomic():
                template = WorkflowTemplate.objects.create(
                    name=name,
                    description=request.data.get("description") or "",
                    department=request.data.get("department") or "",
                    author=request.user,
                )
                version = create_new_version(
                    template, definition=definition, created_by=request.user
                )
        except ValidationError as exc:
            return _definition_error(exc)

        _audit(
            actor=request.user,
            action="workflow.template_created",
            target_type="workflow_template",
            target_id=template.pk,
            metadata={"name": template.name, "version": version.version_number},
        )
        return Response(
            _template_json(template, include_versions=True), status=status.HTTP_201_CREATED
        )


class WorkflowTemplateDetailView(WorkflowAuthorView):
    def get(self, request, pk: int):
        template = get_object_or_404(
            WorkflowTemplate.objects.select_related("author"), pk=pk
        )
        return Response(_template_json(template, include_versions=True))

    def patch(self, request, pk: int):
        """Metadata only. A version is never touched from here."""
        template = get_object_or_404(WorkflowTemplate, pk=pk)
        mutable = {"name", "description", "department", "is_active"}
        unknown = set(request.data) - mutable
        if unknown:
            return Response(
                {
                    "detail": (
                        "Only name, description, department and is_active can be "
                        f"edited here (publish a new version to change a definition). "
                        f"Unknown field(s): {sorted(unknown)}"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        for field in mutable:
            if field in request.data:
                value = request.data[field]
                if field == "name":
                    value = (value or "").strip()
                    if not value:
                        return Response(
                            {"name": ["This field may not be blank."]},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                setattr(template, field, value)
        template.save()
        _audit(
            actor=request.user,
            action="workflow.template_updated",
            target_type="workflow_template",
            target_id=template.pk,
            metadata={"fields": sorted(set(request.data) & mutable)},
        )
        return Response(_template_json(template, include_versions=True))


class WorkflowVersionListView(WorkflowAuthorView):
    def get(self, request, pk: int):
        template = get_object_or_404(WorkflowTemplate, pk=pk)
        versions = template.versions.select_related("created_by").order_by("-version_number")
        return Response(
            {"count": versions.count(), "results": [_version_json(v) for v in versions]}
        )

    def post(self, request, pk: int):
        """
        Publish a new version. The previous current version is demoted, never
        rewritten, and rules instantiated from it keep evaluating its
        definition.
        """
        template = get_object_or_404(WorkflowTemplate, pk=pk)
        definition = request.data.get("definition")
        if not isinstance(definition, dict):
            return Response(
                {"definition": ["Must be an object with events, conditions and actions."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            version = create_new_version(
                template, definition=definition, created_by=request.user
            )
        except ValidationError as exc:
            return _definition_error(exc)

        _audit(
            actor=request.user,
            action="workflow.version_published",
            target_type="workflow_version",
            target_id=version.pk,
            metadata={"template": template.pk, "version": version.version_number},
        )
        return Response(_version_json(version), status=status.HTTP_201_CREATED)


class WorkflowRuleListView(WorkflowAuthorView):
    def get(self, request):
        rules = WorkflowRule.objects.select_related(
            "version__template", "version__created_by"
        )
        template_id = request.query_params.get("template")
        if template_id:
            rules = rules.filter(version__template_id=template_id)
        enabled = request.query_params.get("enabled")
        if enabled in ("true", "false"):
            rules = rules.filter(enabled=enabled == "true")
        return Response({"count": rules.count(), "results": [_rule_json(r) for r in rules]})

    def post(self, request):
        name = (request.data.get("name") or "").strip()
        version_id = request.data.get("version")
        if not name:
            return Response({"name": ["This field is required."]}, status=status.HTTP_400_BAD_REQUEST)
        if not version_id:
            return Response({"version": ["This field is required."]}, status=status.HTTP_400_BAD_REQUEST)
        version = get_object_or_404(WorkflowVersion, pk=version_id)

        rule = WorkflowRule.objects.create(
            name=name,
            version=version,
            context_kind=request.data.get("context_kind") or "",
            context_id=request.data.get("context_id") or None,
            enabled=bool(request.data.get("enabled", True)),
            created_by=request.user,
        )
        _audit(
            actor=request.user,
            action="workflow.rule_created",
            target_type="workflow_rule",
            target_id=rule.pk,
            metadata={"template": version.template_id, "version": version.version_number},
        )
        return Response(_rule_json(rule), status=status.HTTP_201_CREATED)


class WorkflowRuleDetailView(WorkflowAuthorView):
    def get(self, request, pk: int):
        rule = get_object_or_404(
            WorkflowRule.objects.select_related("version__template"), pk=pk
        )
        return Response(_rule_json(rule))

    def patch(self, request, pk: int):
        """Enable / disable — the only mutable field on a live rule."""
        rule = get_object_or_404(
            WorkflowRule.objects.select_related("version__template"), pk=pk
        )
        unknown = set(request.data) - {"enabled"}
        if unknown:
            return Response(
                {
                    "detail": (
                        "A live rule exposes only 'enabled' here; behaviour comes "
                        f"from its version. Unknown field(s): {sorted(unknown)}"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if "enabled" not in request.data:
            return Response(
                {"enabled": ["This field is required."]}, status=status.HTTP_400_BAD_REQUEST
            )
        rule.enabled = bool(request.data["enabled"])
        rule.save(update_fields=["enabled", "updated_at"])
        _audit(
            actor=request.user,
            action="workflow.rule_enabled" if rule.enabled else "workflow.rule_disabled",
            target_type="workflow_rule",
            target_id=rule.pk,
            metadata={"enabled": rule.enabled},
        )
        return Response(_rule_json(rule))


class WorkflowExecutionListView(WorkflowAuthorView):
    """Execution history. Append-only rows written by the engine."""

    def get(self, request):
        executions = WorkflowRuleExecution.objects.select_related(
            "rule__version__template"
        )
        rule_id = request.query_params.get("rule")
        if rule_id:
            executions = executions.filter(rule_id=rule_id)
        template_id = request.query_params.get("template")
        if template_id:
            executions = executions.filter(rule__version__template_id=template_id)
        status_filter = request.query_params.get("status")
        if status_filter:
            executions = executions.filter(status=status_filter)
        event_key = request.query_params.get("event_key")
        if event_key:
            executions = executions.filter(event_key=event_key)
        try:
            limit = min(int(request.query_params.get("limit", 100)), 500)
        except (TypeError, ValueError):
            limit = 100
        return Response({"results": [_execution_json(e) for e in executions[:limit]]})
