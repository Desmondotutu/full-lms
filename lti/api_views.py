"""
LTI 1.3 platform endpoints.

Flow (core launch):
1. Tool calls GET /api/lti/login/?... (OIDC third-party initiated login).
2. We verify the tool + user session, create Lti_oidc_state, and redirect to
   the tool's OIDC initiation URL with a platform authorization request.
3. The tool calls back with state; we validate and POST the signed
   id_token to the tool's launch/deep-linking URL (form_post via
   auto-submitting HTML form).
"""

import json
import logging
import urllib.parse

import jwt
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core_platform.audit import AuditEventAction, AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission as Perm
from core_platform.rbac import has_permission

from . import services
from .models import Lti_oidc_state, LtiDeployment, LtiLaunchRecord, LtiResourceLink, LtiTool

logger = logging.getLogger(__name__)

AuditEventAction.LTI_LAUNCHED = "lti.launched"
AuditEventAction.LTI_TOOL_CONFIGURED = "lti.tool_configured"
AuditEventAction.LTI_GRADE_SENT = "lti.grade_received"


# ── Platform endpoints (no auth: they speak JWT/CLI credentials) ────────────


@csrf_exempt
@require_http_methods(["GET", "POST"])
def login_initiation_view(request):
    """OIDC third-party initiated login (the tool starts the flow).

    Required params: iss, login_hint, target_link_uri.
    Optional: lti_message_hint, client_id, lti_deployment_id.

    Browser navigations (Accept: text/html or ?browser=1) are 302-redirected
    to the tool's initiation URL; API callers receive JSON.
    """
    iss = request.GET.get("iss") or request.POST.get("iss")
    login_hint = request.GET.get("login_hint") or request.POST.get("login_hint")
    target_link_uri = request.GET.get("target_link_uri") or request.POST.get("target_link_uri")
    client_id = request.GET.get("client_id") or request.POST.get("client_id") or ""

    if not (iss and login_hint and target_link_uri):
        return JsonResponse(
            {
                "error": "invalid_request",
                "error_description": "iss, login_hint and target_link_uri are required.",
            },
            status=400,
        )

    # login_hint carries our user id for this integration path
    from accounts.models.custom_user import CustomUser

    user = CustomUser.objects.filter(id=login_hint).first()
    if user is None or not user.is_active:
        return JsonResponse(
            {"error": "access_denied", "error_description": "Unknown launch user."}, status=403
        )

    deployment = None
    deployment_hint = request.GET.get("lti_deployment_id") or request.POST.get("lti_deployment_id")
    if deployment_hint:
        deployment = LtiDeployment.objects.filter(deployment_id=deployment_hint).first()
    if deployment is None:
        # Fall back: find any active deployment whose tool accepts this target
        deployment = (
            LtiDeployment.objects.filter(
                tool__is_active=True,
                tool__launch_url__startswith=target_link_uri.split("?")[0],
            )
            .select_related("tool")
            .first()
        )
    if deployment is None:
        return JsonResponse(
            {
                "error": "access_denied",
                "error_description": "No active deployment for this target.",
            },
            status=404,
        )

    tool = deployment.tool
    if not tool.is_active:
        return JsonResponse(
            {"error": "access_denied", "error_description": "Tool is disabled."}, status=403
        )
    if client_id and client_id != tool.client_id:
        return JsonResponse(
            {
                "error": "invalid_request",
                "error_description": "client_id does not match the deployment's tool.",
            },
            status=400,
        )

    state = Lti_oidc_state.new_token()
    nonce = Lti_oidc_state.new_token(24)
    Lti_oidc_state.objects.create(
        state=state, nonce=nonce, tool=tool, user=user, deployment=deployment
    )

    params = {
        "scope": "openid",
        "response_type": "id_token",
        "response_mode": "form_post",
        "prompt": "none",
        "client_id": tool.client_id,
        "redirect_uri": tool.deep_linking_url or tool.launch_url,
        "login_hint": login_hint,
        "state": state,
        "nonce": nonce,
    }
    initiation = tool.oidc_initiation_url + "?" + urllib.parse.urlencode(params)

    wants_html = "text/html" in (request.headers.get("Accept") or "") or request.GET.get(
        "browser"
    ) in ("1", "true")
    if wants_html and request.method == "GET":
        from django.shortcuts import redirect

        return redirect(initiation)
    return JsonResponse({"redirect_url": initiation})


