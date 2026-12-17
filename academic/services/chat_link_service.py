"""
Chat auto-linking — every content item of type "activity" gets a
dedicated chat channel for discussion (Blackboard Ultra
conversation-per-activity parity; roadmap "per-item auto-linked chat
channels").
"""

from __future__ import annotations

import logging

from academic.models.chat import ChatChannel
from academic.models.course import ContentItem

logger = logging.getLogger(__name__)

LINKED_CHANNEL_PREFIX = "Discussion:"


def linked_channel_name(item: ContentItem) -> str:
    return f"{LINKED_CHANNEL_PREFIX} {item.title}"[:100]


def ensure_item_channel(item: ContentItem, *, actor=None) -> ChatChannel:
    """
    Create (or find) the chat channel auto-linked to a content item.

    Called on creation of "activity" items; membership follows the
    offering's default policy (all students), moderation by course staff.
    """
    if item.content_type != "activity":
        raise ValueError("Only 'activity' items are auto-linked to chat channels.")

    offering_ids = _offering_ids_for_item(item)
    existing = ChatChannel.objects.filter(
        name=linked_channel_name(item),
        offering_id__in=offering_ids,
    ).first()
    if existing:
        return existing

    offering_id = offering_ids[0]
    return ChatChannel.objects.create(
        offering_id=offering_id,
        name=linked_channel_name(item),
        description=f"Discussion for content item “{item.title}”.",
        membership_policy=ChatChannel.MembershipPolicy.ALL_STUDENTS,
        created_by=actor,
    )


def find_item_channel(item: ContentItem):
    """The channel linked to this item, if any (searches all offerings)."""
    offering_ids = _offering_ids_for_item(item)
    if not offering_ids:
        return None
    return ChatChannel.objects.filter(
        name=linked_channel_name(item),
        offering_id__in=offering_ids,
    ).first()


def _offering_ids_for_item(item: ContentItem) -> list[int]:
    return list(item.module.course.offerings.order_by("id").values_list("id", flat=True))
