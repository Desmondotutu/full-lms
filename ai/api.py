"""
Sprint 1 API — AI provider registry + generic feature flags.

Admin → Integrations → AI Providers (Unified Upgrade, Sprint 1 task 6):
 - Provider CRUD with write-only API keys (AES-256-GCM at rest, fingerprint
   out; the plaintext is never returned by any endpoint).
 - Enable/disable toggle + masked "check" endpoint.

Admin → feature flags (Sprint 1 task 4):
 - Generic FeatureFlag CRUD driving ai.flags resolution for dark deploys.

Both viewsets are permission-gated through the canonical RBAC engine
(ai.providers.manage / flags.manage — institution_admin + platform_admin only)
and write audit events for every mutation (non-negotiable #6).
"""

from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core_platform.audit import AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission, require_perm

from .flags import flag_decision
from .models import AIProviderCredential, FeatureFlag

# ── Serializers ──────────────────────────────────────────────────────────────


class AIProviderCredentialSerializer(serializers.ModelSerializer):
    """Write-only key handling: 'api_key' in → fingerprint out, never back."""

    api_key = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        style={"input_type": "password"},
        help_text="Set/rotate the provider API key. Never returned after saving.",
    )
    api_key_fingerprint = serializers.CharField(read_only=True)
    key_configured = serializers.BooleanField(read_only=True)

    class Meta:
        model = AIProviderCredential
        fields = [
            "id",
            "provider_type",
            "display_name",
            "base_url",
            "default_model",
            "enabled",
            "api_key",
            "api_key_fingerprint",
            "key_configured",
            "key_set_at",
            "last_checked_at",
            "last_check_ok",
            "last_check_message",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "api_key_fingerprint",
            "key_set_at",
            "last_checked_at",
            "last_check_ok",
            "last_check_message",
        ]

    def validate_provider_type(self, value: str) -> str:
        # provider_type is the natural key: updates must not retype a row.
        if self.instance and self.instance.provider_type != value:
            raise serializers.ValidationError(
                "provider_type is immutable — rotate the key instead."
            )
        return value

    def create(self, validated_data):
        api_key = validated_data.pop("api_key", "")
        instance = AIProviderCredential(**validated_data)
        if api_key:
            instance.set_api_key(api_key, actor=self.context["request"].user)
        instance.save()
        return instance

    def update(self, instance, validated_data):
        api_key = validated_data.pop("api_key", "")
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if api_key:
            instance.set_api_key(api_key, actor=self.context["request"].user)
        instance.save()
        return instance


KEY_RE = r"^[a-z0-9]+([._-][a-z0-9]+)*$"