@csrf_exempt
@require_http_methods(["GET", "POST"])
def launch_view(request):
    """Complete a launch: POST {state} (SPA) or GET ?state= (browser).

    Returns an auto-submitting form posting the signed id_token to the tool
    (form_post, per the LTI spec).
    """
    if request.method == "GET":
        state_value = request.GET.get("state") or ""
    else:
        try:
            payload = json.loads(request.body or b"{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "invalid_request"}, status=400)
        state_value = payload.get("state") or ""
    oidc_state = (
        Lti_oidc_state.objects.select_related(
            "tool", "user", "deployment", "deployment__course_offering__course"
        )
        .filter(state=state_value)
        .first()
    )
    if oidc_state is None or oidc_state.is_expired():
        return JsonResponse(
            {
                "error": "invalid_state",
                "detail": "Launch session expired. Restart from the course.",
            },
            status=400,
        )
    # Single-use
    oidc_state.delete()

    user = oidc_state.user
    if not user.is_active:
        return JsonResponse({"error": "access_denied", "detail": "Account inactive."}, status=403)

    resource_link_id = uuid4_hex()
    claims = services.build_launch_claims(
        request,
        user=user,
        deployment=oidc_state.deployment,
        nonce=oidc_state.nonce,
        resource_link_id=resource_link_id,
        deep_linking=oidc_state.deep_linking,
    )

    id_token, kid = services.sign_platform_id_token(claims)

    launch_record = LtiLaunchRecord.objects.create(
        tool=oidc_state.tool,
        user=user,
        course_offering=oidc_state.deployment.course_offering,
        lti_roles=services.lti_role_for(user),
        context_label=claims["https://purl.imsglobal.org/spec/lti/claim/context"]["label"],
    )
    # A launch that resolves to a live session is also an attendance mark
    # (Sprint 17). Most launches are publishers and labs, and this answers
    # "no" to all of them — but the launch is the evidence, so capturing it
    # here is what makes the register automatic rather than a thing an
    # instructor has to remember to tick.
    try:
        from .services_live import record_launch_attendance

        record_launch_attendance(launch_record)
    except Exception:  # pragma: no cover - attendance must never block a launch
        logger.exception("live attendance capture failed for launch %s", launch_record.pk)
    AuditLogger().log(
        actor=user,
        action=AuditEventAction.LTI_LAUNCHED,
        target_type="lti_tool",
        target_id=oidc_state.tool.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={
            "tool": oidc_state.tool.name,
            "deep_linking": oidc_state.deep_linking,
            "roles": services.lti_role_for(user),
        },
    )

    target_uri = (
        oidc_state.tool.deep_linking_url if oidc_state.deep_linking else oidc_state.tool.launch_url
    )
    form_html = _auto_submit_form(
        target_uri,
        {
            "id_token": id_token,
            "state": state_value,
        },
    )
    return HttpResponse(form_html, content_type="text/html")


def uuid4_hex() -> str:
    import uuid

    return uuid.uuid4().hex


def _auto_submit_form(target_uri: str, fields: dict) -> str:
    inputs = "".join(
        f'<input type="hidden" name="{_esc(k)}" value="{_esc(v)}" />' for k, v in fields.items()
    )
    return f"""<!doctype html>
<html><body onload="document.forms[0].submit()">
<noscript><button type="submit" form="lti-form">Continue to tool</button></noscript>
<form id="lti-form" method="POST" action="{_esc(target_uri)}">{inputs}</form>
</body></html>"""


def _esc(value: str) -> str:
    from html import escape

    return escape(str(value), quote=True)


@csrf_exempt
@require_http_methods(["GET"])
def jwks_view(request):
    """GET /api/lti/jwks.json — the platform's public keys."""
    return JsonResponse(services.platform_jwks())


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def oidc_state_view(request):
    """POST /api/lti/oidc/state/ {deployment_id, deep_linking} — SPA helper.

    Creates an OIDC state for the signed-in user and returns the tool's
    authorization redirect (the SPA opens it in a new window/iframe).
    """
    payload = request.data or {}
    deployment = (
        LtiDeployment.objects.select_related("tool")
        .filter(deployment_id=payload.get("deployment_id") or "")
        .first()
    )
    if deployment is None or not deployment.tool.is_active:
        return Response({"detail": "Deployment not found."}, status=status.HTTP_404_NOT_FOUND)

    deep_linking = (
        bool(payload.get("deep_linking"))
        and bool(deployment.tool.deep_linking_url)
        and _user_can_deep_link(request.user)
    )

    state = Lti_oidc_state.new_token()
    nonce = Lti_oidc_state.new_token(24)
    Lti_oidc_state.objects.create(
        state=state,
        nonce=nonce,
        tool=deployment.tool,
        user=request.user,
        deployment=deployment,
        deep_linking=deep_linking,
    )
    return Response({"state": state, "tool": deployment.tool.name, "deep_linking": deep_linking})


def _user_can_deep_link(user) -> bool:
    return user.role in ("instructor", "institution_admin", "platform_admin")


# ── Deep Linking return ──────────────────────────────────────────────────────


@csrf_exempt
@require_http_methods(["POST"])
def deep_linking_return_view(request, deployment_id: str):
    """Tool → platform Deep Linking content return.

    Accepts application/x-www-form-urlencoded id_token (spec) or JSON for
    testability. Validates the tool's signature and stores returned content.
    """
    deployment = (
        LtiDeployment.objects.select_related("tool").filter(deployment_id=deployment_id).first()
    )
    if deployment is None:
        return JsonResponse({"error": "not_found"}, status=404)
    tool = deployment.tool

    content_type = request.content_type or ""
    if "json" in content_type:
        try:
            payload = json.loads(request.body or b"{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "invalid_request"}, status=400)
        id_token = payload.get("id_token") or ""
        oidc_state = Lti_oidc_state.objects.filter(state=payload.get("state") or "").first()
    else:
        from urllib.parse import parse_qs

        form = parse_qs(request.body.decode("utf-8", "replace"))
        id_token = (form.get("id_token") or [""])[0]
        state_value = (form.get("state") or [""])[0]
        oidc_state = Lti_oidc_state.objects.filter(state=state_value).first()

    if not id_token:
        return JsonResponse(
            {"error": "invalid_request", "detail": "id_token required."}, status=400
        )
    # Per the LTI spec the tool signs a FRESH message for the return, so the
    # launch state may already be consumed. When a live state row is present
    # we additionally bind deployment + nonce; otherwise the trust anchors
    # are the tool's signature, its registered client_id, and the
    # unguessable per-deployment return URL.
    if oidc_state is not None and oidc_state.deployment_id != deployment.id:
        return JsonResponse(
            {"error": "invalid_state", "detail": "State belongs to a different deployment."},
            status=400,
        )

    try:
        claims = services.validate_tool_message(tool, id_token)
    except Exception as exc:
        logger.warning("Deep Linking token rejected: %s", exc)
        return JsonResponse(
            {"error": "invalid_token", "detail": "Content message validation failed."}, status=400
        )

    if oidc_state is not None and not oidc_state.is_expired():
        if claims.get("nonce") != oidc_state.nonce:
            return JsonResponse({"error": "invalid_token", "detail": "Nonce mismatch."}, status=400)

    dl_claim = "https://purl.imsglobal.org/spec/lti-dl/claim/content_items"
    items = claims.get(dl_claim) or []
    if claims.get("https://purl.imsglobal.org/spec/lti-dl/claim/msg_type") not in (
        "LtiDeepLinkingResponse",
        None,
    ):
        return JsonResponse(
            {"error": "invalid_request", "detail": "Wrong message type."}, status=400
        )

    created = []
    for item in items[:50]:
        link = LtiResourceLink.objects.create(
            deployment=deployment,
            content_type=item.get("type", "ltiResourceLink"),
            title=(item.get("title") or item.get("text") or "")[:255],
            url=item.get("url") or (item.get("custom") or {}).get("url", ""),
            html=item.get("html") or "",
            tool_resource_id=item.get("custom", {}).get("resource_id", ""),
        )
        created.append({"id": link.id, "title": link.title, "type": link.content_type})

    if oidc_state is not None:
        oidc_state.delete()  # consume when still live
    return JsonResponse({"detail": f"Stored {len(created)} content item(s).", "items": created})


# ── OAuth2 token endpoint (client_credentials + private_key_jwt) ────────────


@csrf_exempt
@require_http_methods(["POST"])
def token_view(request):
    """POST /api/lti/token/ — OAuth2 client_credentials with private_key_jwt.

    Form fields: grant_type=client_credentials, client_assertion_type=
    urn:ietf:params:oauth:client-assertion-type:jwt-bearer, client_assertion,
    scope (space separated).
    """

    if "json" in (request.content_type or ""):
        try:
            form = {k: str(v) for k, v in (json.loads(request.body or b"{}")).items()}
        except json.JSONDecodeError:
            return _token_error("invalid_request")
    else:
        # request.POST covers both application/x-www-form-urlencoded (the
        # spec default) and multipart/form-data.
        form = {k: v for k, v in request.POST.items()}

    if form.get("grant_type") != "client_credentials":
        return _token_error("unsupported_grant_type")
    assertion_type = form.get("client_assertion_type", "")
    if assertion_type != "urn:ietf:params:oauth:client-assertion-type:jwt-bearer":
        return _token_error("invalid_request", "client_assertion_type must be jwt-bearer")
    assertion = form.get("client_assertion") or ""
    if not assertion:
        return _token_error("invalid_request", "client_assertion required")

    unverified = jwt.decode(assertion, options={"verify_signature": False})
    tool = LtiTool.objects.filter(client_id=unverified.get("iss") or "", is_active=True).first()
    if tool is None:
        return _token_error("invalid_client")

    # Validate the tool's client assertion: signed by the tool, aud = our
    # token endpoint, exp valid.
    try:
        key = services.get_tool_public_key(tool)
        jwt.decode(
            assertion,
            key,
            algorithms=["RS256", "RS384", "RS512"],
            audience=request.build_absolute_uri("/api/lti/token/"),
            options={"require": ["exp", "iat", "iss", "sub", "aud", "jti"]},
            leeway=30,
        )
    except Exception as exc:
        logger.info("LTI client assertion rejected for %s: %s", tool.client_id, exc)
        return _token_error("invalid_client")

    requested = (form.get("scope") or "").split()
    try:
        access_token = services.grant_service_token(tool, requested)
    except ValueError:
        return _token_error("invalid_scope")

    return JsonResponse(
        {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": " ".join(requested),
        }
    )


def _token_error(code: str, description: str = ""):
    body = {"error": code}
    if description:
        body["error_description"] = description
    return JsonResponse(body, status=400)


def _require_service_auth(request, needed_scope_prefix: str):
    """Bearer-token guard for AGS/NRPS. Returns (tool, None) or (None, response)."""
    auth = request.headers.get("Authorization", "")
    token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
    if not token:
        return None, JsonResponse(
            {"error": "invalid_request", "error_description": "Bearer token required."}, status=401
        )
    scopes = services.service_token_scopes(token)
    if scopes is None:
        return None, JsonResponse({"error": "invalid_token"}, status=401)
    if not any(s.startswith(needed_scope_prefix) for s in scopes):
        return None, JsonResponse({"error": "insufficient_scope"}, status=403)
    tool_id = services.service_token_tool_id(token)
    tool = LtiTool.objects.filter(id=tool_id, is_active=True).first()
    if tool is None:
        return None, JsonResponse({"error": "invalid_token"}, status=401)
    return tool, None


@csrf_exempt
@require_http_methods(["GET", "POST"])
def ags_lineitems_view(request, deployment_id: str):
    """AGS: list/create lineitems for a deployment (tool service call)."""
    tool, error = _require_service_auth(request, "https://purl.imsglobal.org/spec/lti-ags")
    if error:
        return error
    deployment = (
        LtiDeployment.objects.filter(deployment_id=deployment_id, tool=tool)
        .select_related("course_offering")
        .first()
    )
    if deployment is None:
        return JsonResponse({"error": "not_found"}, status=404)

    from .models import LtiLineItem  # local import to keep model import order tidy

    if request.method == "GET":
        items = LtiLineItem.objects.filter(deployment=deployment)
        base = request.build_absolute_uri(f"/api/lti/ags/lineitems/{deployment_id}/")
        return JsonResponse(
            {
                "lineItems": [
                    {
                        "id": f"{base}{li.id}/",
                        "scoreMaximum": float(li.score_maximum),
                        "label": li.label,
                        "resourceId": li.resource_id,
                        "resourceLinkId": li.resource_link_id,
                        "tag": li.tag,
                    }
                    for li in items
                ]
            }
        )

    # POST create — requires the write scope
    scopes = services.service_token_scopes(
        request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    )
    if "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem" not in scopes:
        return JsonResponse({"error": "insufficient_scope"}, status=403)
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid_request"}, status=400)
    li = LtiLineItem.objects.create(
        deployment=deployment,
        score_maximum=body.get("scoreMaximum", 100),
        label=body.get("label", "")[:255],
        resource_id=str(body.get("resourceId", ""))[:255],
        resource_link_id=str(body.get("resourceLinkId", ""))[:255],
        tag=str(body.get("tag", ""))[:255],
    )
    base = request.build_absolute_uri(f"/api/lti/ags/lineitems/{deployment_id}/")
    return JsonResponse(
        {
            "id": f"{base}{li.id}/",
            "scoreMaximum": float(li.score_maximum),
            "label": li.label,
            "resourceId": li.resource_id,
            "resourceLinkId": li.resource_link_id,
            "tag": li.tag,
        },
        status=201,
    )


@csrf_exempt
@require_http_methods(["POST"])
def ags_scores_view(request, deployment_id: str, lineitem_id: int):
    """AGS: tool posts a score for a user (sub) on a lineitem."""
    tool, error = _require_service_auth(request, "https://purl.imsglobal.org/spec/lti-ags")
    if error:
        return error
    scopes = services.service_token_scopes(
        request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    )
    if "https://purl.imsglobal.org/spec/lti-ags/scope/score" not in scopes:
        return JsonResponse({"error": "insufficient_scope"}, status=403)

    lineitem = LtiLineItem_view_filter(deployment_id, lineitem_id, tool)
    if lineitem is None:
        return JsonResponse({"error": "not_found"}, status=404)

    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid_request"}, status=400)

    from accounts.models.custom_user import CustomUser

    user = CustomUser.objects.filter(id=body.get("userId") or "").first()
    if user is None:
        return JsonResponse({"error": "invalid_request", "detail": "Unknown userId."}, status=400)

    from academic.models.gradebook import ScoreEntry

    component = lineitem.assessment_component
    if component is None:
        return JsonResponse(
            {
                "error": "invalid_request",
                "detail": "Lineitem is not linked to a gradebook component.",
            },
            status=400,
        )
    enrollment = user.enrollments.filter(course_offering=component.course_offering).first()
    if enrollment is None:
        return JsonResponse(
            {"error": "invalid_request", "detail": "User is not enrolled in this offering."},
            status=400,
        )

    score_value = body.get("scoreGiven")
    entry, created = ScoreEntry.objects.get_or_create(
        student=user,
        component=component,
        defaults={
            "earned_score": score_value,
            "status": "graded" if score_value is not None else "pending",
        },
    )
    if not created:
        entry.earned_score = score_value
        entry.status = "graded" if score_value is not None else "pending"
        entry.save(update_fields=["earned_score", "status"])

    AuditLogger().log(
        actor=user,
        action=AuditEventAction.LTI_GRADE_SENT,
        target_type="score_entry",
        target_id=entry.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"tool": tool.name, "score": score_value, "component": component.name},
    )
    return JsonResponse({"detail": "Score recorded."}, status=201)


def LtiLineItem_view_filter(deployment_id: str, lineitem_id: int, tool):
    from .models import LtiLineItem

    return (
        LtiLineItem.objects.select_related("assessment_component", "deployment")
        .filter(id=lineitem_id, deployment__deployment_id=deployment_id, deployment__tool=tool)
        .first()
    )


@csrf_exempt
@require_http_methods(["GET"])
def nrps_membership_view(request, deployment_id: str):
    """NRPS: membership of the launched offering (paged)."""
    tool, error = _require_service_auth(request, "https://purl.imsglobal.org/spec/lti-nrps")
    if error:
        return error
    deployment = (
        LtiDeployment.objects.filter(deployment_id=deployment_id, tool=tool)
        .select_related("course_offering")
        .first()
    )
    if deployment is None:
        return JsonResponse({"error": "not_found"}, status=404)

    offering = deployment.course_offering
    enrollments = (
        offering.enrollments.select_related("student").all()
        if hasattr(offering, "enrollments")
        else []
    )
    members = [
        {
            "status": "Active" if e.status == "active" else "Inactive",
            "role": services.lti_role_for(e.student),
            "name": e.student.get_full_name(),
            "user_id": str(e.student.id),
            "email": e.student.email,
        }
        for e in enrollments
    ]

    return JsonResponse(
        {
            "id": request.build_absolute_uri(f"/api/lti/nrps/membership/{deployment_id}/"),
            "context": {"id": str(offering.id)},
            "members": members,
        }
    )


# ── Tool admin CRUD (authenticated SPA) ──────────────────────────────────────

TOOL_FIELDS = {
    "name",
    "client_id",
    "oidc_initiation_url",
    "launch_url",
    "jwks_url",
    "public_key",
    "deep_linking_url",
    "allow_ags",
    "allow_nrps",
    "is_active",
}


def _tool_payload(tool: LtiTool) -> dict:
    return {
        "id": tool.id,
        "name": tool.name,
        "client_id": tool.client_id,
        "oidc_initiation_url": tool.oidc_initiation_url,
        "launch_url": tool.launch_url,
        "jwks_url": tool.jwks_url,
        "has_public_key": bool(tool.public_key),
        "deep_linking_url": tool.deep_linking_url,
        "allow_ags": tool.allow_ags,
        "allow_nrps": tool.allow_nrps,
        "is_active": tool.is_active,
    }


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def tools_collection_view(request):
    if not has_permission(request.user, Perm.TENANT_MANAGE_USERS):
        return Response(
            {"detail": "You do not have permission to manage LTI tools."},
            status=status.HTTP_403_FORBIDDEN,
        )
    if request.method == "GET":
        return Response([_tool_payload(t) for t in LtiTool.objects.all()])

    data = request.data or {}
    if not (data.get("name") and data.get("launch_url")):
        return Response(
            {"detail": "name and launch_url are required."}, status=status.HTTP_400_BAD_REQUEST
        )
    tool = LtiTool()
    for field in TOOL_FIELDS:
        if field in data:
            setattr(tool, field, data[field])
    tool.save()
    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.LTI_TOOL_CONFIGURED,
        target_type="lti_tool",
        target_id=tool.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"name": tool.name},
    )
    return Response(_tool_payload(tool), status=status.HTTP_201_CREATED)


