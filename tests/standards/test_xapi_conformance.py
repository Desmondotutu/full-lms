"""
xAPI conformance suite (Phase 4 Sprint 20, task 4).

xAPI's correctness lives almost entirely at the edges, so that is what is
tested here:

- **A statement id is mandatory and is the idempotency key.** The 2nd edition
  makes de-duplication the receiver's job. A server that mints its own id cannot
  de-duplicate a retry the sender never knew it made, so a statement without one
  is refused rather than generously given a UUID.
- **Duplicates and conflicts are different outcomes.** A duplicate is a client
  retrying on a flaky link and is benign; a conflict is a sender reusing an id
  for different content and is a data-integrity problem. Collapsing them hides
  the second behind the first.
- **Verbs are IRIs.** Deduplicating on the display label rather than the IRI
  means "completed" and "Completed" become two verbs and every join breaks.
- **Actors dedupe on identity.** An ``account`` with a ``homePage`` is the
  identity, not the email.
"""

import uuid

import pytest
from django.core.exceptions import ValidationError

from standards import xapi

pytestmark = pytest.mark.django_db


def _statement(**overrides):
    base = {
        "id": str(uuid.uuid4()),
        "actor": {
            "objectType": "Agent",
            "name": "Charlie Student",
            "mbox": "mailto:charlie@example.test",
        },
        "verb": {"id": xapi.VERB["experienced"], "display": {"en-US": "experienced"}},
        "object": {
            "objectType": "Activity",
            "id": "https://aviatolms.com/activities/stall-recognition",
            "definition": {"name": {"en-US": "Stall recognition"}},
        },
        "timestamp": "2026-10-05T09:00:00Z",
    }
    base.update(overrides)
    return base


# ── validation ──────────────────────────────────────────────────────────────

class TestValidation:
    def test_a_well_formed_statement_is_accepted(self):
        assert xapi.validate_statement(_statement())

    def test_actor_is_required(self):
        statement = _statement()
        del statement["actor"]
        with pytest.raises(ValidationError, match="actor"):
            xapi.validate_statement(statement)

    def test_verb_is_required(self):
        statement = _statement()
        del statement["verb"]
        with pytest.raises(ValidationError, match="verb"):
            xapi.validate_statement(statement)

    def test_object_is_required(self):
        statement = _statement()
        del statement["object"]
        with pytest.raises(ValidationError, match="object"):
            xapi.validate_statement(statement)

    def test_a_verb_without_an_iri_is_refused(self):
        with pytest.raises(ValidationError, match="verb.id"):
            xapi.validate_statement(_statement(verb={"display": {"en-US": "did"}}))

    def test_a_non_uuid_id_is_refused(self):
        with pytest.raises(ValidationError, match="UUID"):
            xapi.validate_statement(_statement(id="not-a-uuid"))

    def test_an_unsupported_object_type_is_refused(self):
        with pytest.raises(ValidationError, match="objectType"):
            xapi.validate_statement(
                _statement(object={"objectType": "Spaceship", "id": "x"}))

    def test_a_malformed_timestamp_is_refused(self):
        with pytest.raises(ValidationError, match="ISO 8601"):
            xapi.validate_statement(_statement())
            xapi._parse_timestamp("last tuesday")


# ── idempotency ─────────────────────────────────────────────────────────────

class TestIdempotency:
    def test_a_batch_is_stored_once_per_statement(self):
        outcome = xapi.store_statements([_statement()])
        assert outcome == {"stored": 1, "duplicates": 0, "conflicts": 0}

    def test_the_same_id_twice_in_one_batch_is_a_duplicate(self):
        statement = _statement()
        outcome = xapi.store_statements([statement, dict(statement)])
        assert outcome["stored"] == 1
        assert outcome["duplicates"] == 1

    def test_a_retry_across_batches_is_a_duplicate(self):
        statement = _statement()
        xapi.store_statements([statement])
        outcome = xapi.store_statements([statement])
        assert outcome["stored"] == 0
        assert outcome["duplicates"] == 1

    def test_the_retry_did_not_create_a_second_row(self):
        from standards.models import XapiStatement

        statement = _statement()
        xapi.store_statements([statement])
        xapi.store_statements([statement])
        assert XapiStatement.objects.count() == 1

    def test_a_statement_without_an_id_is_refused_not_invented(self):
        statement = _statement()
        del statement["id"]
        with pytest.raises(ValidationError, match="de-duplicate"):
            xapi.store_statements([statement])

    def test_reusing_an_id_for_different_content_is_a_conflict(self):
        statement = _statement()
        xapi.store_statements([statement])
        outcome = xapi.store_statements([
            _statement(id=statement["id"], verb={"id": xapi.VERB["failed"]}),
        ])
        assert outcome["conflicts"] == 1
        assert outcome["stored"] == 0

    def test_duplicates_and_conflicts_are_reported_separately(self):
        """They mean different things: a retry is benign, a conflict is not."""
        from standards.models import XapiStatement

        statement = _statement()
        xapi.store_statements([statement])
        outcome = xapi.store_statements([
            dict(statement),                                  # duplicate
            _statement(id=statement["id"],
                       verb={"id": xapi.VERB["failed"]}),     # conflict
        ])
        assert outcome == {"stored": 0, "duplicates": 1, "conflicts": 1}