class FeatureFlagSerializer(serializers.ModelSerializer):
    class Meta:
        model = FeatureFlag
        fields = [
            "id",
            "key",
            "scope",
            "scope_id",
            "enabled",
            "rollout_percentage",
            "roles",
            "description",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def validate_key(self, value: str) -> str:
        # Mirror the model validator so the API answers 400 (not a 500 raised
        # from model.save()) when the key format is wrong.
        import re

        if not re.fullmatch(KEY_RE, value or ""):
            raise serializers.ValidationError(
                "Key must be lowercase letters/digits separated by dots, "
                "underscores, or hyphens — e.g. 'certificates.lifecycle'."
            )
        return value

    def validate(self, attrs):
        scope = attrs.get("scope", getattr(self.instance, "scope", "global"))
        scope_id = attrs.get("scope_id", getattr(self.instance, "scope_id", None))

        if scope in ("tenant", "institution") and not scope_id:
            raise serializers.ValidationError(
                {"scope_id": f"{scope}-scoped flags require a scope_id."}
            )
        if scope == "global":
            attrs["scope_id"] = None

        # Duplicate (key, scope, scope_id) rows would only surface as an
        # IntegrityError/500 later — answer a clear 400 here instead.
        if not self.instance:
            duplicate = FeatureFlag.objects.filter(
                key=attrs.get("key"),
                scope=scope,
                scope_id=scope_id,
            ).exists()
            if duplicate:
                raise serializers.ValidationError(
                    {"key": "A flag with this key and scope already exists."}
                )
        return attrs

    def validate_roles(self, value):
        from accounts.models.custom_user import CustomUser

        valid = {choice for choice, _ in CustomUser.ROLE_CHOICES}
        unknown = set(value or []) - valid
        if unknown:
            raise serializers.ValidationError(
                f"Unknown roles: {sorted(unknown)}. Valid: {sorted(valid)}."
            )
        return value


# ── ViewSets ─────────────────────────────────────────────────────────────────


class AIProviderCredentialViewSet(viewsets.ModelViewSet):
    """
    /api/ai-providers/ — admin registry of AI providers.

    list/retrieve expose fingerprints only; create/update accept a write-only
    ``api_key``; destroy removes the credential row (audited).
    """

    queryset = AIProviderCredential.objects.all()
    serializer_class = AIProviderCredentialSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        AuditLogger().log(
            actor=request.user,
            action="ai.provider_key_set",
            target_type="ai_provider",
            target_id=response.data.get("id"),
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={"provider_type": response.data.get("provider_type")},
        )
        return response

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        response = super().partial_update(request, *args, **kwargs)
        AuditLogger().log(
            actor=request.user,
            action="ai.provider_updated",
            target_type="ai_provider",
            target_id=kwargs.get("pk"),
            request=request,
            metadata={
                "enabled": response.data.get("enabled"),
                "key_rotated": bool(request.data.get("api_key")),
            },
        )
        return response

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    def destroy(self, request, *args, **kwargs):
        response = super().destroy(request, *args, **kwargs)
        AuditLogger().log(
            actor=request.user,
            action="ai.provider_removed",
            target_type="ai_provider",
            target_id=kwargs.get("pk"),
            severity=AuditEventSeverity.WARNING,
            request=request,
        )
        return response

    @require_perm(Permission.AI_PROVIDERS_MANAGE)
    @action(detail=True, methods=["post"], url_path="check")
    def check(self, request, pk=None):
        """POST /api/ai-providers/{id}/check/ — health ping without leaking the key."""
        provider = self.get_object()
        from django.utils import timezone

        provider.last_checked_at = timezone.now()
        if not provider.enabled or not provider.key_configured:
            provider.last_check_ok = False
            provider.last_check_message = "Provider disabled or key not configured."
        else:
            # Phase 1 ships the registry + wiring; a real network ping to the
            # provider lands with Phase 3 (AI operations). This proves the
            # plumbing (enable/disable, key presence, masked health output).
            provider.last_check_ok = True
            provider.last_check_message = "Configured (network check lands in Phase 3)."
        provider.save(update_fields=["last_checked_at", "last_check_ok", "last_check_message"])
        AuditLogger().log(
            actor=request.user,
            action="ai.provider_checked",
            target_type="ai_provider",
            target_id=provider.id,
            request=request,
        )
        return Response({"ok": provider.last_check_ok, "detail": provider.last_check_message})


class FeatureFlagViewSet(viewsets.ModelViewSet):
    """
    /api/feature-flags/ — generic capability flags for dark deploys.

    Mutations are admin-only; every authenticated user may *read* so the SPA
    can render capability availability without a second round trip.
    """

    queryset = FeatureFlag.objects.all()
    serializer_class = FeatureFlagSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    @require_perm(Permission.FEATURE_FLAGS_MANAGE)
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        flag = serializer.save(created_by=request.user)
        AuditLogger().log(
            actor=request.user,
            action="feature_flag.created",
            target_type="feature_flag",
            target_id=flag.id,
            request=request,
            metadata={"key": flag.key, "scope": flag.scope, "enabled": flag.enabled},
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @require_perm(Permission.FEATURE_FLAGS_MANAGE)
    def partial_update(self, request, *args, **kwargs):
        response = super().partial_update(request, *args, **kwargs)
        AuditLogger().log(
            actor=request.user,
            action="feature_flag.updated",
            target_type="feature_flag",
            target_id=kwargs.get("pk"),
            request=request,
            metadata={"payload_keys": sorted(request.data.keys())},
        )
        return response

    @require_perm(Permission.FEATURE_FLAGS_MANAGE)
    def destroy(self, request, *args, **kwargs):
        flag = self.get_object()
        AuditLogger().log(
            actor=request.user,
            action="feature_flag.deleted",
            target_type="feature_flag",
            target_id=flag.id,
            severity=AuditEventSeverity.WARNING,
            request=request,
            metadata={"key": flag.key},
        )
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=["get"], url_path="evaluate")
    def evaluate(self, request):
        """GET /api/feature-flags/evaluate/?key=certificates.lifecycle — explain a decision.

        Evaluates for the current user + tenant (ai.flags.flag_decision),
        returning the decision AND its reason so the SPA (and support) can
        see why a capability is dark for this user.
        """
        key = request.query_params.get("key", "")
        if not key:
            return Response(
                {"detail": "key query parameter is required."}, status=status.HTTP_400_BAD_REQUEST
            )
        decision = flag_decision(
            key,
            user=request.user if request.user.is_authenticated else None,
            tenant=getattr(request, "tenant", None),
        )
        return Response(
            {
                "key": decision.key,
                "enabled": decision.enabled,
                "reason": decision.reason,
                "matched_scope": decision.matched_scope,
                "role_allowed": decision.role_allowed,
                "percentage_bucket": decision.percentage_bucket,
            }
        )
