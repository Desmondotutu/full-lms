"""
Serializers for content delivery (conditional availability rules).
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from academic.models import ContentAvailabilityRule


class AvailabilityRuleSerializer(serializers.ModelSerializer):
    """CRUD serializer for ContentAvailabilityRule (instructor-managed)."""

    class Meta:
        model = ContentAvailabilityRule
        fields = [
            "id",
            "content_item",
            "rule_type",
            "params",
            "description",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def validate(self, attrs):
        params = attrs.get("params") or {}
        rule_type = attrs.get("rule_type")
        content_item = attrs.get("content_item")
        if content_item is not None:
            instance = ContentAvailabilityRule(
                content_item=content_item,
                rule_type=rule_type,
                params=params,
            )
        else:
            instance = ContentAvailabilityRule(
                rule_type=rule_type,
                params=params,
                **{"content_item": self.instance.content_item} if self.instance else {},
            )
        try:
            instance.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs
