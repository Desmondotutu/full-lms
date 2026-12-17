from rest_framework import serializers

from communications.models import InAppNotification, TenantFile


class InAppNotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = InAppNotification
        fields = [
            "id",
            "notification_type",
            "title",
            "body",
            "is_read",
            "read_at",
            "link_url",
            "metadata",
            "created_at",
        ]
        read_only_fields = fields


class TenantFileSerializer(serializers.ModelSerializer):
    uploaded_by_name = serializers.SerializerMethodField()
    file_size_display = serializers.SerializerMethodField()

    class Meta:
        model = TenantFile
        fields = [
            "id",
            "uploaded_by",
            "uploaded_by_name",
            "file_key",
            "original_filename",
            "content_type",
            "file_size",
            "file_size_display",
            "upload_purpose",
            "metadata",
            "created_at",
        ]
        read_only_fields = fields

    def get_uploaded_by_name(self, obj) -> str:
        if obj.uploaded_by:
            return f"{obj.uploaded_by.first_name} {obj.uploaded_by.last_name}"
        return "—"

    def get_file_size_display(self, obj) -> str:
        return obj.file_size_display
