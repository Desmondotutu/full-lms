"""
Course group chat models (TG-6.1).

Instructors configure chat channels per CourseOffering. Two membership
policies are supported:

- all_students: every actively-enrolled student of the offering can read and
  post, plus the offering's teaching staff (instructor + teaching assistants).
- selected_members: only explicitly added members (see ChatChannelMember) can
  read and post. Non-members do not see the channel at all.

Messages are soft-deleted for moderation (instructors/TAs may delete any
message; authors may delete their own), keeping an audit trail in place.
"""

from django.conf import settings
from django.db import models


class ChatChannel(models.Model):
    """An instructor-configured chat channel scoped to a course offering."""

    class Kind(models.TextChoices):
        CHANNEL = "channel", "Channel"
        DM = "dm", "Direct Message"

    kind = models.CharField(
        max_length=20, choices=Kind.choices, default=Kind.CHANNEL, db_index=True,
    )

    class MembershipPolicy(models.TextChoices):
        ALL_STUDENTS = "all_students", "All Students"
        SELECTED_MEMBERS = "selected_members", "Selected Members"

    offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="chat_channels",
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    membership_policy = models.CharField(
        max_length=30,
        choices=MembershipPolicy.choices,
        default=MembershipPolicy.ALL_STUDENTS,
    )
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="chat_channels_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "chat_channels"
        ordering = ["offering_id", "name"]
        unique_together = [("offering", "name")]

    def __str__(self):
        return f"{self.offering} — #{self.name}"


class ChatChannelMember(models.Model):
    """Explicit membership row for `selected_members` channels."""

    channel = models.ForeignKey(
        ChatChannel,
        on_delete=models.CASCADE,
        related_name="members",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chat_memberships",
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="chat_members_added",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "chat_channel_members"
        ordering = ["added_at"]
        unique_together = [("channel", "user")]

    def __str__(self):
        return f"{self.user} @ {self.channel}"


class ChatMessage(models.Model):
    """A chat message. Soft-deleted for moderation instead of being removed."""

    channel = models.ForeignKey(
        ChatChannel,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chat_messages",
    )
    body = models.TextField(
        max_length=4000,
        help_text="Plain-text message body (max 4000 chars).",
    )
    is_pinned = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="chat_messages_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "chat_messages"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["channel", "id"]),
            models.Index(fields=["channel", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.author} @ {self.channel}: {self.body[:40]}"