# ── the vocabulary ──────────────────────────────────────────────────────────

class TestVocabulary:
    def test_verbs_dedupe_on_the_iri_not_the_display_label(self):
        from standards.models import XapiVerb

        xapi.store_statements([
            _statement(verb={"id": xapi.VERB["completed"],
                             "display": {"en-US": "completed"}}),
        ])
        xapi.store_statements([
            _statement(verb={"id": xapi.VERB["completed"],
                             "display": {"en-US": "Completed"}}),
        ])
        assert XapiVerb.objects.filter(iri=xapi.VERB["completed"]).count() == 1

    def test_activities_dedupe_on_the_iri(self):
        from standards.models import XapiActivity

        for _ in range(3):
            xapi.store_statements([_statement()])
        assert XapiActivity.objects.count() == 1

    def test_an_account_backed_agent_dedupe_on_homepage_and_name(self):
        from standards.models import XapiActor

        agent = {
            "objectType": "Agent",
            "name": "charlie@example.test",
            "account": {"homePage": "https://example.test", "name": "charlie"},
        }
        xapi.store_statements([_statement(actor=agent)])
        xapi.store_statements([_statement(actor=dict(agent))])
        assert XapiActor.objects.count() == 1
        row = XapiActor.objects.get()
        assert row.name == "https://example.test:charlie"

    def test_an_agent_identified_only_by_its_name_is_refused(self):
        """
        ``name`` is the display label, not the identity. Accepting it would give
        the same learner a fresh actor row on every statement.
        """
        with pytest.raises(ValidationError, match="identifying id"):
            xapi.store_statements([
                _statement(actor={"objectType": "Agent", "name": "Charlie"}),
            ])

    def test_a_flight_statement_carries_a_real_agent_identifier(self, student):
        statements = xapi.statements_for_flight(flight=type("F", (), {"pk": 1})(),
                                                actor_user=student)
        assert statements[0]["actor"]["mbox"] == f"mailto:{student.email}"

    def test_the_adl_verbs_the_platform_emits_are_distinct_iris(self):
        iris = list(xapi.VERB.values())
        assert len(iris) == len(set(iris))


# ── queries ─────────────────────────────────────────────────────────────────

class TestQueries:
    def test_statements_can_be_filtered_by_verb(self):
        xapi.store_statements([
            _statement(verb={"id": xapi.VERB["completed"]}),
            _statement(verb={"id": xapi.VERB["failed"]}),
        ])
        found = xapi.query_statements(verb=xapi.VERB["completed"])
        assert len(found) == 1

    def test_statements_can_be_filtered_by_activity(self):
        xapi.store_statements([_statement()])
        found = xapi.query_statements(
            activity="https://aviatolms.com/activities/stall-recognition")
        assert len(found) == 1

    def test_a_filter_that_matches_nothing_returns_nothing(self):
        xapi.store_statements([_statement()])
        assert xapi.query_statements(verb="https://elsewhere.test/never") == []


# ── state documents ─────────────────────────────────────────────────────────

class TestState:
    def test_state_is_put_and_read_back(self):
        from standards.models import XapiActivity, XapiActor

        actor = XapiActor.objects.create(name="mailto:charlie@example.test")
        activity = XapiActivity.objects.create(iri="https://a.test/1")
        xapi.put_state(actor=actor, activity=activity, state_id="bookmark",
                       document="page-7")
        stored = xapi.put_state(actor=actor, activity=activity, state_id="bookmark",
                                document="page-9")
        assert stored.document == "page-9"

    def test_state_requires_a_state_id(self):
        from standards.models import XapiActivity, XapiActor

        actor = XapiActor.objects.create(name="mailto:charlie@example.test")
        activity = XapiActivity.objects.create(iri="https://a.test/1")
        with pytest.raises(ValidationError):
            xapi.put_state(actor=actor, activity=activity, state_id="",
                           document="x")


# ── aviation records into the unified stream ────────────────────────────────

class TestAviationIntegration:
    def test_a_flight_becomes_statements_with_a_verb_and_a_result(self, student):
        class _Flight:
            pk = 4242
            recorded_at = None

        statements = xapi.statements_for_flight(flight=_Flight(), actor_user=student)
        assert len(statements) == 2
        assert statements[0]["verb"]["id"] == xapi.VERB["logged-flight"]
        assert statements[1]["result"] == {"completion": True}
        assert statements[0]["object"]["id"].endswith("/flight/4242")

    def test_they_store_and_appear_in_the_stream(self, student):
        from standards.models import XapiStatement

        class _Flight:
            pk = 4243
            recorded_at = None

        xapi.store_statements(
            xapi.statements_for_flight(flight=_Flight(), actor_user=student))
        assert XapiStatement.objects.count() == 2