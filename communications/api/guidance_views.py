"""In-app guidance API (T-GD-01)."""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from communications.models import InAppGuidance
from core_platform.rbac import Permission, require_perm


class InAppGuidanceSerializer(serializers.ModelSerializer):
    class Meta:
        model = InAppGuidance
        fields = [
            "id",
            "title",
            "kind",
            "content",
            "screen",
            "selector",
            "steps",
            "roles",
            "enabled",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class InAppGuidanceViewSet(viewsets.ModelViewSet):
    queryset = InAppGuidance.objects.all()
    serializer_class = InAppGuidanceSerializer

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=False, methods=["get"], url_path="for-me")
    def for_me(self, request):
        """GET /api/guidance/for-me/?screen=<screen> — guidance for this user."""
        screen = request.query_params.get("screen", "")
        qs = InAppGuidance.objects.filter(enabled=True)
        if screen:
            qs = qs.filter(screen=screen)
        items = [g for g in qs if g.applies_to(request.user)]
        return Response(InAppGuidanceSerializer(items, many=True).data)
