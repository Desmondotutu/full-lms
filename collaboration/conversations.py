"""
Conversations — the communications suite engine (Phase 4 Sprint 19, task 2).

Discussions, journals, blogs and wikis differ in *who may read and who may
write*, not in shape, so they share one model and one set of rules. Those
rules live here rather than in the viewset, so they are unit-testable without
HTTP and cannot drift between endpoints (the lesson of
``academic.services.chat_service``, which this module deliberately mirrors in
its staff/membership resolution).

The rules that are not obvious:

**A journal is not a course-wide read.** It is visible to its author and the
offering's teaching staff — nobody else, regardless of enrollment. Every
other kind is course-wide. Getting this wrong is a privacy failure, so it is
enforced in :func:`can_read` and not left to the caller.

**Locking is enforced on write, not just in the UI.** A locked conversation
refuses new posts even through the API; otherwise "lock this thread until the
exam is over" is one API call away from being decorative.

**Wiki history is append-only, including restores.** Restoring revision 3
creates revision 7 with revision 3's content. Rewriting the old row would
make the history a lie about what happened.
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from academic.services.chat_service import offering_staff_ids
from collaboration.calendar_sources import MEMBERSHIP_STATUSES
from collaboration.models import (
    Conversation,
    ConversationOfferingShare,
    ConversationParticipant,
    Mention,
    Post,
    WikiRevision,
)
from core_platform.audit import AuditEventAction, AuditLogger

logger = logging.getLogger(__name__)

#: A reply may nest this deep. Deeper threads are hard to read in the UI and
#: pathological in email notifications.
MAX_REPLY_DEPTH = 2

#: Kinds that may be shared across offerings. A journal is private to its
#: author plus one offering's staff — sharing it would be a privacy failure —
#: and a blog is an authored channel of record for one course.
SHAREABLE_KINDS = (Conversation.Kind.DISCUSSION, Conversation.Kind.WIKI)

#: ``@`` followed by a token that could be an email local part or a name.
MENTION_RE = re.compile(r"@([A-Za-z0-9][A-Za-z0-9._'\-]{1,63})")


# ── Membership ──────────────────────────────────────────────────────────────

def member_ids(offering) -> set:
    """
    Everyone entitled to course-wide content in ``offering``.

    Teaching staff, plus students whose enrolment is in
    :data:`~collaboration.calendar_sources.MEMBERSHIP_STATUSES` — which
    includes ``completed``, because a student who has finished the course
    still reads its discussions. (``chat_service.enrolled_student_ids`` is
    ``active``-only and is therefore not reused here; see that constant.)
    """
    from academic.models.enrollment import Enrollment

    students = Enrollment.objects.filter(
        course_offering=offering, status__in=MEMBERSHIP_STATUSES,
    ).values_list("student_id", flat=True)
    return offering_staff_ids(offering) | set(students)


def is_staff(user, offering) -> bool:
    return bool(user and user.is_authenticated and offering and
                user.id in offering_staff_ids(offering))


def _is_institution_admin(user) -> bool:
    """Does ``user`` hold the institution admin role?

    Formerly ``_is_institution_admin`` — the role slug was renamed from
    ``tenant_admin`` to ``institution_admin`` in the single-app naming
    cleanup; callers are updated accordingly.
    """
    return bool(user and user.is_authenticated and user.role == "institution_admin")


def shared_offering_ids(conversation) -> set:
    """Offerings this conversation is additionally shared into."""
    return set(
        ConversationOfferingShare.objects.filter(conversation=conversation)
        .values_list("offering_id", flat=True)
    )


def _participant_ids(conversation) -> set:
    """Named participants of a ``visibility='participants'`` conversation."""
    return set(
        ConversationParticipant.objects.filter(conversation=conversation)
        .values_list("user_id", flat=True)
    )


def _shared_offerings(conversation) -> list:
    """CourseOffering instances this conversation is shared into."""
    from academic.models.course import CourseOffering

    ids = shared_offering_ids(conversation)
    if not ids:
        return []
    return list(CourseOffering.objects.filter(pk__in=ids))


# ── Access rules ────────────────────────────────────────────────────────────

def can_read(user, conversation) -> bool:
    """
    May ``user`` read this conversation?

    Archived conversations stay readable (an archive is not a delete) but a
    non-staff reader loses them from listings, so the flag is a filter rather
    than a wall.
    """
    if not user or not user.is_authenticated:
        return False
    if conversation.tenant_wide:
        return True
    offering = conversation.course_offering
    if offering is None:
        return _is_institution_admin(user)

    if conversation.kind == Conversation.Kind.JOURNAL:
        # Private to its author plus the teaching staff.
        return user.id == conversation.author_id or is_staff(user, offering)

    if conversation.visibility == Conversation.Visibility.PARTICIPANTS:
        if user.id in _participant_ids(conversation):
            return True
        # Staff of the offering that hosts the thread (or the tenant admin)
        # always reach it — non-participants *students* are who the narrowing
        # hides. Shared-offering staff may read too, but never post (see
        # can_post). This agrees with staff_participant_scope in
        # visible_conversations.
        return (
            is_staff(user, offering)
            or _is_institution_admin(user)
            or any(is_staff(user, off) for off in _shared_offerings(conversation))
        )

    if _is_institution_admin(user):
        return True
    if user.id in member_ids(offering):
        return True    # Cross-course: a member of any *shared* offering reads too.
    return any(
        user.id in member_ids(off)
        for off in _shared_offerings(conversation)
    )


def can_post(user, conversation) -> bool:
    """
    May ``user`` post here?

    Reading implies posting. Two narrowings: a *participants*-scoped
    conversation, where non-participants may read (staff, the author) but not
    post — and that narrowing now also covers cross-course shares, because a
    named-participants thread stays addressed even when shared into another
    course.

    A teaching staff member **can** write in a student's journal, and should:
    writing feedback back into a flight-log reflection is the point of the
    journal. The privacy that matters is other students, and
    :func:`can_read` is what enforces that.
    """
    if not can_read(user, conversation):
        return False
    if conversation.is_locked or conversation.is_archived:
        return False
    if conversation.visibility == Conversation.Visibility.PARTICIPANTS:
        return user.id in _participant_ids(conversation) or is_staff(
            user, conversation.course_offering,
        ) or _is_institution_admin(user)
    return True


def can_moderate(user, conversation) -> bool:
    """
    Delete any post, manage participants, restore a revision.

    This is deliberately *not* granted to the conversation's author: in a
    student-led discussion, author-as-moderator would let the student who
    opened the thread delete what their classmates wrote in it.
    """
    if not user or not user.is_authenticated:
        return False
    if _is_institution_admin(user):
        return True
    if is_staff(user, conversation.course_offering):
        return True
    # Staff of any course the conversation is shared into may moderate it:
    # they invited their cohort into the thread, so they own part of it.
    if any(is_staff(user, off) for off in _shared_offerings(conversation)):
        return True
    return user.id in set(
        ConversationParticipant.objects.filter(
            conversation=conversation, role=ConversationParticipant.Role.MODERATOR,
        ).values_list("user_id", flat=True)
    )


def can_close(user, conversation) -> bool:
    """
    May ``user`` lock or archive this conversation?

    Moderation, plus the author of their own conversation — a student who
    opened a discussion is entitled to close it. This is narrower than
    :func:`can_moderate` on purpose (see there).
    """
    if can_moderate(user, conversation):
        return True
    if conversation.kind == Conversation.Kind.CLASS_CONVERSATION:
        # The thread belongs to the assignment/test, not to whoever
        # happened to open it first (get-or-create may make that a
        # student) — locking it is instructor moderation only.
        return False
    return bool(
        user and user.is_authenticated
        and conversation.author_id == user.id
    )


def can_create(kind: str, user, offering=None, *, tenant_wide: bool = False,
               shared_offering_ids: Optional[list] = None) -> bool:
    """
    May ``user`` open a conversation of this kind?

    - discussion / wiki: any course member (students get group tools too).
    - journal: any course member, but the journal is then their own.
    - blog: teaching staff only — a blog is an authored channel of record.
    - tenant-wide: tenant admins only.
    - cross-course: staff in *every* course included (or a tenant admin) —
      that is the permission model: you may pull a course into a thread only
      when you hold teaching authority in it.
    """
    if not user or not user.is_authenticated:
        return False
    if tenant_wide:
        return _is_institution_admin(user)
    if offering is None:
        return _is_institution_admin(user)
    if shared_offering_ids:
        return kind in SHAREABLE_KINDS and _is_cross_course_creator(
            user, offering, shared_offering_ids,
        )
    if user.id not in member_ids(offering):
        return False
    if kind == Conversation.Kind.BLOG:
        return is_staff(user, offering)
    return True


def _is_cross_course_creator(user, offering, shared_offering_ids: list) -> bool:
    """
    Teaching authority in the home offering *and* every shared one.

    A student can never create a cross-course thread; an instructor of two
    courses can. A tenant admin may create one anywhere, but still needs a
    home offering to share from.
    """
    extra = set(shared_offering_ids or [])
    if offering.pk in extra:
        extra.discard(offering.pk)
    if not extra:
        return False
    if not (_is_institution_admin(user) or is_staff(user, offering)):
        return False
    from academic.models.course import CourseOffering

    for shared in CourseOffering.objects.filter(pk__in=extra):
        if not (_is_institution_admin(user) or is_staff(user, shared)):
            return False
    return True


def visible_conversations(user):
    """
    Queryset of every conversation ``user`` may read, tenant-wide.

    Written as one OR-of-scope query rather than a Python filter so it pages
    and counts correctly: a student with 400 conversations should not load
    every conversation in the tenant to drop 390 of them.
    """
    if not user or not user.is_authenticated:
        return Conversation.objects.none()

    from academic.models.enrollment import Enrollment
    from academic.models.teaching import TeachingAssignment

    staff_offering_ids = set(TeachingAssignment.objects.filter(
        user=user, role__in=["instructor", "ta", "assistant", "examiner"],
    ).values_list("offering_id", flat=True))
    # The offering's primary instructor is staff too (offering_staff_ids
    # includes them, so can_read/can_moderate already grant access) — the
    # listing scope must agree, or an instructor who did not author a
    # thread (e.g. a class conversation a student opened first) gets a
    # 404 when moderating it.
    from academic.models.course import CourseOffering

    staff_offering_ids |= set(CourseOffering.objects.filter(
        instructor=user,
    ).values_list("id", flat=True))
    # MEMBERSHIP_STATUSES, not a literal "active": this must agree with
    # member_ids() above. An earlier "active" here made the index narrower
    # than can_read, so a student who had completed a course passed the
    # per-conversation check and was silently never shown the conversation.
    student_offering_ids = set(Enrollment.objects.filter(
        student=user, status__in=MEMBERSHIP_STATUSES,
    ).values_list("course_offering_id", flat=True))

    member_offering_ids = staff_offering_ids | student_offering_ids

    scope = Q(tenant_wide=True)
    if _is_institution_admin(user):
        return Conversation.objects.filter(is_archived=False).distinct()

    # Journals: only the caller's own, plus the ones in offerings they teach.
    journal_scope = Q(kind=Conversation.Kind.JOURNAL, author_id=user.id) | Q(
        kind=Conversation.Kind.JOURNAL, course_offering_id__in=staff_offering_ids,
    )
    # Course-wide scope covers every *other* kind, but not the two narrowed
    # kinds: a participants-only conversation is addressed, not broadcast, and
    # leaving it in here listed it to every enrolled student in the course.
    narrowed = Q(kind=Conversation.Kind.JOURNAL) | Q(
        visibility=Conversation.Visibility.PARTICIPANTS,
    )
    course_scope = Q(course_offering_id__in=member_offering_ids) & ~narrowed
    # Cross-course shares: a member of a shared offering reads the thread
    # there, and the share is only ever a discussion or a wiki (never a
    # journal, never participants-narrowed), so no extra narrowing applies.
    shared_scope = Q(share_rows__offering_id__in=member_offering_ids)
    participants_scope = Q(participant_rows__user=user)
    own_scope = Q(author_id=user.id)
    staff_participant_scope = Q(course_offering_id__in=staff_offering_ids)

    qs = Conversation.objects.filter(
        scope | journal_scope | course_scope | shared_scope | participants_scope
        | own_scope | staff_participant_scope,
    ).exclude(is_archived=True).distinct()
    return qs


# ── Creation ────────────────────────────────────────────────────────────────

@transaction.atomic
def create_conversation(
    *,
    actor,
    kind: str,
    title: str,
    description: str = "",
    course_offering=None,
    tenant_wide: bool = False,
    visibility: str = Conversation.Visibility.COURSE,
    participant_ids: Optional[list] = None,
    shared_offering_ids: Optional[list] = None,
    content_item=None,
    assignment=None,
    assessment=None,
) -> Conversation:
    """Open a conversation, refusing anything the actor may not create."""
    if kind not in dict(Conversation.Kind.choices):
        raise ValidationError(f"Unknown conversation kind {kind!r}.")
    if tenant_wide and course_offering is not None:
        raise ValidationError("A tenant-wide conversation has no course offering.")
    shared_offering_ids = [pk for pk in (shared_offering_ids or []) if pk]
    if shared_offering_ids and tenant_wide:
        raise ValidationError(
            "A tenant-wide conversation is already visible everywhere."
        )
    if not can_create(kind, actor, course_offering,
                      tenant_wide=tenant_wide,
                      shared_offering_ids=shared_offering_ids):
        raise ValidationError(f"You may not open a {kind} here.")
    if shared_offering_ids:
        if course_offering is None:
            raise ValidationError(
                "A cross-course conversation needs a home course offering."
            )
        if kind not in SHAREABLE_KINDS:
            raise ValidationError(
                "Only discussions and wikis may be shared across courses."
            )

    # Class conversations anchor to exactly one of a content item, an
    # assignment, or a test (assessment), in the same course/offering.
    anchors = [a for a in (content_item, assignment, assessment) if a is not None]
    if kind == Conversation.Kind.CLASS_CONVERSATION:
        if len(anchors) != 1:
            raise ValidationError(
                "A class conversation requires exactly one anchor: "
                "content_item, assignment, or assessment."
            )
        if content_item is not None and course_offering is not None and (
            content_item.module.course_id != course_offering.course_id
        ):
            raise ValidationError(
                "The content item must belong to the conversation's course."
            )
        if assignment is not None:
            if course_offering is not None and (
                assignment.offering_id != course_offering.pk
            ):
                raise ValidationError(
                    "The assignment must belong to the conversation's offering."
                )
            _require_class_conversations_enabled(assignment, blind=assignment.blind_marking)
        if assessment is not None:
            if course_offering is not None and (
                assessment.course_offering_id != course_offering.pk
            ):
                raise ValidationError(
                    "The assessment must belong to the conversation's offering."
                )
            _require_class_conversations_enabled(
                assessment, blind=assessment.anonymous_grading != "none",
            )
    elif anchors:
        raise ValidationError(
            "Only a class conversation may anchor to a content item, "
            "assignment, or assessment."
        )

    conversation = Conversation.objects.create(
        kind=kind,
        title=title[:255],
        description=description,
        course_offering=course_offering,
        tenant_wide=tenant_wide,
        visibility=visibility,
        author=actor,
        content_item=content_item,
        assignment=assignment,
        assessment=assessment,
    )
    for uid in (participant_ids or []):
        ConversationParticipant.objects.create(
            conversation=conversation, user_id=uid, added_by=actor,
        )
    if shared_offering_ids:
        ConversationOfferingShare.objects.bulk_create([
            ConversationOfferingShare(
                conversation=conversation, offering_id=pk, added_by=actor,
            )
            for pk in dict.fromkeys(shared_offering_ids)  # de-duplicated, order kept
        ])

    _audit(
        actor=actor,
        action=AuditEventAction.CONVERSATION_CREATED,
        target_type="conversation",
        target_id=conversation.pk,
        metadata={"kind": kind, "offering": getattr(course_offering, "pk", None),
                  "tenant_wide": tenant_wide,
                  "content_item": getattr(content_item, "pk", None),
                  "assignment": getattr(assignment, "pk", None),
                  "assessment": getattr(assessment, "pk", None),
                  "shared_offerings": sorted(shared_offering_ids)},
    )
    return conversation


def _require_class_conversations_enabled(target, *, blind: bool) -> None:
    """The instructor's toggle gates the thread; blind/anonymous grading
    excludes it outright (Blackboard rule), even if stored data somehow
    has both set."""
    if blind:
        raise ValidationError(
            "Class conversations are not available while anonymous "
            "grading is on."
        )
    if not target.class_conversations_enabled:
        raise ValidationError(
            "Class conversations are not enabled for this "
            f"{target.__class__.__name__.lower()}."
        )


@transaction.atomic
def get_or_create_class_conversation(*, actor, assignment=None, assessment=None):
    """
    The one class-conversation thread for an assignment or a test.

    Returns ``(conversation, created)``. Refuses (ValidationError) when
    the toggle is off, anonymous grading is on, or the actor is neither
    enrolled in nor staff for the offering — the panel is part of the
    assignment/test, so its audience is exactly that offering's members.
    """
    if (assignment is None) == (assessment is None):
        raise ValidationError(
            "Pass exactly one of assignment or assessment."
        )
    target = assignment if assignment is not None else assessment
    offering = assignment.offering if assignment is not None else assessment.course_offering
    if not (
        actor and actor.is_authenticated
        and (_is_institution_admin(actor) or actor.id in member_ids(offering))
    ):
        raise ValidationError(
            "You are not enrolled in this course offering."
        )
    _require_class_conversations_enabled(
        target,
        blind=(assignment.blind_marking if assignment is not None
               else assessment.anonymous_grading != "none"),
    )
    lookup = (
        {"assignment": assignment} if assignment is not None
        else {"assessment": assessment}
    )
    conversation, created = Conversation.objects.get_or_create(
        kind=Conversation.Kind.CLASS_CONVERSATION,
        defaults={
            "title": f"Class conversation: {target.title}"[:255],
            "course_offering": offering,
            "author": actor,
        },
        **lookup,
    )
    if created:
        _audit(
            actor=actor,
            action=AuditEventAction.CONVERSATION_CREATED,
            target_type="conversation",
            target_id=conversation.pk,
            metadata={"kind": Conversation.Kind.CLASS_CONVERSATION,
                      "offering": offering.pk,
                      "assignment": getattr(assignment, "pk", None),
                      "assessment": getattr(assessment, "pk", None)},
        )
    return conversation, created


@transaction.atomic
def create_post(
    *,
    conversation: Conversation,
    author,
    body: str,
    parent: Optional[Post] = None,
    request=None,
) -> Post:
    """
    Post into a conversation.

    Refuses a locked/archived conversation, a foreign parent, a reply deeper
    than :data:`MAX_REPLY_DEPTH`, and a post into someone else's journal.
    Mentions are resolved here so the caller cannot post without notifying.
    """
    if not can_post(author, conversation):
        if can_read(author, conversation):
            raise ValidationError("This conversation is closed for new posts.")
        raise ValidationError("You cannot post in this conversation.")
    body = (body or "").strip()
    if not body:
        raise ValidationError("A post needs a body.")
    if len(body) > 20000:
        raise ValidationError("Post body exceeds 20,000 characters.")

    if parent is not None:
        if parent.conversation_id != conversation.pk:
            raise ValidationError("The parent post belongs to another conversation.")
        if _depth_of(parent) + 1 > MAX_REPLY_DEPTH:
            raise ValidationError(
                f"Replies may not nest deeper than {MAX_REPLY_DEPTH} levels.",
            )

    post = Post.objects.create(
        conversation=conversation, author=author, parent=parent, body=body,
    )

    resolved = resolve_mentions(body, audience_ids_for(conversation))
    for user, token in resolved:
        Mention.objects.get_or_create(post=post, user=user, defaults={"token": token})
        if user.id != author.id:
            _notify_mention(post, user, token)

    if parent is not None and parent.author_id != author.id:
        _notify_reply(post, parent.author)

    conversation.last_activity_at = post.created_at
    conversation.save(update_fields=["last_activity_at", "updated_at"])

    _audit(
        actor=author,
        action=AuditEventAction.POST_CREATED,
        target_type="post",
        target_id=post.pk,
        metadata={"conversation": conversation.pk, "kind": conversation.kind,
                  "reply_to": parent.pk if parent else None,
                  "mentions": [u.pk for u, _ in resolved]},
        request=request,
    )
    return post


def _depth_of(post: Post) -> int:
    depth, cursor = 0, post
    while cursor.parent_id is not None and depth <= MAX_REPLY_DEPTH + 2:
        cursor = cursor.parent
        depth += 1
    return depth


def delete_post(*, post: Post, actor) -> Post:
    """
    Soft-delete a post. The author may delete their own; anyone else needs
    :func:`can_moderate`. The row stays for the audit trail — a removed post
    that left no trace is not moderation, it is a gap.
    """
    if post.author_id != getattr(actor, "id", None) and not can_moderate(actor, post.conversation):
        raise ValidationError("You cannot delete this post.")
    if post.is_deleted:
        return post
    post.is_deleted = True
    post.deleted_by = actor
    post.deleted_at = timezone.now()
    post.save(update_fields=["is_deleted", "deleted_by", "deleted_at", "updated_at"])
    _audit(
        actor=actor,
        action=AuditEventAction.POST_DELETED,
        target_type="post",
        target_id=post.pk,
        metadata={"conversation": post.conversation_id,
                  "own_post": post.author_id == getattr(actor, "id", None)},
    )
    return post


# ── Mentions ────────────────────────────────────────────────────────────────

def audience_ids_for(conversation) -> list:
    """
    Who a mention can resolve to in this conversation.

    Constrained on purpose: a mention reaches the people in the conversation,
    not anyone in the tenant. Otherwise ``@registrar`` on a course discussion
    would notify a registrar who cannot read the thread.
    """
    offering = conversation.course_offering
    ids = set(offering_staff_ids(offering)) if offering else set()
    # Staff of every course the conversation is shared into can read it, so a
    # mention may reach them too.
    for shared in _shared_offerings(conversation):
        ids |= offering_staff_ids(shared)
    ids |= _participant_ids(conversation)
    if conversation.author_id:
        ids.add(conversation.author_id)
    return sorted(i for i in ids if i)


def resolve_mentions(body: str, candidate_ids: list) -> list:
    """
    Resolve ``@token``s against the conversation's audience.

    A token matches an email local part, ``first.last``, or a full-name
    variant, case-insensitively — the three forms people actually type. An
    unmatched token is left as plain text: a visible ``@`` is a better failure
    than a mention sent to the wrong person.
    """
    from accounts.models import CustomUser

    if not candidate_ids:
        return []

    tokens = {t.lower() for t in MENTION_RE.findall(body or "")}
    if not tokens:
        return []

    users = CustomUser.objects.filter(id__in=candidate_ids)
    index: dict = {}
    for user in users:
        email = (user.email or "").split("@")[0].lower()
        if email:
            index.setdefault(email, user)
        full = f"{user.first_name} {user.last_name}".strip().lower()
        if full and " " in full:
            index.setdefault(full.replace(" ", "."), user)
            index.setdefault(full, user)
        dotted = f"{user.first_name}.{user.last_name}".strip(".").lower()
        if "." in dotted:
            index.setdefault(dotted, user)

    out = []
    seen = set()
    for raw in MENTION_RE.findall(body or ""):
        user = index.get(raw.lower())
        if user is None or user.id in seen:
            continue
        seen.add(user.id)
        out.append((user, raw))
    return out


def _notify_mention(post: Post, user, token: str) -> None:
    from collaboration import notify

    notify.dispatch(
        recipients=[user],
        category=notify.NotificationPreference.Category.CONVERSATION,
        notification_type="conversation.mention",
        title=f"{post.author.get_full_name() or post.author.email} mentioned you",
        body=post.body[:280],
        link_url=f"/courses/{post.conversation.course_offering_id}/conversations/{post.conversation_id}",
        variables={"actor": post.author.get_full_name() or post.author.email,
                   "title": post.conversation.title},
    )


def _notify_reply(post: Post, recipient) -> None:
    from collaboration import notify

    notify.dispatch(
        recipients=[recipient],
        category=notify.NotificationPreference.Category.CONVERSATION,
        notification_type="conversation.reply",
        title=f"New reply in {post.conversation.title}",
        body=post.body[:280],
        link_url=f"/courses/{post.conversation.course_offering_id}/conversations/{post.conversation_id}",
        variables={"actor": post.author.get_full_name() or post.author.email,
                   "title": post.conversation.title},
    )


# ── Wiki ────────────────────────────────────────────────────────────────────

@transaction.atomic
def save_revision(
    *,
    conversation: Conversation,
    user,
    title: str = "",
    body: str = "",
    summary: str = "",
    request=None,
) -> WikiRevision:
    """
    Append a wiki revision and make it current.

    Numbers are per-conversation and gap-free (``max + 1``) inside the
    transaction, so two concurrent saves cannot both claim the same number.
    """
    if conversation.kind != Conversation.Kind.WIKI:
        raise ValidationError("Only a wiki conversation keeps revisions.")
    if not can_post(user, conversation):
        raise ValidationError("You cannot edit this page.")

    last = (
        WikiRevision.objects.filter(conversation=conversation)
        .order_by("-number")
        .first()
    )
    revision = WikiRevision.objects.create(
        conversation=conversation,
        number=(last.number + 1) if last else 1,
        title=(title or conversation.title)[:255],
        body=body,
        summary=summary[:255],
        author=user,
    )
    conversation.current_revision = revision
    if title:
        conversation.title = title[:255]
    conversation.last_activity_at = revision.created_at
    conversation.save(update_fields=[
        "current_revision", "last_activity_at", "updated_at",
    ] + (["title"] if title else []))
    _audit(
        actor=user,
        action=AuditEventAction.WIKI_REVISION_SAVED,
        target_type="wiki_revision",
        target_id=revision.pk,
        metadata={"conversation": conversation.pk, "number": revision.number},
        request=request,
    )
    return revision


def restore_revision(*, conversation: Conversation, user, number: int,
                      request=None) -> WikiRevision:
    """
    Restore an earlier revision *by appending a copy of it*.

    Never by rewriting the old row: the history is the audit value of a wiki,
    and a restore that erases its own trace is not a restore anyone can audit.

    Gated on :func:`can_moderate`, not :func:`can_post`. Restoring is
    documented as a moderator action, and ``save_revision`` below only asks
    ``can_post`` — which for a course wiki means "anyone who can read it", so
    a single enrolled student could otherwise revert the instructor's notes.
    """
    if not can_moderate(user, conversation):
        raise ValidationError("You cannot restore a revision of this page.")
    source = WikiRevision.objects.filter(
        conversation=conversation, number=number,
    ).first()
    if source is None:
        raise ValidationError(f"Revision {number} does not exist.")
    return save_revision(
        conversation=conversation,
        user=user,
        title=source.title,
        body=source.body,
        summary=f"Restored revision {number}",
        request=request,
    )


def revision_history(conversation: Conversation) -> list:
    return list(
        WikiRevision.objects.filter(conversation=conversation)
        .select_related("author")
        .order_by("-number")
    )


# ── Moderation ──────────────────────────────────────────────────────────────

@transaction.atomic
def set_locked(*, conversation: Conversation, actor, locked: bool) -> Conversation:
    if not can_close(actor, conversation):
        raise ValidationError("You cannot close this conversation.")
    conversation.is_locked = locked
    conversation.save(update_fields=["is_locked", "updated_at"])
    _audit(
        actor=actor,
        action=AuditEventAction.CORRECTION,
        target_type="conversation",
        target_id=conversation.pk,
        metadata={"locked": locked},
    )
    return conversation


@transaction.atomic
def set_archived(*, conversation: Conversation, actor, archived: bool) -> Conversation:
    if not can_close(actor, conversation):
        raise ValidationError("You cannot close this conversation.")
    conversation.is_archived = archived
    conversation.save(update_fields=["is_archived", "updated_at"])
    _audit(
        actor=actor,
        action=AuditEventAction.CORRECTION,
        target_type="conversation",
        target_id=conversation.pk,
        metadata={"archived": archived},
    )
    return conversation


# ── Audit ───────────────────────────────────────────────────────────────────

def _audit(*, actor, action, target_type, target_id, metadata=None, request=None):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
            request=request,
        )
    except Exception:  # noqa: BLE001 - audit must not block a student's post
        logger.exception("Audit write failed for %s/%s", target_type, target_id)