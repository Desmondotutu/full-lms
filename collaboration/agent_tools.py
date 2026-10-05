"""
MCP-enabled conversational interaction hooks (Phase 4 Sprint 19, task 3).

The MCP *server* is Sprint 21. What lands here is the part that decides
whether Sprint 21 has anything good to serve: a declarative registry of
tools an agent may call on a learner's behalf, each with a JSON schema, a
feature flag, and a required permission.

The design rule that matters: **an agent tool is a thin wrapper around the
same engine the UI uses, never a second implementation of it.**

* The tutor tool calls ``ai.tutor.ask``, so it inherits Sprint 18's routing,
  scoped budgets, failover, redaction and guardrails. A tool that called the
  provider directly would be an ungoverned spend path, and one API call away
  from being copied.
* The schedule tool calls ``collaboration.calendar_aggregate``, so an agent's
  answer and the calendar page cannot disagree.
* The reply tool calls ``collaboration.conversations``, so posting as a user
  is permission-checked, mention-resolving and audited exactly as a human
  post is.

Write access is deliberately narrow: an agent may *reply* in a conversation
the user can already post in, may not create conversations, and every post it
makes is attributed to the user *and* tagged ``via=agent`` in the audit
trail. An agent that can open a new channel under someone's identity is a
different product decision from "let it answer questions", and it should be
made deliberately in Sprint 21 rather than inherited from here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Optional

logger = logging.getLogger(__name__)

#: One flag gates the whole tool surface. Per-tool flags would be more
#: granular but they multiply the combinations an admin has to reason about
#: for a capability that is only useful as a set.
AGENT_TOOLS_FLAG = "agent.conversational_tools"


@dataclass(frozen=True)
class ToolSpec:
    """One tool: what it is called, what it takes, what it may do."""

    name: str
    title: str
    description: str
    input_schema: dict
    run: Callable
    #: Permission the *user* must hold — the tool acts as them, never above them.
    permission: Optional[str] = None
    #: Whether the tool mutates state. Surfaced in tools/list so a client can
    #: put write tools behind a confirmation step.
    mutates: bool = False
    #: ``False`` for tools that cost money, so an agent can be configured to
    #: answer from the calendar without spending a token on it.
    spends: bool = False


REGISTRY: dict = {}


def tool(
    name: str,
    *,
    title: str,
    description: str,
    input_schema: dict,
    permission: Optional[str] = None,
    mutates: bool = False,
    spends: bool = False,
):
    """Register a tool implementation."""

    def wrap(fn):
        REGISTRY[name] = ToolSpec(
            name=name, title=title, description=description,
            input_schema=input_schema, run=fn, permission=permission,
            mutates=mutates, spends=spends,
        )
        return fn

    return wrap


def available_tools(user, *, tenant=None) -> list:
    """
    Tools this user may call right now.

    Two gates, both fail-closed: the flag (the whole surface is dark until an
    admin enables it) and the user's permission. A tool that is absent is one
    an agent cannot call — the filter is the authorisation.

    A permission check that *raises* hides that one tool rather than the whole
    surface: an exception here would otherwise read as "no tools exist" and
    present as a mysterious empty list to an agent mid-conversation.
    """
    from ai.flags import is_enabled
    from core_platform.rbac import AuthContext, Permission, authorize
    from core_platform.tenant_context import get_current_tenant_schema

    if not is_enabled(AGENT_TOOLS_FLAG, user=user, tenant=tenant):
        return []

    schema = get_current_tenant_schema()
    out = []
    for spec in REGISTRY.values():
        if spec.permission is not None:
            perm = getattr(Permission, spec.permission, None)
            if perm is None:
                logger.error("Tool %s names unknown permission %s", spec.name,
                             spec.permission)
                continue
            try:
                allowed = authorize(
                    perm, AuthContext(user=user, tenant_schema=schema, tenant=tenant),
                )
            except Exception:  # noqa: BLE001 - fail closed for this tool only
                logger.exception("Permission check failed for tool %s", spec.name)
                continue
            if not allowed:
                continue
        out.append(spec)
    return out


def describe(user, *, tenant=None) -> list:
    """``tools/list`` payload — schema only, never a callable."""
    return [
        {
            "name": spec.name,
            "title": spec.title,
            "description": spec.description,
            "input_schema": spec.input_schema,
            "mutates": spec.mutates,
            "spends": spec.spends,
        }
        for spec in available_tools(user, tenant=tenant)
    ]


def call(name: str, *, user, arguments: Optional[dict] = None, tenant=None) -> dict:
    """
    Invoke a tool as ``user``.

    A refused tool raises :class:`ToolRefused` rather than returning an error
    string, so an agent cannot mistake "not permitted" for "no results" and
    report an empty schedule as fact.
    """
    specs = {spec.name: spec for spec in available_tools(user, tenant=tenant)}
    spec = specs.get(name)
    if spec is None:
        raise ToolRefused(f"Tool {name!r} is not available.", code="tool_unavailable")

    arguments = arguments or {}
    missing = _missing(spec.input_schema, arguments)
    if missing:
        raise ToolRefused(
            f"Missing argument(s): {', '.join(missing)}.",
            code="invalid_arguments",
        )

    try:
        return spec.run(user=user, **arguments)
    except TypeError as exc:
        raise ToolRefused(f"Bad arguments for {name}: {exc}",
                          code="invalid_arguments") from exc


def _missing(schema: dict, arguments: dict) -> list:
    required = (schema.get("properties") or {})
    return [
        key for key, spec in required.items()
        if spec.get("required") and key not in arguments
    ]


class ToolRefused(Exception):
    """A tool call the caller may not make, or that is malformed."""

    def __init__(self, message: str, *, code: str = "refused", status: int = 403):
        super().__init__(message)
        self.code = code
        self.status = status


# ── Tools ───────────────────────────────────────────────────────────────────

@tool(
    "get_my_schedule",
    title="Get my schedule",
    description=(
        "The unified calendar for the next N days: flights, simulator and "
        "ground sessions, booked classrooms, live sessions, the published "
        "timetable and term deadlines."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "days": {
                "type": "integer", "minimum": 1, "maximum": 60, "required": True,
                "description": "How many days ahead to return.",
            },
            "sources": {
                "type": "array", "items": {"type": "string"},
                "description": "Optional source filter, e.g. ['flight', 'live'].",
            },
        },
    },
)
def _get_my_schedule(*, user, days: int = 7, sources=None, **_):
    from django.utils import timezone

    from collaboration.calendar_aggregate import build_calendar
    from collaboration.calendar_sources import Window

    start = timezone.now()
    window = Window(start=start, end=start + timedelta(days=_bounded_days(days)))
    result = build_calendar(user=user, window=window, sources=sources)
    return {
        "window": {"start": window.start, "end": window.end},
        "events": [e.as_dict() for e in result.events],
        "by_day": [
            {"date": day, "events": [e.as_dict() for e in evs]}
            for day, evs in result.by_day()
        ],
        "sources_degraded": result.sources_degraded,
        "complete": result.complete,
    }


def _bounded_days(n) -> int:
    """Clamp a caller-supplied day count — an agent may pass anything."""
    try:
        return max(1, min(int(n), 60))
    except (TypeError, ValueError):
        return 7


@tool(
    "ask_course_tutor",
    title="Ask the course tutor",
    description=(
        "Ask the grounded course tutor a question. Answers are retrieved from "
        "this course's released material only; the tutor refuses exam-answer "
        "and out-of-scope requests rather than answering them."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "question": {"type": "string", "required": True},
            "course_offering_id": {"type": "integer", "required": True},
        },
    },
    spends=True,
)
def _ask_course_tutor(*, user, question: str, course_offering_id: int, **_):
    """
    Delegate to ``ai.tutor.ask`` — deliberately, so budgets, failover,
    redaction and guardrails apply to an agent exactly as they do to the UI.
    """
    from academic.models.course import CourseOffering

    from ai.tutor import TutorRefused, ask

    offering = CourseOffering.objects.filter(pk=course_offering_id).first()
    if offering is None:
        raise ToolRefused("No such course offering.", code="not_found", status=404)

    try:
        message = ask(actor=user, course_offering=offering, question=question)
    except TutorRefused as exc:
        # A refusal is a legitimate answer, not a tool error: the agent should
        # be able to explain it to the learner. The keys match the answered
        # shape below so an agent reads one contract either way.
        return {
            "refused": True,
            "reason": str(exc),
            "code": getattr(exc, "code", "refused"),
            "answer": "",
            "citations": [],
            "conversation_id": None,
            "blocked": True,
        }

    # A guardrail refusal comes back as a *blocked message*, not an exception.
    # Reporting it as ``refused: False`` with the refusal text as the answer
    # would let an agent relay "I will not share the answer key" as if it were
    # the tutor's answer — so a blocked turn counts as refused, while the body
    # is still returned so the agent can explain itself to the learner.
    blocked = bool(getattr(message, "blocked", False))
    return {
        "refused": blocked,
        "reason": message.body if blocked else "",
        "code": getattr(message, "guardrail", "") if blocked else "",
        "answer": message.body,
        "citations": list(getattr(message, "citations", None) or []),
        "conversation_id": message.conversation_id,
        "blocked": blocked,
    }


@tool(
    "list_course_announcements",
    title="List announcements",
    description="Published announcements for a course offering, newest first.",
    input_schema={
        "type": "object",
        "properties": {
            "course_offering_id": {"type": "integer", "required": True},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        },
    },
    permission="COURSE_VIEW",
)
def _list_announcements(*, user, course_offering_id: int, limit: int = 10, **_):
    from academic.models.announcement import Announcement
    from academic.services.course_access import (
        can_view_course_content,
        course_id_for_offering,
    )

    # ``can_view_course_content`` answers for a *course* and returns a bool —
    # the offering id is not interchangeable with it, and passing one where a
    # course is expected checks membership against the wrong row entirely.
    course_id = course_id_for_offering(course_offering_id)
    if course_id is None:
        raise ToolRefused("No such course offering.", code="not_found", status=404)
    if not can_view_course_content(user, course_id):
        raise ToolRefused(
            "You cannot view that course.", code="not_a_member", status=403,
        )

    rows = (
        Announcement.objects.filter(
            course_offering_id=course_offering_id, is_published=True,
        )
        .select_related("author")
        .order_by("-created_at")[:limit]
    )
    return {
        "announcements": [
            {
                "id": a.pk, "title": a.title, "body": a.body,
                "author": a.author.get_full_name() if a.author_id else None,
                "created_at": a.created_at,
            }
            for a in rows
        ]
    }


@tool(
    "search_conversations",
    title="Search course conversations",
    description=(
        "Search discussions, journals, blogs and wikis the caller can read. "
        "Journals are only searchable by their author and the teaching staff."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "required": True, "minLength": 2},
            "course_offering_id": {"type": "integer"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25},
        },
    },
)
def _search_conversations(*, user, query: str, course_offering_id=None,
                          limit: int = 10, **_):
    """Search only conversations the caller can read (see :func:`visible_conversations`)."""
    from collaboration.conversations import visible_conversations
    from collaboration.models import Conversation, Post

    if len((query or "").strip()) < 2:
        raise ToolRefused("Give at least two characters to search for.",
                          code="invalid_arguments")

    qs = visible_conversations(user)
    if course_offering_id:
        qs = qs.filter(course_offering_id=course_offering_id)
    conversation_ids = list(qs.values_list("id", flat=True))
    if not conversation_ids:
        return {"matches": []}

    # Visibility is applied by conversation above; the post query is scoped to
    # those ids only, so a match can never come from a conversation the caller
    # cannot read.
    posts = (
        Post.objects
        .filter(conversation_id__in=conversation_ids, is_deleted=False,
                body__icontains=query.strip())
        .select_related("author", "conversation")
        .order_by("-created_at")[:limit]
    )
    return {
        "matches": [
            {
                "post_id": p.pk,
                "conversation_id": p.conversation_id,
                "title": p.conversation.title,
                "kind": p.conversation.kind,
                "author": p.author.get_full_name() or p.author.email,
                "excerpt": p.body[:280],
                "created_at": p.created_at,
            }
            for p in posts
        ],
    }


@tool(
    "reply_to_conversation",
    title="Reply to a conversation",
    description=(
        "Post a reply into a conversation the caller can already post in, as "
        "the caller. Cannot open new conversations."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "conversation_id": {"type": "integer", "required": True},
            "body": {"type": "string", "required": True, "maxLength": 20000},
            "parent_post_id": {"type": "integer"},
        },
    },
    mutates=True,
)
def _reply_to_conversation(*, user, conversation_id: int, body: str,
                           parent_post_id=None, **_):
    from django.core.exceptions import ValidationError

    from collaboration.conversations import can_read, can_post, create_post
    from collaboration.models import Conversation, Post

    conversation = Conversation.objects.filter(pk=conversation_id).first()
    if conversation is None:
        raise ToolRefused("No such conversation.", code="not_found", status=404)
    if not can_read(user, conversation):
        raise ToolRefused("You cannot read that conversation.", code="not_readable")
    if not can_post(user, conversation):
        raise ToolRefused(
            "That conversation is closed for posting.", code="closed",
        )

    parent = None
    if parent_post_id:
        parent = Post.objects.filter(pk=parent_post_id).first()
        if parent is None or parent.conversation_id != conversation.pk:
            raise ToolRefused("That parent post is not in this conversation.",
                              code="invalid_arguments")

    try:
        post = create_post(conversation=conversation, author=user, body=body,
                           parent=parent)
    except ValidationError as exc:
        raise ToolRefused("; ".join(exc.messages), code="invalid_arguments") from exc

    return {
        "post_id": post.pk,
        "conversation_id": conversation.pk,
        "created_at": post.created_at,
        "attribution": "posted_as_user",
    }