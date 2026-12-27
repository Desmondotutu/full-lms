"""
Service layer for course group chat (TG-6.1).

All access decisions funnel through `user_can_read_channel` /
`user_can_post_in_channel` so the ViewSets stay thin and the rules are
unit-testable in isolation.

Membership model:
- Teaching staff of the offering (primary instructor + TeachingAssignments)
  can always read/post/moderate in every channel of the offering.
- `all_students` channels: every actively-enrolled student can read/post.
- `selected_members` channels: only explicit ChatChannelMember rows can
  read/post (staff still included).
"""

from django.core.exceptions import ValidationError
from django.utils import timezone

from core_platform.audit import AuditLogger, AuditEventAction
from core_platform.rbac import Permission, authorize, AuthContext
from academic.models import (
    ChatChannel,
    ChatChannelMember,
    ChatMessage,
    Enrollment,
)


# ---------------------------------------------------------------------------
# Staff / member resolution
# ---------------------------------------------------------------------------

def offering_staff_ids(offering) -> set[int]:
    """IDs of users who teach the offering (primary instructor + TAs)."""
    ids = set()
    if offering.instructor_id:
        ids.add(offering.instructor_id)
    # Imported lazily to avoid a circular import at module load time.
    from academic.models.teaching import TeachingAssignment
    qs = TeachingAssignment.objects.filter(
        offering=offering,
        role__in=["instructor", "ta", "assistant", "examiner"],
    ).values_list("user_id", flat=True)
    ids.update(qs)
    return ids


def is_offering_staff(user, offering) -> bool:
    return bool(user and user.is_authenticated and user.id in offering_staff_ids(offering))


def enrolled_student_ids(offering) -> set[int]:
    """IDs of actively enrolled students in the offering."""
    return set(
        Enrollment.objects.filter(
            course_offering=offering, status="active"
        ).values_list("student_id", flat=True)
    )


def channel_member_ids(channel) -> set[int]:
    """Effective member ids for a channel (staff + policy members)."""
    if getattr(channel, "kind", "channel") == ChatChannel.Kind.DM:
        return set(
            ChatChannelMember.objects.filter(channel=channel)
            .values_list("user_id", flat=True)
        )
    ids = offering_staff_ids(channel.offering)
    if channel.membership_policy == ChatChannel.MembershipPolicy.ALL_STUDENTS:
        ids |= enrolled_student_ids(channel.offering)
    else:
        ids |= set(
            ChatChannelMember.objects.filter(channel=channel)
            .values_list("user_id", flat=True)
        )
    return ids


# ---------------------------------------------------------------------------
# Permission checks
# ---------------------------------------------------------------------------

def user_can_read_channel(user, channel) -> bool:
    if not user or not user.is_authenticated or not channel.is_active:
        return False
    if getattr(channel, "kind", "channel") == ChatChannel.Kind.DM:
        # DMs are private to their two explicit members — offering staff
        # do not get blanket access.
        return ChatChannelMember.objects.filter(channel=channel, user=user).exists()
    if user.id in offering_staff_ids(channel.offering):
        return True
    if channel.membership_policy == ChatChannel.MembershipPolicy.ALL_STUDENTS:
        return user.id in enrolled_student_ids(channel.offering)
    return ChatChannelMember.objects.filter(channel=channel, user=user).exists()


def user_can_post_in_channel(user, channel) -> bool:
    """Same rule as read — read implies post in course group chat."""
    return user_can_read_channel(user, channel)


def user_can_moderate(user, channel) -> bool:
    """Delete/pin any message: teaching staff of the offering, or tenant admin."""
    if not user or not user.is_authenticated:
        return False
    if getattr(channel, "kind", "channel") == ChatChannel.Kind.DM:
        return False
    if user.role in ("institution_admin", "platform_admin"):
        return True
    return is_offering_staff(user, channel.offering)


def visible_channel_ids(user) -> set[int]:
    """All channel ids `user` can see across the whole tenant."""
    from academic.models.teaching import TeachingAssignment
    if not user or not user.is_authenticated:
        return set()
    ids: set[int] = set()
    # Tenant admins see every channel in the tenant.
    if user.role in ("institution_admin", "platform_admin"):
        ids |= set(
            ChatChannel.objects.filter(is_active=True)
            .exclude(kind=ChatChannel.Kind.DM)
            .values_list("id", flat=True)
        )
    # Staff of offerings → all channels of those offerings
    staff_offerings = set(TeachingAssignment.objects.filter(
        user=user, role__in=["instructor", "ta", "assistant", "examiner"],
    ).values_list("offering_id", flat=True))
    if user.courses_taught.exists():
        staff_offerings |= set(
            user.courses_taught.values_list("id", flat=True)
        )
    if staff_offerings:
        ids |= set(
            ChatChannel.objects.filter(
                offering_id__in=staff_offerings, is_active=True,
            ).exclude(kind=ChatChannel.Kind.DM).values_list("id", flat=True)
        )
    # Enrolled student → all_students channels of those offerings
    enrolled_offerings = set(
        Enrollment.objects.filter(student=user, status="active")
        .values_list("course_offering_id", flat=True)
    )
    if enrolled_offerings:
        ids |= set(
            ChatChannel.objects.filter(
                offering_id__in=enrolled_offerings,
                is_active=True,
                membership_policy=ChatChannel.MembershipPolicy.ALL_STUDENTS,
            ).values_list("id", flat=True)
        )
    # Explicit memberships
    ids |= set(
        ChatChannelMember.objects.filter(user=user, channel__is_active=True)
        .values_list("channel_id", flat=True)
    )
    return ids


