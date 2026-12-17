"""
Digest service — build per-user notification digests from unread in-app
notifications (Blackboard-style "daily digest" emails, row #6-adjacent).

Deliberately decoupled from delivery: `build_digest` returns plain data
that the API or a Celery beat task can render and email.
"""

from __future__ import annotations

import logging
from collections import defaultdict

from communications.models import InAppNotification

logger = logging.getLogger(__name__)


def build_digest(user, *, since=None, limit: int = 50) -> dict:
    """
    Summarise a user's unread in-app notifications, grouped by type.

    Returns:
        {
          "user_id": ...,
          "total_unread": int,
          "groups": [{"type": "grade_posted", "label": "Grade Posted",
                      "count": 3, "items": [{title, link_url, created_at}]}],
        }
    """
    qs = InAppNotification.objects.filter(recipient=user, is_read=False)
    if since is not None:
        qs = qs.filter(created_at__gte=since)
    qs = qs.order_by("-created_at")[:limit]

    grouped: dict[str, list[dict]] = defaultdict(list)
    for n in qs:
        grouped[n.notification_type].append(
            {
                "title": n.title,
                "link_url": n.link_url,
                "created_at": n.created_at,
            }
        )

    labels = dict(InAppNotification.NotificationType.choices)
    groups = [
        {
            "type": ntype,
            "label": labels.get(ntype, ntype.replace("_", " ").title()),
            "count": len(items),
            "items": items,
        }
        for ntype, items in grouped.items()
    ]
    groups.sort(key=lambda g: -g["count"])

    return {
        "user_id": user.id,
        "total_unread": sum(g["count"] for g in groups),
        "groups": groups,
    }


def render_digest_text(digest: dict) -> str:
    """Plain-text rendering of a digest (email body / preview)."""
    lines = [f"You have {digest['total_unread']} unread notification(s):", ""]
    for group in digest["groups"]:
        lines.append(f"{group['label']} ({group['count']}):")
        for item in group["items"]:
            lines.append(f"  - {item['title']}")
        lines.append("")
    return "\n".join(lines).strip()
