"""Serializers for the collaboration surface (Phase 4 Sprint 19)."""

from __future__ import annotations

from rest_framework import serializers

from collaboration.models import (
    CalendarSubscription,
    Conversation,
    ConversationParticipant,
    NotificationPreference,
    Post,
    PushDevice,
    WikiRevision,
)


class MentionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    token = serializers.CharField()
    user = serializers.IntegerField()
    display_name = serializers.SerializerMethodField()

    def get_display_name(self, obj):
        return obj.user.get_full_name() or obj.user.email


class PostSerializer(serializers.ModelSerializer):
    author_id = serializers.IntegerField(read_only=True)
    author_name = serializers.SerializerMethodField()
    mentions = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = Post
        fields = [
            "id",
            "conversation",
            "author_id",
            "author_name",
            "parent",
            "body",
            "is_deleted",
            "deleted_at",
            "edited_at",
            "created_at",
            "updated_at",
            "mentions",
            "can_delete",
        ]
        read_only_fields = [
            "id",
            "author_id",
            "author_name",
            "is_deleted",
            "deleted_at",
            "edited_at",
            "created_at",
            "updated_at",
            "mentions",
            "can_delete",
        ]

    def get_author_name(self, obj):
        return obj.author.get_full_name() or obj.author.email

    def get_mentions(self, obj):
        return MentionSerializer(obj.mentions.all(), many=True).data

    def get_can_delete(self, obj):
        from collaboration.conversations import can_moderate

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is None:
            return False
        if obj.is_deleted:
            return False
        return obj.author_id == user.id or can_moderate(user, obj.conversation)


class PostCreateSerializer(serializers.Serializer):
    body = serializers.CharField(max_length=20000)
    parent = serializers.IntegerField(required=False, allow_null=True)


class WikiRevisionSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()
    is_current = serializers.SerializerMethodField()

    class Meta:
        model = WikiRevision
        fields = [
            "id",
            "number",
            "title",
            "body",
            "summary",
            "author",
            "author_name",
            "created_at",
            "is_current",
        ]
        read_only_fields = fields

    def get_author_name(self, obj):
        if not obj.author_id:
            return None
        return obj.author.get_full_name() or obj.author.email

    def get_is_current(self, obj):
        conversation = obj.conversation
        return bool(conversation.current_revision_id == obj.pk)


class ParticipantSerializer(serializers.ModelSerializer):
    user = serializers.IntegerField(source="user_id", read_only=True)
    display_name = serializers.SerializerMethodField()

    class Meta:
        model = ConversationParticipant
        fields = ["id", "user", "display_name", "role", "added_at"]
        read_only_fields = ["id", "user", "display_name", "added_at"]

    def get_display_name(self, obj):
        return obj.user.get_full_name() or obj.user.email


class ConversationSerializer(serializers.ModelSerializer):
    author_id = serializers.IntegerField(read_only=True)
    author_name = serializers.SerializerMethodField()
    course_code = serializers.SerializerMethodField()
    shared_offering_ids = serializers.SerializerMethodField()
    post_count = serializers.IntegerField(read_only=True, required=False)
    unread_hint = serializers.SerializerMethodField()
    can_post = serializers.SerializerMethodField()
    can_moderate = serializers.SerializerMethodField()

    class Meta:
        model = Conversation
        fields = [
            "id",
            "kind",
            "title",
            "description",
            "course_offering",
            "tenant_wide",
            "shared_offering_ids",
            "visibility",
            "author_id",
            "author_name",
            "course_code",
            "is_pinned",
            "is_locked",
            "is_archived",
            "current_revision",
            "post_count",
            "unread_hint",
            "can_post",
            "can_moderate",
            "created_at",
            "updated_at",
            "last_activity_at",
        ]
        read_only_fields = [
            "id",
            "kind",
            "author_id",
            "author_name",
            "course_code",
            "is_pinned",
            "is_archived",
            "current_revision",
            "post_count",
            "unread_hint",
            "can_post",
            "can_moderate",
            "created_at",
            "updated_at",
            "last_activity_at",
        ]

    def get_author_name(self, obj):
        if not obj.author_id:
            return None
        return obj.author.get_full_name() or obj.author.email

    def get_course_code(self, obj):
        if not obj.course_offering_id:
            return None
        return obj.course_offering.course.code

    def get_shared_offering_ids(self, obj):
        return sorted(obj.share_rows.values_list("offering_id", flat=True))

    def get_unread_hint(self, obj):
        """Newest activity time — the client decides what counts as unread."""
        return obj.last_activity_at

    def get_can_post(self, obj):
        from collaboration.conversations import can_post

        return can_post(self.context["request"].user, obj)

    def get_can_moderate(self, obj):
        from collaboration.conversations import can_moderate

        return can_moderate(self.context["request"].user, obj)


class ConversationCreateSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Conversation.Kind.choices)
    title = serializers.CharField(max_length=255)
    description = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
    )
    course_offering = serializers.IntegerField(required=False, allow_null=True)
    tenant_wide = serializers.BooleanField(required=False, default=False)
    # Cross-course messaging (§15.1 #4): additional offerings the thread is
    # shared into. Permission (teaching authority in each) is enforced in the
    # engine, not here — the serializer only checks shape.
    shared_offering_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=list,
    )
    visibility = serializers.ChoiceField(
        choices=Conversation.Visibility.choices,
        required=False,
        default=Conversation.Visibility.COURSE,
    )
    participant_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=list,
    )
    # Class Conversations: anchor to a content item.
    content_item_id = serializers.IntegerField(required=False, allow_null=True)


class CalendarSubscriptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CalendarSubscription
        fields = ["id", "source", "is_enabled", "color_override"]
        read_only_fields = ["id"]

    def validate_source(self, value):
        from collaboration.calendar_sources import REGISTRY

        if value not in REGISTRY:
            raise serializers.ValidationError(
                f"Unknown calendar source. Known: {', '.join(sorted(REGISTRY))}."
            )
        return value

    def validate_color_override(self, value):
        if value and not (len(value) == 7 and value.startswith("#")):
            raise serializers.ValidationError("Use #rrggbb or leave blank.")
        return value


class NotificationPreferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationPreference
        fields = [
            "id",
            "category",
            "channel",
            "is_enabled",
            "quiet_start",
            "quiet_end",
        ]
        read_only_fields = ["id"]

    def validate_channel(self, value):
        if value not in NotificationPreference.CHANNELS:
            raise serializers.ValidationError(
                f"channel must be one of {NotificationPreference.CHANNELS}."
            )
        return value


class PushDeviceSerializer(serializers.ModelSerializer):
    class Meta:
        model = PushDevice
        fields = [
            "id",
            "token",
            "platform",
            "app_version",
            "is_active",
            "last_seen_at",
        ]
        read_only_fields = ["id", "is_active", "last_seen_at"]


class UnifiedEventSerializer(serializers.Serializer):
    """Read-only shape for one calendar row."""

    uid = serializers.CharField()
    source = serializers.CharField()
    kind = serializers.CharField()
    title = serializers.CharField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    all_day = serializers.BooleanField()
    location = serializers.CharField(allow_blank=True)
    description = serializers.CharField(allow_blank=True)
    url = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    color = serializers.CharField()
    course_offering_id = serializers.IntegerField(allow_null=True)
    course_code = serializers.CharField(allow_blank=True)
    editable = serializers.BooleanField()
    meta = serializers.DictField()
