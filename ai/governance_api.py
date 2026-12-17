"""
Sprint 12 API — AI governance: data-handling policy, residency matrix and the
immutable invocation log.

Authority model:

- Reading the policy / provider matrix needs ``ai.providers.manage``
  (institution_admin, platform_admin) — it describes the tenant's own data rules.
- Changing the policy needs the same permission and is audited; the endpoint
  records the previous values so a tightened rule is visible in the trail.
- The invocation log is readable by an AI auditor (``ai.audit.view``) or by
  anyone who can already read the audit log (``audit.view``), and exportable
  only with ``audit.export`` (A16): rows are hash-chained, and ``verify``
  reports the first break so a tampered history cannot pass as clean.
"""

from django.http import HttpResponse
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission, require_any_perm, require_perm

from . import audit as ai_audit
from .hardening import (
    ALL_REGIONS,
    PROVIDER_REGIONS,
    SELF_HOSTED_PROVIDERS,
    DataPolicy,
    RegionRefusal,
    prepare_call,
)
from .models import AIDataPolicy, AIInvocationLog
from .provider_config import MODEL_REGISTRY, PROVIDER_CONFIGS

# ── Serializers ──────────────────────────────────────────────────────────────


class AIDataPolicySerializer(serializers.ModelSerializer):
    institution_name = serializers.CharField(
        source="institution.name",
        read_only=True,
        default=None,
    )
    regions = serializers.ListField(
        child=serializers.ChoiceField(choices=AIDataPolicy.REGION_CHOICES),
        read_only=True,
    )
    region_choices = serializers.SerializerMethodField()

    class Meta:
        model = AIDataPolicy
        fields = [
            "id",
            "institution",
            "institution_name",
            "allowed_regions",
            "regions",
            "self_hosted_only",
            "redact_pii",
            "zero_retention",
            "region_choices",
            "created_at",
            "updated_at",
            "updated_by",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "updated_by"]

    def get_region_choices(self, obj):
        return [{"value": value, "label": label} for value, label in AIDataPolicy.REGION_CHOICES]

    def validate_allowed_regions(self, value):
        known = dict(AIDataPolicy.REGION_CHOICES)
        unknown = [r for r in (value or []) if r not in known]
        if unknown:
            raise serializers.ValidationError(
                f"Unknown region(s): {', '.join(unknown)}. Known regions: {', '.join(known)}."
            )
        return value


class AIInvocationLogSerializer(serializers.ModelSerializer):
    actor_email = serializers.CharField(
        source="actor.email",
        read_only=True,
        default=None,
    )

    class Meta:
        model = AIInvocationLog
        fields = [
            "id",
            "actor",
            "actor_email",
            "institution",
            "feature",
            "provider",
            "model",
            "region",
            "self_hosted",
            "zero_retention",
            "prompt_hash",
            "input_hash",
            "output_hash",
            "redactions",
            "input_tokens",
            "output_tokens",
            "latency_ms",
            "cost",
            "status",
            "provider_request_id",
            "error",
            "entry_hash",
            "previous_hash",
            "created_at",
        ]
        read_only_fields = fields


# ── Data policy ──────────────────────────────────────────────────────────────


