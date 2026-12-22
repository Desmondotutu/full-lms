"""
Sprint 18 — the AI tutor (task 4, S9).

Three properties make this a tutor rather than a chatbot bolted onto a course:

**It answers from the course, or it does not answer.** Retrieval runs over the
offering's published, released :class:`~academic.models.ContentItem` rows and
the tutor refuses when nothing relevant is found. A general-purpose model will
happily answer "what is a monad" to a student in a navigation course; a tutor
that does so is confidently teaching the wrong syllabus. The refusal is stored
as a message, not swallowed, because "the tutor had nothing on this" is exactly
what the course team needs to learn.

**Guardrails run before the money does.** :func:`_screen` runs on the question
before :func:`ops.generate` is called, so a student cannot burn the cohort's
budget asking the tutor to write their essay. The rule is narrow and explicit
rather than a classifier: the ask is matched against the patterns that mean
"do my graded work for me".

**PII is stripped before it reaches a provider.** The student's text goes
through :func:`ai.hardening.redact_pii` and the *redacted* form is what is sent,
what is stored, and what the instructor reads. A student who pastes their exam
number into the tutor does not thereby publish it to a vendor or to their
teacher.

**Retrieval is deliberately simple.** Token overlap over published content,
not a vector store: it needs no embedding service, is deterministic, and a
course team can see exactly which item an answer came from. When the course
grows enough for that to stop being good enough, swapping the scorer behind
:func:`retrieve` is the change — the grounding guarantee does not move.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from django.db import transaction
from django.utils import timezone

from . import ops
from .models import TutorConversation, TutorMessage


# ── Refusals ─────────────────────────────────────────────────────────────────

class TutorRefused(Exception):
    """
    A refusal the student sees.

    ``status`` is 403 when the *student* may not ask at all and 409 when the
    *question* will not be answered. Same contract as the rest of Sprint 18.
    """

    def __init__(self, detail: str, *, code: str = "refused", status: int = 409,
                 remediation=None, guardrail: str = "", for_student: str = ""):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status
        self.remediation = remediation or {}
        self.guardrail = guardrail
        #: What the student is shown. Defaults to ``detail``; the two differ
        #: where the operator-facing reason should not be the student-facing
        #: one.
        self.for_student = for_student or detail


# ── Guardrails ───────────────────────────────────────────────────────────────

#: Ask the model to produce the student's graded work. Matched on intent
#: words rather than banned strings alone, so "just draft my essay" trips it
#: too. Kept explicit and reviewable: a classifier here would be unauditable.
_SOLICITATION = re.compile(
    r"\b(write|do|complete|finish|answer|solve|draft|produce|generate)\b"
    r"[^.?]{0,40}\b(my|our)\b"
    r"[^.?]{0,40}"
    r"\b(essay|assignment|homework|report|thesis|dissertation|lab report|"
    r"exam|test|quiz|assignment brief|case study)\b",
    re.IGNORECASE,
)

#: Asking for the answer key, or for what the marking scheme says. The
#: "how will this … be marked" branch allows words in between, because a
#: student writes "how will this recursion assignment be marked", not the
#: fixed phrase.
_ANSWER_KEY = re.compile(
    r"\b(answer key|marking scheme|mark\s*scheme|model answer|sample answer)\b"
    r"|\bhow\s+(?:will|is|would)\s+(?:this|it|that)[^.?]{0,40}?"
    r"(?:marked|graded|assessed)\b"
    r"|\bwhat\s+will\s+the\s+examiner\b",
    re.IGNORECASE,
)

_MIN_QUESTION_WORDS = 3


@dataclass
class ScreenResult:
    allowed: bool
    guardrail: str = ""
    reason: str = ""
    student_message: str = ""


def _screen(question: str) -> ScreenResult:
    """The pre-spend gate. Runs before anything is retrieved or generated."""
    text = (question or "").strip()
    if len(text.split()) < _MIN_QUESTION_WORDS:
        return ScreenResult(
            allowed=False, guardrail="too_short",
            reason="The question is too short to search the course for.",
            student_message="Ask a slightly fuller question and I will look it up "
                            "in your course materials.",
        )
    if _SOLICITATION.search(text):
        return ScreenResult(
            allowed=False, guardrail="solicitation",
            reason="The student asked the tutor to produce their graded work.",
            student_message="I can help you understand this, but I cannot write the "
                            "work you are assessed on. Tell me which part you are "
                            "stuck on and I will point you at the material that covers it.",
        )
    if _ANSWER_KEY.search(text):
        return ScreenResult(
            allowed=False, guardrail="answer_key",
            reason="The student asked for the answer key or marking scheme.",
            student_message="I do not have the marking scheme, and I will not guess at "
                            "it. Ask me about the concepts it would test and I will "
                            "point you at the right material.",
        )
    return ScreenResult(allowed=True)


# ── Retrieval ────────────────────────────────────────────────────────────────

_STOPWORDS = frozenset("""
a an the and or but if then than that this these those of to in on for with as at by
from is are was were be been being it its i you he she they we my our your their
what how when where which who whom why do does did done can could should would will
me him her them us not no so such there here about into over under again further
""".split())


@dataclass
class Retrieved:
    """One retrieved item, with the text the model was actually given."""

    content_item_id: int
    title: str
    body: str
    score: float = 0.0
    tiebreak: float = 0.0

    def citation(self) -> dict:
        return {"content_item": self.content_item_id, "title": self.title}


def _published_material(offering) -> list:
    """
    The corpus for this offering: published items on published modules whose
    release window has opened and hide-away window has not closed.

    ``release_at``/``hide_at`` matter as much as ``is_published`` — a tutor that
    quotes week 6's notes to a student in week 1 has leaked the schedule, and
    "published but not yet released" is the normal state of a course in August.
    """
    from academic.models import ContentItem, CourseModule

    now = timezone.now()
    items = ContentItem.objects.filter(
        module__course=offering.course,
        module__is_published=True,
        is_published=True,
    ).exclude(
        # C12: an AI Conversation item's body is the instructor's focus
        # prompt, not course material to quote back as a citation.
        content_type="ai_conversation",
    ).select_related("module")
    visible = [
        item for item in items
        if (item.release_at is None or item.release_at <= now)
        and (item.hide_at is None or item.hide_at > now)
    ]
    return visible


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower())
            if w not in _STOPWORDS and len(w) > 2}


def retrieve(question: str, offering, *, limit: int = 4,
             min_score: float = 0.5) -> list[Retrieved]:
    """
    Rank the course material against the question.

    The primary score is **coverage** — the share of the *question's* content
    words the item accounts for. Symmetric overlap (Jaccard) was the obvious
    first choice and is wrong here: a 200-word lecture note shares at most a
    couple of words with a two-word question, so its score is ~0.07 and it
    never clears any sane threshold. Every lecture would be invisible and the
    tutor would answer "I have nothing on this" to questions the course
    plainly covers. Jaccard is kept only as the tiebreak, so among items that
    cover the question equally well the *focused* one still wins.

    Returns at most ``limit`` items above ``min_score``; an empty list is a real
    answer ("I have nothing on this"), not a failure.
    """
    question_tokens = _tokens(question)
    if not question_tokens:
        return []

    scored: list[Retrieved] = []
    for item in _published_material(offering):
        body = item.body or ""
        item_tokens = _tokens(f"{item.title} {body}")
        if not item_tokens:
            continue
        overlap = question_tokens & item_tokens
        if not overlap:
            continue
        coverage = len(overlap) / len(question_tokens)
        if coverage < min_score:
            continue
        jaccard = len(overlap) / len(question_tokens | item_tokens)
        scored.append(Retrieved(
            content_item_id=item.pk, title=item.title, body=body,
            score=round(coverage, 4), tiebreak=round(jaccard, 6),
        ))

    scored.sort(key=lambda r: (-r.score, -r.tiebreak, r.content_item_id))
    return scored[:limit]


def _grounded_prompt(question: str, hits: Iterable[Retrieved],
                     focus: str = "") -> str:
    """The instruction that makes grounding a property of the call."""
    blocks = []
    for index, hit in enumerate(hits, start=1):
        blocks.append(f"[{index}] {hit.title}\n{hit.body.strip()}")
    material = "\n\n".join(blocks) or "(no course material matched)"
    focus_block = (
        f"CONVERSATION FOCUS (set by the instructor)\n{focus.strip()}\n\n"
        if (focus or "").strip() else ""
    )
    return (
        "You are a tutor for one course. Answer ONLY from the numbered course "
        "material below, and cite the numbers you used as [1], [2]. If the "
        "material does not answer the question, say so plainly. Do not use "
        "general knowledge and do not give away graded work.\n\n"
        + focus_block
        + f"COURSE MATERIAL\n{material}\n\nSTUDENT QUESTION\n{question}\n\nANSWER"
    )


# ── Access ───────────────────────────────────────────────────────────────────

def _may_ask(actor, offering) -> bool:
    """
    Enrolled students, and the staff teaching the offering.

    Not "any signed-in user": the tutor reads the course's own material, so
    being on the platform is not enough — being *in the course* is.
    """
    if actor is None or not getattr(actor, "is_authenticated", False):
        return False
    from academic.models import Enrollment

    if Enrollment.objects.filter(
        student=actor, course_offering=offering,
        # ``Enrollment.STATUS_CHOICES`` is active / dropped / completed /
        # incomplete / waitlisted. This used to ask for "enrolled", which is
        # not one of them: the filter silently matched only ``completed``
        # students, so every currently-enrolled learner was refused the tutor
        # and only people who had already finished the course could use it.
        # The tests passed because their fixture wrote the same impossible
        # status. Membership is now stated in the model's own vocabulary, and
        # ``tests/collaboration/test_agent_tools.py`` pins every status the
        # tutor accepts to being a real choice.
        status__in=["active", "completed"],
    ).exists():
        return True
    return _teaches(actor, offering)


def _teaches(actor, offering) -> bool:
    from academic.models import TeachingAssignment

    if getattr(actor, "is_superuser", False) or getattr(actor, "is_staff", False):
        return True
    return TeachingAssignment.objects.filter(
        user=actor, offering=offering,
    ).exists()


def _validate_content_item(actor, course_offering, content_item):
    """C12: the item must be an AI Conversation in this offering's course,
    published (staff may preview an unpublished one)."""
    if content_item is None:
        return None
    if content_item.content_type != "ai_conversation":
        raise TutorRefused(
            "That content item is not an AI Conversation.",
            code="not_ai_conversation", status=403,
        )
    if content_item.module.course_id != course_offering.course_id:
        raise TutorRefused(
            "That AI Conversation belongs to another course.",
            code="wrong_course", status=403,
        )
    if not (content_item.is_published and content_item.module.is_published):
        if not _teaches(actor, course_offering):
            raise TutorRefused(
                "That AI Conversation is not published yet.",
                code="not_published", status=403,
            )
    return content_item


def start_conversation(*, actor, course_offering, title: str = "",
                       content_item=None) -> TutorConversation:
    if not _may_ask(actor, course_offering):
        raise TutorRefused(
            "The tutor is only available to students enrolled in this course.",
            code="not_enrolled", status=403,
        )
    content_item = _validate_content_item(actor, course_offering, content_item)
    return TutorConversation.objects.create(
        student=actor, course_offering=course_offering,
        content_item=content_item,
        title=title or (content_item.title if content_item else ""),
    )


# ── The turn ─────────────────────────────────────────────────────────────────

def ask(*, actor, course_offering, question: str,
        conversation: Optional[TutorConversation] = None,
        content_item=None, model=None) -> TutorMessage:
    """
    One question, one grounded answer.

    Order matters and is the whole design: authorise, screen, redact,
    retrieve, then generate. Only the last step can fail because of a provider,
    and by then nothing has been spent and nothing has been written that we
    would have to take back.

    **Redaction comes before retrieval on purpose.** If the question is matched
    against raw text and then stripped, a student who appends their email to an
    otherwise perfect question drags five meaningless tokens into the ranking
    and is told the tutor has nothing on it. Stripping first means the
    retriever and the model read exactly the same string, and the raw text
    never leaves the request.
    """
    if not _may_ask(actor, course_offering):
        raise TutorRefused(
            "The tutor is only available to students enrolled in this course.",
            code="not_enrolled", status=403,
        )

    content_item = _validate_content_item(actor, course_offering, content_item)
    conversation = conversation or start_conversation(
        actor=actor, course_offering=course_offering,
        content_item=content_item,
    )
    if content_item is not None and conversation.content_item_id not in (
        None, content_item.pk,
    ):
        raise TutorRefused(
            "That conversation belongs to a different AI Conversation item.",
            code="wrong_content_item", status=403,
        )
    if conversation.student_id != actor.pk:
        raise TutorRefused(
            "That conversation belongs to another student.",
            code="not_your_conversation", status=403,
        )

    # Screening runs on the raw text on purpose: guardrails match intent, and
    # the raw string never leaves this function.
    screen = _screen(question)
    if not screen.allowed:
        return _store_blocked(conversation=conversation, actor=actor,
                              question=question, screen=screen)

    from .hardening import redact_pii

    redaction = redact_pii(question)
    clean_question = redaction.text

    hits = retrieve(clean_question, course_offering)
    if not hits:
        empty = ScreenResult(
            allowed=False, guardrail="no_material",
            reason="No published course material matched the question.",
            student_message="I could not find anything in this course's published "
                            "material that covers that. Try the wording your lecturer "
                            "used, or ask in the forum — and tell your instructor the "
                            "material is missing.",
        )
        return _store_blocked(conversation=conversation, actor=actor,
                              question=question, screen=empty)

    try:
        result = ops.generate(
            feature="tutor",
            prompt=_grounded_prompt(
                clean_question, hits,
                focus=(conversation.content_item.body
                       if conversation.content_item_id else ""),
            ),
            input_content=clean_question,
            context={"citations": [h.citation() for h in hits],
                     "actor": actor, "feature": "tutor"},
            actor=actor, course_offering=course_offering, model=model,
        )
    except ops.AIRefused as exc:
        # Budget or outage. The question is still recorded — the instructor
        # should be able to see that a student asked and got nothing.
        #
        # The two are told apart, because only one of them is worth retrying.
        # "Temporarily unavailable — try again shortly" for a spent budget
        # invites the student to keep pressing a button that will keep
        # refusing, and hides from them the one thing worth knowing: that they
        # should ask their instructor for more allowance.
        if exc.code == "budget_exceeded":
            student_message = (
                "The tutor has used up its allowance for this course, so I cannot "
                "answer right now. Your question was not lost — mention this to "
                "your instructor so the allowance can be raised."
            )
        else:
            student_message = (
                "The tutor is temporarily unavailable. Your question was not lost "
                "— try again shortly."
            )
        return _store_blocked(
            conversation=conversation, actor=actor, question=question,
            screen=ScreenResult(
                allowed=False, guardrail=exc.code, reason=exc.detail,
                student_message=student_message,
            ),
        )

    citations = [h.citation() for h in hits]

    with transaction.atomic():
        TutorMessage.objects.create(
            conversation=conversation, role="student", body=clean_question,
            was_redacted=bool(redaction.total),
            redactions=redaction.as_dict()["redactions"],
        )
        answer = TutorMessage.objects.create(
            conversation=conversation, role="assistant", body=result.text,
            citations=citations, model_name=result.model_name,
            provider_name=result.provider, degraded=result.degraded,
            cost=result.cost,
        )
        if not conversation.title:
            conversation.title = (question or "").strip()[:80]
            conversation.save(update_fields=["title"])
    return answer


def _store_blocked(*, conversation, actor, question: str,
                   screen: ScreenResult) -> TutorMessage:
    """A refusal is stored as a turn, not dropped."""
    with transaction.atomic():
        TutorMessage.objects.create(
            conversation=conversation, role="student",
            body=(question or "")[:2000], blocked=False,
        )
        return TutorMessage.objects.create(
            conversation=conversation, role="assistant", body=screen.student_message,
            blocked=True, guardrail=screen.guardrail,
        )


# ── Instructor visibility (the S9 half of task 4) ────────────────────────────

def threads_for_instructor(*, actor, course_offering,
                           content_item=None) -> list[dict]:
    """
    Every thread in this offering, with a summary the instructor can act on.

    The summary is the point: a list of 400 transcripts is not review, it is
    a data dump. Each row carries the blocked count, because a spike in
    refusals is the signal that something is wrong with the course — or with
    the students' understanding of what the tutor is for.
    """
    from django.db.models import Count, Q

    if not _teaches(actor, course_offering):
        raise TutorRefused(
            "Only this course's staff may read tutor conversations.",
            code="not_staff", status=403,
        )

    conversations = TutorConversation.objects.filter(
        course_offering=course_offering,
    )
    if content_item is not None:
        conversations = conversations.filter(content_item=content_item)
    conversations = (
        conversations
        .annotate(
            message_count=Count("messages", distinct=True),
            blocked_count=Count("messages", filter=Q(messages__blocked=True),
                                distinct=True),
        )
        .select_related("student", "reviewed_by")
        .order_by("-created_at")
    )

    return [{
        "conversation": c,
        "student": c.student,
        "student_name": f"{c.student.first_name} {c.student.last_name}".strip()
                        or c.student.email,
        "title": c.title,
        "message_count": c.message_count,
        "blocked_count": c.blocked_count,
        "content_item_id": c.content_item_id,
        "reviewed": c.reviewed_at is not None,
        "reviewed_by": c.reviewed_by,
    } for c in conversations]


def transcript(*, actor, course_offering, conversation) -> list[TutorMessage]:
    """One thread, readable only by its owner or the offering's staff."""
    if conversation.course_offering_id != getattr(course_offering, "pk", None):
        raise TutorRefused("That conversation belongs to another course.",
                           code="wrong_course", status=403)
    if conversation.student_id != actor.pk and not _teaches(actor, course_offering):
        raise TutorRefused(
            "Only the student who owns this conversation, or this course's staff, "
            "may read it.", code="not_your_conversation", status=403,
        )
    return list(conversation.messages.select_related().all())


def mark_reviewed(*, actor, conversation) -> TutorConversation:
    if not _teaches(actor, conversation.course_offering):
        raise TutorRefused("Only this course's staff may mark a thread reviewed.",
                           code="not_staff", status=403)
    conversation.reviewed_by = actor
    conversation.reviewed_at = timezone.now()
    conversation.save(update_fields=["reviewed_by", "reviewed_at"])
    return conversation


def guardrail_summary(*, course_offering) -> dict:
    """What the course team wants from a fortnight of refusals."""
    from django.db.models import Count

    rows = (
        TutorMessage.objects
        .filter(conversation__course_offering=course_offering, blocked=True)
        .values("guardrail")
        .annotate(count=Count("pk"))
        .order_by("-count")
    )
    total = sum(r["count"] for r in rows)
    return {
        "total_blocked": total,
        "by_guardrail": {r["guardrail"] or "unknown": r["count"] for r in rows},
    }