def open_dm(*, offering, user, other_user_id):
    """Get or create the private 1:1 DM channel between two offering
    participants (enrolled student and/or teaching staff)."""
    from django.contrib.auth import get_user_model

    if other_user_id == user.id:
        raise ValidationError("You cannot message yourself.")
    participants = offering_staff_ids(offering) | enrolled_student_ids(offering)
    if user.id not in participants:
        raise ValidationError("You are not a participant in this offering.")
    if other_user_id not in participants:
        raise ValidationError("That user is not a participant in this offering.")
    other = get_user_model().objects.get(pk=other_user_id)
    lo, hi = sorted([user.id, other.id])
    channel, _created = ChatChannel.objects.get_or_create(
        offering=offering,
        name=f"dm-{lo}-{hi}",
        defaults={
            "kind": ChatChannel.Kind.DM,
            "membership_policy": ChatChannel.MembershipPolicy.SELECTED_MEMBERS,
            "description": "Direct message",
            "created_by": user,
        },
    )
    if channel.kind != ChatChannel.Kind.DM:
        channel.kind = ChatChannel.Kind.DM
        channel.membership_policy = ChatChannel.MembershipPolicy.SELECTED_MEMBERS
        channel.save(update_fields=["kind", "membership_policy"])
    for uid in (user.id, other.id):
        ChatChannelMember.objects.get_or_create(
            channel=channel, user_id=uid, defaults={"added_by": user},
        )
    return channel


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def send_message(*, channel, author, body) -> ChatMessage:
    """Validate + persist a chat message."""
    if not user_can_post_in_channel(author, channel):
        raise ValidationError("You do not have access to this channel.")
    body = (body or "").strip()
    if not body:
        raise ValidationError("Message body must not be empty.")
    if len(body) > 4000:
        raise ValidationError("Message body exceeds 4000 characters.")
    msg = ChatMessage.objects.create(channel=channel, author=author, body=body)
    _audit(
        actor=author,
        action="chat.message_posted",
        target_type="chat_message",
        target_id=msg.id,
        metadata={"channel_id": channel.id, "offering_id": channel.offering_id},
    )
    return msg


def delete_message(*, message: ChatMessage, actor) -> ChatMessage:
    """Soft-delete a message (author, staff, or tenant admin)."""
    is_author = message.author_id == actor.id
    if not (is_author or user_can_moderate(actor, message.channel)):
        raise ValidationError(
            "Only the author or course staff can delete this message."
        )
    message.is_deleted = True
    message.deleted_by = actor
    message.deleted_at = timezone.now()
    message.save(update_fields=["is_deleted", "deleted_by", "deleted_at"])
    _audit(
        actor=actor,
        action="chat.message_deleted",
        target_type="chat_message",
        target_id=message.id,
        metadata={"channel_id": message.channel_id},
    )
    return message


def set_pinned(*, message: ChatMessage, actor, pinned: bool) -> ChatMessage:
    """Pin/unpin a message (staff or tenant admin only)."""
    if not user_can_moderate(actor, message.channel):
        raise ValidationError("Only course staff can pin messages.")
    message.is_pinned = pinned
    message.save(update_fields=["is_pinned"])
    _audit(
        actor=actor,
        action="chat.message_pinned" if pinned else "chat.message_unpinned",
        target_type="chat_message",
        target_id=message.id,
        metadata={"channel_id": message.channel_id},
    )
    return message


def set_members(*, channel, user_ids, actor) -> list[ChatChannelMember]:
    """Replace explicit membership for a `selected_members` channel."""
    if not user_can_moderate(actor, channel):
        raise ValidationError("Only course staff can manage channel members.")
    if channel.membership_policy != ChatChannel.MembershipPolicy.SELECTED_MEMBERS:
        raise ValidationError(
            "Membership can only be managed on selected_members channels."
        )
    ChatChannelMember.objects.filter(channel=channel).exclude(
        user_id__in=user_ids
    ).delete()
    created = []
    for uid in user_ids:
        obj, was_created = ChatChannelMember.objects.get_or_create(
            channel=channel,
            user_id=uid,
            defaults={"added_by": actor},
        )
        if was_created:
            created.append(obj)
    _audit(
        actor=actor,
        action="chat.channel_members_updated",
        target_type="chat_channel",
        target_id=channel.id,
        metadata={"member_ids": sorted(user_ids)},
    )
    return created


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

def _audit(*, actor, action, target_type, target_id, metadata=None):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:
        # Audit failures must never block chat usage.
        pass