@api_view(["PUT", "DELETE"])
@permission_classes([IsAuthenticated])
def tool_detail_view(request, tool_id: int):
    if not has_permission(request.user, Perm.TENANT_MANAGE_USERS):
        return Response(
            {"detail": "You do not have permission to manage LTI tools."},
            status=status.HTTP_403_FORBIDDEN,
        )
    tool = LtiTool.objects.filter(id=tool_id).first()
    if tool is None:
        return Response({"detail": "Tool not found."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "DELETE":
        tool.delete()
        return Response({"detail": "Tool deleted."})

    data = request.data or {}
    for field in TOOL_FIELDS:
        if field in data:
            setattr(tool, field, data[field])
    tool.save()
    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.LTI_TOOL_CONFIGURED,
        target_type="lti_tool",
        target_id=tool.id,
        severity=AuditEventSeverity.INFO,
        request=request,
        metadata={"name": tool.name},
    )
    return Response(_tool_payload(tool))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def deployments_list_view(request):
    """GET /api/lti/deployments/?offering=ID — deployments for a course page."""
    offering_id = request.query_params.get("offering") or ""
    qs = LtiDeployment.objects.select_related("tool", "course_offering")
    if offering_id:
        qs = qs.filter(course_offering_id=offering_id)
    return Response(
        [
            {
                "id": d.id,
                "deployment_id": d.deployment_id,
                "tool_id": d.tool_id,
                "tool_name": d.tool.name,
                "launch_url": d.tool.launch_url,
                "deep_linking": bool(d.tool.deep_linking_url) and d.tool.is_active,
                "tool_active": d.tool.is_active,
                "course_offering": d.course_offering_id,
            }
            for d in qs
            if d.tool.is_active
        ]
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def deployments_create_view(request):
    """POST /api/lti/deployments/ {tool_id, course_offering} — place a tool."""
    if not has_permission(request.user, Perm.TENANT_MANAGE_USERS):
        return Response(
            {"detail": "You do not have permission to manage LTI tools."},
            status=status.HTTP_403_FORBIDDEN,
        )
    data = request.data or {}
    tool = LtiTool.objects.filter(id=data.get("tool_id") or 0).first()
    offering = Lti_offering_lookup(data.get("course_offering") or 0)
    if tool is None or offering is None:
        return Response(
            {"detail": "tool_id and course_offering must reference existing rows."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    deployment, created = LtiDeployment.objects.get_or_create(
        tool=tool, course_offering=offering, defaults={"created_by": request.user}
    )
    return Response(
        {
            "id": deployment.id,
            "deployment_id": deployment.deployment_id,
            "tool": tool.name,
            "course_offering": offering.id,
            "created": created,
        },
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


def Lti_offering_lookup(offering_id: int):
    from academic.models.course import CourseOffering

    return CourseOffering.objects.filter(id=offering_id).first()