class AIDataPolicyView(APIView):
    """GET/PUT /api/ai/data-policy/?institution=<id>

    Without a tenant-wide policy the GET answers the defaults the code
    applies (local + hosted regions allowed, redaction and zero retention
    on) rather than a 404, so the UI always has something to show.
    """

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def get(self, request):
        policy = self._resolve(request)
        if policy is None:
            return Response(
                {
                    "configured": False,
                    "allowed_regions": ["local", "us", "eu"],
                    "regions": ["local", "us", "eu"],
                    "self_hosted_only": False,
                    "redact_pii": True,
                    "zero_retention": True,
                    "region_choices": [
                        {"value": value, "label": label}
                        for value, label in AIDataPolicy.REGION_CHOICES
                    ],
                }
            )
        body = AIDataPolicySerializer(policy).data
        body["configured"] = True
        return Response(body)

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def put(self, request):
        policy = self._resolve(request)
        institution = self._institution(request)
        serializer = AIDataPolicySerializer(
            policy or AIDataPolicy(institution=institution),
            data=request.data,
            partial=policy is not None,
        )
        serializer.is_valid(raise_exception=True)
        before = {
            "allowed_regions": list(policy.allowed_regions) if policy else None,
            "self_hosted_only": policy.self_hosted_only if policy else None,
            "redact_pii": policy.redact_pii if policy else None,
            "zero_retention": policy.zero_retention if policy else None,
        }
        instance = serializer.save(institution=institution, updated_by=request.user)
        AuditLogger().log(
            actor=request.user,
            action="ai.data_policy_updated",
            target_type="ai_data_policy",
            target_id=instance.id,
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={
                "before": before,
                "after": {
                    "allowed_regions": instance.allowed_regions,
                    "self_hosted_only": instance.self_hosted_only,
                    "redact_pii": instance.redact_pii,
                    "zero_retention": instance.zero_retention,
                },
            },
        )
        body = AIDataPolicySerializer(instance).data
        body["configured"] = True
        return Response(body)

    def _institution(self, request):
        raw = request.query_params.get("institution") or request.data.get("institution")
        if not raw:
            return None
        from academic.models.institution import Institution

        institution = Institution.objects.filter(pk=raw).first()
        if institution is None:
            raise serializers.ValidationError({"institution": "Unknown institution."})
        return institution

    def _resolve(self, request):
        return AIDataPolicy.resolve(self._institution(request))


class AIProviderResidencyView(APIView):
    """GET /api/ai/provider-residency/ — which providers this policy allows.

    The residency matrix an auditor asks for, made explicit: for every
    configured provider and registered model, the region it runs in, whether
    it is self-hosted, whether a key is required, and whether the current
    policy would permit the call.
    """

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def get(self, request):
        policy_row = AIDataPolicy.resolve()
        policy = policy_row.as_hardening_policy() if policy_row else DataPolicy()
        providers = []
        for name, config in sorted(PROVIDER_CONFIGS.items()):
            region = PROVIDER_REGIONS.get(name, config.region)
            models = [key for key, info in sorted(MODEL_REGISTRY.items()) if info.provider == name]
            providers.append(
                {
                    "provider": name,
                    "self_hosted": config.self_hosted,
                    "requires_api_key": config.requires_api_key,
                    "configured": bool(config.api_key) or config.self_hosted,
                    "base_url": config.base_url,
                    "default_model": config.default_model,
                    "region": region,
                    "allowed": policy.allows(region),
                    "models": models,
                }
            )
        return Response(
            {
                "policy": {
                    "configured": policy_row is not None,
                    "allowed_regions": list(policy.allowed_regions),
                    "self_hosted_only": policy.self_hosted_only,
                    "redact_pii": policy.redact_pii,
                    "zero_retention": policy.zero_retention,
                },
                "regions": [
                    {"value": value, "label": label} for value, label in AIDataPolicy.REGION_CHOICES
                ],
                "all_regions": list(ALL_REGIONS),
                "self_hosted_providers": list(SELF_HOSTED_PROVIDERS),
                "providers": providers,
            }
        )


