"""
xAPI: validation and LRS ingestion (Phase 4 Sprint 20, task 2).

xAPI is not a data model — it is a stream of signed statements, and the
interesting parts of getting it right are all about the edges:

* **A statement ``id`` is the idempotency key.** The 2nd edition makes
  de-duplication the *receiver's* responsibility: a client that retries, or a
  proxy that delivers twice, must not produce two attempts of the same event.
  :func:`store_statements` relies on the unique constraint and reports what it
  skipped, rather than trusting a ``SELECT`` to find duplicates first — two
  concurrent batches can both pass that check.
* **The statement ``id`` is the sender's, and it is not optional.** A statement
  without one is refused rather than given a server-side UUID, because a
  server-minted id cannot de-duplicate a retry that the sender does not know
  about.
* **Statements are immutable.** A completed flight is completed; an xAPI
  statement that reappears with different content is a conflicting id, not an
  update. :func:`store_statements` reports those separately from duplicates so
  a caller can see which failure mode they have.
* **Verb IRIs are the vocabulary.** Deduplicating verbs on the IRI is what
  makes "experienced, completed" a joinable thing later.

The platform's own aviation records feed this: :func:`statements_for_flight`
renders a flight booking as statements so simulator and course events live in
one store, which is the point of adopting xAPI at all.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from standards.models import (
    XapiActivity,
    XapiActor,
    XapiStateDocument,
    XapiStatement,
    XapiVerb,
)

STATEMENT_VERSION = "1.0.3"

#: The ADL verb IRIs this platform emits. Free-text IRIs are accepted on ingest;
#: these are what we mint, so a report can rely on them.
VERB = {
    "attempted": "http://adlnet.gov/expapi/verbs/attempted",
    "experienced": "http://adlnet.gov/expapi/verbs/experienced",
    "completed": "http://adlnet.gov/expapi/verbs/completed",
    "passed": "http://adlnet.gov/expapi/verbs/passed",
    "failed": "http://adlnet.gov/expapi/verbs/failed",
    "initialized": "http://adlnet.gov/expapi/verbs/initialized",
    "terminated": "http://adlnet.gov/expapi/verbs/terminated",
    "experienced-simulator": "https://aviatolms.com/verbs/simulator-session",
    "logged-flight": "https://aviatolms.com/verbs/flight-logged",
    "passed-assessment": "https://aviatolms.com/verbs/assessment-passed",
}


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ValidationError(message)


def _ident(obj: dict, path: str, *, required: bool = True) -> str:
    """
    The identity string for an actor or an object.

    Not the same rule for both, which is why it is one function with a branch
    rather than two lookups: an **Agent** is identified by an account
    (``homePage`` + ``name``) or an ``mbox``, while an **Activity** is
    identified by its IRI in ``id`` and usually has no ``name`` at all. Reading
    only ``name``/``mbox`` rejects every well-formed activity statement.
    """
    _require(isinstance(obj, dict), f"{path} must be an object.")

    account = obj.get("account") or {}
    home = (account.get("homePage") or "").rstrip("/")
    if home and account.get("name"):
        return f"{home}:{account['name']}"

    for key in ("mbox", "mbox_sha1sum", "openid"):
        if obj.get(key):
            return f"{key}:{obj[key]}"

    # An Activity, Group or StatementRef is identified by its IRI.
    if obj.get("id"):
        return str(obj["id"])

    if required:
        raise ValidationError(f"{path} needs an identifying id.")
    return ""


def validate_statement(raw: dict) -> dict:
    """
    Check one statement against the xAPI 2nd edition, returning it normalised.

    Validated here rather than at the model layer so a caller gets the specific
    field that is wrong; ``Model.full_clean`` on a JSON blob would only say
    "this is invalid", which for a third-party simulator sending statements is
    not an actionable answer.
    """
    _require(isinstance(raw, dict), "A statement must be a JSON object.")
    _require(raw.get("actor") is not None, "actor is required.")
    _require(raw.get("verb") is not None, "verb is required.")
    _require(raw.get("object") is not None, "object is required.")

    verb = raw["verb"]
    verb_iri = verb.get("id") if isinstance(verb, dict) else None
    _require(bool(verb_iri), "verb.id is required.")

    obj = raw["object"]
    _require(isinstance(obj, dict), "object must be an object.")
    object_type = obj.get("objectType", "Activity")
    _require(
        object_type in ("Activity", "Agent", "Group", "StatementRef", "Sub-Statement"),
        f"object.objectType {object_type!r} is not one this LRS stores.",
    )
    _ident(obj, "object")

    if raw.get("id") is not None:
        try:
            uuid.UUID(str(raw["id"]))
        except (ValueError, AttributeError, TypeError) as exc:
            raise ValidationError("id must be a UUID.") from exc

    if raw.get("result") is not None and not isinstance(raw["result"], dict):
        raise ValidationError("result must be an object.")

    return raw


def _resolve_verb(verb: dict) -> XapiVerb:
    row, _ = XapiVerb.objects.get_or_create(
        iri=verb["id"],
        defaults={"display_name": (verb.get("display") or {}).get("en-US", "")},
    )
    return row


def _resolve_activity(obj: dict, course=None) -> XapiActivity:
    iri = _ident(obj, "object")
    row, _ = XapiActivity.objects.get_or_create(
        iri=iri,
        defaults={
            "name": _name_of(obj),
            "definition": obj.get("definition") or {},
            "course": course,
        },
    )
    changed = []
    if obj.get("definition") and row.definition != obj["definition"]:
        row.definition = obj["definition"]
        changed.append("definition")
    if course is not None and row.course_id != course.pk:
        row.course = course
        changed.append("course")
    if changed:
        row.save(update_fields=changed)
    return row


def _resolve_actor(raw_actor: dict) -> XapiActor:
    object_type = raw_actor.get("objectType", "Agent")
    name = _ident(raw_actor, "actor")
    row, _ = XapiActor.objects.get_or_create(
        object_type=object_type,
        name=name,
        defaults={"display_name": _name_of(raw_actor)},
    )
    return row


def _name_of(obj: dict) -> str:
    """Display label, if the sender supplied one. Never used for identity."""
    return (obj.get("name") or "")[:255]


@transaction.atomic
def store_statements(raw_statements: Iterable[dict], *, course=None) -> dict:
    """
    Ingest a batch. Returns ``{"stored": n, "duplicates": n, "conflicts": n}``.

    Duplicates and conflicts are counted separately because they mean different
    things: a duplicate is a client retrying (benign, expected on flaky links)
    and a conflict is a sender reusing an id for different content, which is a
    data-integrity problem worth surfacing rather than swallowing.
    """
    stored = duplicates = conflicts = 0
    seen: dict[str, bytes] = {}

    for raw in raw_statements:
        statement = validate_statement(raw)
        incoming = statement.get("id")
        if not incoming:
            raise ValidationError(
                "id is required: a server-minted id cannot de-duplicate a "
                "retry the sender does not know it made."
            )

        actor = _resolve_actor(statement["actor"])
        verb = _resolve_verb(statement["verb"])
        activity = _resolve_activity(statement["object"], course=course)
        payload = _canonical(statement)

        if incoming in seen:
            if seen[incoming] == payload:
                duplicates += 1
                continue
            conflicts += 1
            continue
        seen[incoming] = payload

        timestamp = _parse_timestamp(statement.get("timestamp"))
        try:
            with transaction.atomic():
                XapiStatement.objects.create(
                    statement_id=statement["id"],
                    actor=actor,
                    verb=verb,
                    activity=activity,
                    timestamp=timestamp,
                    object_type=statement["object"].get("objectType", "Activity"),
                    result=statement.get("result"),
                    context=statement.get("context") or {},
                    payload=statement,
                )
            stored += 1
        except IntegrityError:
            existing = XapiStatement.objects.filter(statement_id=statement["id"]).first()
            if existing is not None and _canonical(existing.payload or {}) == payload:
                duplicates += 1
            else:
                conflicts += 1

    return {"stored": stored, "duplicates": duplicates, "conflicts": conflicts}


def _canonical(statement: dict) -> str:
    """
    A stable string form, used **only** to decide whether two statements sharing
    an id are identical.

    Not what gets stored: ``payload`` keeps the dict the sender actually sent,
    because a query should return what was posted rather than a re-serialised
    copy of it, and a JSON column cannot hold bytes.
    """
    import json

    return json.dumps(statement, sort_keys=True, separators=(",", ":"))


def _parse_timestamp(raw) -> object:
    from datetime import datetime

    if not raw:
        return timezone.now()
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError(f"timestamp {raw!r} is not ISO 8601.") from exc
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.utc)
    return parsed


def query_statements(*, actor=None, verb=None, activity=None, since=None, limit: int = 100) -> list:
    """
    The read half of the LRS.

    Filtered by identity columns rather than by re-parsing ``payload``, because
    the whole reason the columns exist is that this query is asked often enough
    to matter.
    """
    qs = XapiStatement.objects.select_related("actor", "verb", "activity")
    if actor is not None:
        qs = qs.filter(actor=actor)
    if verb is not None:
        qs = qs.filter(verb__iri=verb)
    if activity is not None:
        qs = qs.filter(activity__iri=activity)
    if since is not None:
        qs = qs.filter(timestamp__gte=since)
    return list(qs[:limit])


def put_state(
    *, actor: XapiActor, activity: XapiActivity, state_id: str, document: str
) -> XapiStateDocument:
    """State API put. ``stateId`` is scoped to the actor+activity pair."""
    _require(bool(state_id), "stateId is required.")
    row, _ = XapiStateDocument.objects.update_or_create(
        actor=actor,
        activity=activity,
        state_id=state_id,
        defaults={"document": document or ""},
    )
    return row


def _agent_for(user) -> dict:
    """
    An Agent identified the way the standard requires.

    ``name`` is the **display label**, never the identity — an Agent identified
    only by its name cannot be de-duplicated against anything, so the same
    learner would become a new actor on every flight they log. ``mbox`` is used
    because the platform already guarantees it is unique, and it is the
    identifier form the ADL conformance suite accepts without an ``account``.
    """
    if user is None:
        return {
            "objectType": "Agent",
            "name": "Unknown pilot",
            "mbox": "mailto:unknown@aviatolms.invalid",
        }
    return {
        "objectType": "Agent",
        "name": user.get_full_name() or user.email,
        "mbox": f"mailto:{user.email}",
    }


def statements_for_flight(*, flight, actor_user=None) -> list:
    """
    Render a completed flight booking as statements.

    This is the reason for adopting xAPI rather than extending the gradebook:
    a flight is not a course event and never fit the assessment tables, but it
    belongs in the same statement stream as the e-learning that preceded it.
    """
    activity_iri = f"https://aviatolms.com/activities/flight/{flight.pk}"
    base = {
        "actor": _agent_for(actor_user),
        "object": {
            "objectType": "Activity",
            "id": activity_iri,
            "definition": {
                "name": {"en-US": f"Flight {getattr(flight, 'pk', '?')}"},
                "type": "http://adlnet.gov/expapi/activities/simulation",
            },
        },
    }
    recorded = getattr(flight, "recorded_at", None) or timezone.now()
    return [
        {
            **base,
            "id": str(uuid.uuid4()),
            "verb": {"id": VERB["logged-flight"]},
            "timestamp": recorded.isoformat(),
        },
        {
            **base,
            "id": str(uuid.uuid4()),
            "verb": {"id": VERB["completed"]},
            "timestamp": recorded.isoformat(),
            "result": {"completion": True},
        },
    ]


def filter_to_q(**kw) -> Q:
    """A small helper so API views can build filters without importing Q."""
    q = Q()
    if kw.get("verb"):
        q &= Q(verb__iri=kw["verb"])
    if kw.get("activity"):
        q &= Q(activity__iri=kw["activity"])
    return q
