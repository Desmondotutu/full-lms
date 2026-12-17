"""
DRF serializers for course group chat (TG-6.1).
"""

from rest_framework import serializers

from academic.models import ChatChannel, ChatChannelMember, ChatMessage
from accounts.api.serializers import avatar_url_for


class ChatChannelSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source="created_by.get_full_name", read_only=True)
    offering_label = serializers.CharField(source="__str__", read_only=True)
    policy_display = serializers.CharField(source="get_membership_policy_display", read_only=True)
    member_count = serializers.SerializerMethodField()
    message_count = serializers.SerializerMethodField()

    class Meta:
        model = ChatChannel
        fields = [
            "id",
            "offering",
            "name",
            "description",
            "membership_policy",
            "policy_display",
            "offering_label",
            "is_active",
            "created_by",
            "created_by_name",
            "member_count",
            "message_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def get_member_count(self, obj) -> int:
        from academic.services.chat_service import channel_member_ids

        return len(channel_member_ids(obj))

    @staticmethod
    def get_message_count(obj) -> int:
        return obj.messages.filter(is_deleted=False).count()


class ChatChannelMemberSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source="user.get_full_name", read_only=True)
    user_email = serializers.CharField(source="user.email", read_only=True)
    avatar_url = serializers.SerializerMethodField()
    added_by_name = serializers.CharField(
        source="added_by.get_full_name", read_only=True, allow_null=True
    )

    class Meta:
        model = ChatChannelMember
        fields = [
            "id",
            "channel",
            "user",
            "user_name",
            "user_email",
            "avatar_url",
            "added_by",
            "added_by_name",
            "added_at",
        ]
        read_only_fields = ["id", "added_by", "added_at"]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.user)


class ChatMessageSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source="author.get_full_name", read_only=True)
    author_role = serializers.CharField(source="author.role", read_only=True)
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = ChatMessage
        fields = [
            "id",
            "channel",
            "author",
            "author_name",
            "author_role",
            "avatar_url",
            "body",
            "is_pinned",
            "is_deleted",
            "deleted_by",
            "created_at",
        ]
        read_only_fields = ["id", "channel", "author", "is_deleted", "deleted_by", "created_at"]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.author)