class AIPreflightView(APIView):
    """POST /api/ai/preflight/ — run the hardening pipeline on a sample.

    Answers "what would happen if we sent this?" without sending anything:
    the region verdict, the PII that would be redacted, and whether zero
    retention applies. A refused region answers **409** with the same body
    shape the evaluation path uses, so the UI has one thing to render.
    """

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def post(self, request):
        provider = request.data.get("provider", "")
        model = request.data.get("model", "")
        prompt = request.data.get("prompt", "")
        content = request.data.get("content", "")
        if not provider:
            return Response({"detail": "provider is required."}, status=status.HTTP_400_BAD_REQUEST)
        policy_row = AIDataPolicy.resolve()
        policy = policy_row.as_hardening_policy() if policy_row else DataPolicy()
        try:
            prepared = prepare_call(
                provider=provider,
                model=model
                or PROVIDER_CONFIGS.get(provider, None)
                and PROVIDER_CONFIGS[provider].default_model
                or "",
                prompt=prompt,
                input_content=content,
                policy=policy,
            )
        except RegionRefusal as exc:
            return Response(exc.as_dict(), status=status.HTTP_409_CONFLICT)
        body = prepared.as_dict()
        body["prompt_preview"] = prepared.prompt[:500]
        body["content_preview"] = prepared.input_content[:500]
        return Response(body)


# ── Immutable invocation log ─────────────────────────────────────────────────


class AIInvocationLogViewSet(viewsets.ReadOnlyModelViewSet):
    """
    /api/ai/invocations/ — the append-only record of every AI call.

    Read with ``audit.view``; ``report``/``export``/``verify`` need
    ``audit.export`` because they hand the raw history to someone outside
    the platform.
    """

    queryset = AIInvocationLog.objects.select_related("actor", "institution").all()
    serializer_class = AIInvocationLogSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        for field in ("provider", "model", "feature", "status", "region", "actor"):
            value = params.get(field)
            if value:
                qs = qs.filter(**{field: value})
        date_from = params.get("date_from")
        date_to = params.get("date_to")
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)
        if params.get("self_hosted") in ("true", "false"):
            qs = qs.filter(self_hosted=params["self_hosted"] == "true")
        return qs

    @require_any_perm(Permission.AI_AUDIT_VIEW, Permission.AUDIT_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_any_perm(Permission.AI_AUDIT_VIEW, Permission.AUDIT_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @action(detail=False, methods=["get"], url_path="report")
    @require_perm(Permission.AUDIT_EXPORT)
    def report(self, request):
        """GET /api/ai/invocations/report/ — volume, spend, residency, chain."""
        rows = self.filtered_rows(request)
        payload = ai_audit.report(rows)
        payload["generated_at"] = payload["generated_at"].isoformat()
        AuditLogger().log(
            actor=request.user,
            action="ai.invocation_report_exported",
            target_type="ai_invocation_log",
            target_id=None,
            request=request,
            metadata={"rows": payload["total"], "format": "json"},
        )
        return Response(payload)

    @action(detail=False, methods=["get"], url_path="export")
    @require_perm(Permission.AUDIT_EXPORT)
    def export(self, request):
        """GET /api/ai/invocations/export/?as=csv — the auditor's file.

        The parameter is ``as``, not ``format``: DRF reserves ``format`` as a
        content-negotiation override and answers 404 for values it does not
        know, which would mask a bad request as a missing route.
        """
        rows = self.filtered_rows(request)
        if request.query_params.get("as", "csv") != "csv":
            return Response(
                {"detail": "Only the CSV export is supported."}, status=status.HTTP_400_BAD_REQUEST
            )
        body = ai_audit.export_csv(rows)
        AuditLogger().log(
            actor=request.user,
            action="ai.invocation_report_exported",
            target_type="ai_invocation_log",
            target_id=None,
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={"rows": len(list(rows)), "format": "csv"},
        )
        response = HttpResponse(body, content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="ai-invocations.csv"'
        return response

    @action(detail=False, methods=["get"], url_path="verify")
    @require_perm(Permission.AUDIT_EXPORT)
    def verify(self, request):
        """GET /api/ai/invocations/verify/ — is the hash chain intact?"""
        return Response(ai_audit.verify_chain(self.filtered_rows(request)))

    def filtered_rows(self, request):
        """A list (not a queryset) — export and verify need two passes."""
        return list(self.get_queryset().order_by("id"))
