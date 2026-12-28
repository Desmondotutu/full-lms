"""
Tool-connector API (Phase 4 Sprint 20, task 3).

Staff-facing, offering-scoped. The important behaviours are the refusals, and
they are not interchangeable:

* **An unauthorised connector is 403 naming the vendor**, from
  ``standards.tool_adapters.NotAuthorised``. Not an empty list — an empty list
  is indistinguishable from a course with no files, and the instructor concludes
  the wrong thing about their own materials.
* **A connector not linked to this offering is 404.** Whether the institution
  holds a Turnitin account is not a learner's business, and neither is it the
  business of an instructor on a course the connector was never scoped to.
* **A provider with no adapter is 502**, not a 404: the platform is
  misconfigured, and telling the caller "not found" sends them looking in the
  wrong place. The response carries the remediation the adapter declared.

Learners get none of this. Reading a vendor library is an authoring action.

**Turnitin is deliberately absent from this dispatcher.** Its two capabilities
are ``submit`` and ``poll``, both of which take a model instance the caller must
not choose; they are reached through
``academic.services.originality_service``, which owns the attempt. A generic
``{capability}`` endpoint that could be handed ``poll`` plus an arbitrary id
would be a way to read another student's originality report.
"""

from __future__ import annotations

import logging

from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.rbac import Permission, require_perm
from standards import tool_adapters
from standards.models import ToolConnector
from standards.permissions import FLAG_TOOLS, FlagEnabled

logger = logging.getLogger(__name__)

#: Who may reach a vendor library for a given offering. Grader is excluded
#: deliberately: grading a submission does not imply authority to browse every
#: document the institution holds.
_VENDOR_ROLES = ("instructor", "course_builder", "ta", "live_session_host")


def _may_use_vendor(request, offering) -> bool:
    """
    Whether this user may browse a vendor library on this offering.

    Follows ``academic.api.phase_f_views._offering_staff``: the offering's own
    ``instructor`` counts, **and** so does a teaching assignment. Checking only
    the assignment table is the defect this replaced — an offering created with
    ``instructor=`` and no ``TeachingAssignment`` row is the ordinary case for
    most courses, so the primary author of a course was refused every connector.

    Narrower than ``_offering_staff`` on purpose: ``grader`` and ``examiner``
    mark submissions, which is not authority to browse every document the
    institution holds.
    """
    from academic.models.teaching import TeachingAssignment

    user = request.user
    if not user or not user.is_authenticated:
        return False
    from core_platform.rbac import effective_system_roles

    if set(effective_system_roles(user)) & {
        "institution_admin", "platform_admin",
    }:
        return True
    if offering.instructor_id == user.id:
        return True
    return TeachingAssignment.objects.filter(
        user=user, offering=offering, role__in=_VENDOR_ROLES,
    ).exists()


def _adapter_for(key: str, *, authorised: bool):
    """The adapter, or ``None``. Never a generic stand-in."""
    try:
        return tool_adapters.get_adapter(key, authorised=authorised)
    except tool_adapters.ToolError:
        return None


class ToolConnectorSerializer(serializers.ModelSerializer):
    """What is connected, whether the grant exists, and what it can answer."""

    display_label = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()
    has_adapter = serializers.SerializerMethodField()
    offerable_kinds = serializers.SerializerMethodField()

    class Meta:
        model = ToolConnector
        fields = ["id", "provider_key", "label", "display_label", "kind",
                  "is_authorised", "authorised_at", "settings", "last_used_at",
                  "capabilities", "has_adapter", "offerable_kinds"]

    def get_display_label(self, obj) -> str:
        adapter = _adapter_for(obj.provider_key, authorised=obj.is_authorised)
        return adapter.label if adapter else obj.provider_key

    def get_capabilities(self, obj) -> list:
        adapter = _adapter_for(obj.provider_key, authorised=obj.is_authorised)
        return list(adapter.capabilities) if adapter else []

    def get_has_adapter(self, obj) -> bool:
        return _adapter_for(obj.provider_key, authorised=False) is not None

    def get_offerable_kinds(self, obj) -> list:
        """Which connector kinds this vendor can serve.

        An admin picking a connector has to choose a ``kind``, and the wrong
        choice produces a row that is authorised and then silently unusable.
        This is derived from the adapter, not from a hand-kept list.
        """
        adapter = _adapter_for(obj.provider_key, authorised=False)
        if adapter is None:
            return []
        if issubclass(type(adapter), tool_adapters.TurnitinAdapter):
            return [ToolConnector.Kind.ORIGINALITY]
        if issubclass(type(adapter), tool_adapters.VideoLibraryAdapter):
            return [ToolConnector.Kind.VIDEO_LIBRARY]
        if issubclass(type(adapter), tool_adapters.DocumentLibraryAdapter):
            return [ToolConnector.Kind.DOCUMENT_LIBRARY]
        if issubclass(type(adapter), tool_adapters.Lti13ToolAdapter):
            return [ToolConnector.Kind.LTI_TOOL]
        return []


class ToolConnectorViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ``/api/standards/tools/`` — what is connected and what it can do.

    Read-only on purpose. Authorisation is recorded by an administrator who
    completed an OAuth grant out of band; there is no endpoint that mints one,
    because an endpoint that flipped ``is_authorised`` would let anyone grant
    themselves a Turnitin account for the institution.

    The registry itself is an administrator surface (28 Dec 2026:
    tool-connectors is institution admin + superadmin only, and the
    serializer exposes connector ``settings``). Browsing a vendor
    library *inside a course* stays offering-scoped via ToolProxyView.
    """

    serializer_class = ToolConnectorSerializer
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_TOOLS

    def get_queryset(self):
        return ToolConnector.objects.all()

    @require_perm(Permission.TENANT_MANAGE)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @action(detail=False, methods=["get"], url_path="registry")
    @require_perm(Permission.TENANT_MANAGE)
    def registry(self, request):
        """Every adapter this deployment knows about, authorised or not."""
        return Response(tool_adapters.describe_registry())


#: The exact arguments each dispatcher capability accepts. An allow-list, not a
#: pass-through: a client cannot smuggle an argument the adapter never declared,
#: and adding a capability forces a decision about what it may receive.
_CAPABILITY_ARGS = {
    "list_files": ("folder", "query", "limit"),
    "share_link": ("external_id", "audience"),
    "list_videos": ("folder", "query", "limit"),
    "ready_videos": ("folder", "query", "limit"),
    "embed_url": ("external_id",),
    "describe": ("tool",),
}


class ToolProxyView(APIView):
    """
    ``POST /api/standards/tools/{key}/{capability}/`` — call one adapter method.

    One endpoint dispatching by capability rather than a route per vendor per
    verb: the capability list is what the adapters declare, so adding a vendor
    adds a class and no URL.
    """

    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_TOOLS

    def post(self, request, key, capability):
        from academic.models.course import CourseOffering

        offering = CourseOffering.objects.filter(
            pk=request.data.get("offering")).first()
        if offering is None:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)
        if not _may_use_vendor(request, offering):
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)

        connector = ToolConnector.objects.filter(provider_key=key).first()
        if connector is None or not connector.is_authorised:
            # Name the vendor: the reader has to go and arrange the grant. An
            # empty list would read as "you have no files".
            return Response(
                {"detail": f"{key} is not authorised for this tenant.",
                 "code": "not_authorised", "provider": key,
                 "remediation": {"action": "authorise_account", "provider": key}},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not connector.is_available_to(offering):
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)

        try:
            adapter = tool_adapters.get_adapter(key, authorised=True)
        except tool_adapters.ToolError as exc:
            # 502: the tenant has authorised a provider this deployment has no
            # adapter for. Nothing the caller can retry will change that.
            logger.warning("connector %s has no adapter: %s", key, exc.detail)
            return Response({"detail": exc.detail, "code": exc.code,
                             "remediation": exc.remediation},
                            status=status.HTTP_502_BAD_GATEWAY)

        if capability not in adapter.capabilities:
            return Response(
                {"detail": f"{key} does not support {capability!r}.",
                 "code": "capability_unsupported",
                 "capabilities": list(adapter.capabilities)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        kwargs = {k: request.data[k]
                  for k in _CAPABILITY_ARGS.get(capability, ())
                  if k in request.data}
        try:
            result = getattr(adapter, capability)(**kwargs)
        except tool_adapters.NotAuthorised as exc:
            return Response({"detail": exc.detail, "code": exc.code,
                             "remediation": exc.remediation},
                            status=status.HTTP_403_FORBIDDEN)
        except tool_adapters.ToolError as exc:
            return Response({"detail": exc.detail, "code": exc.code,
                             "remediation": exc.remediation},
                            status=status.HTTP_502_BAD_GATEWAY)
        except TypeError as exc:
            # A missing or misspelled argument. 400, naming the message, rather
            # than a 500 that blames the vendor.
            return Response({"detail": str(exc),
                             "accepted": list(_CAPABILITY_ARGS.get(capability, ()))},
                            status=status.HTTP_400_BAD_REQUEST)

        connector.mark_used()
        return Response(result)