"""
T-WF-06/07 acceptance tests — the workflow authoring HTTP surface.

Acceptance criteria (GAP-CLOSURE-PLAN §1.5):

- templates can be listed and created over HTTP, with a first version;
- publishing a new version never mutates the version live rules evaluate
  (the whole point of versioning, and the requirement this surface exists for);
- rules can be enabled and disabled without code;
- execution history is readable;
- the surface is role-gated, not merely hidden in the UI.
"""

import pytest
from rest_framework.test import APIClient

from workflow_engine.models import (
    KNOWN_EVENTS,
    WorkflowRule,
    WorkflowRuleExecution,
    WorkflowVersion,
)

pytestmark = pytest.mark.django_db


def definition(events=("session.completed",), conditions=None, actions=None):
    return {
        "events": list(events),
        "conditions": conditions if conditions is not None else [],
        "actions": actions if actions is not None else [{"type": "log", "message": "hi"}],
    }


@pytest.fixture
def author(django_user_model):
    return django_user_model.objects.create_user(
        email="wf_api_author@test.com",
        password="x",
        role="head_of_training",
    )


@pytest.fixture
def instructor(django_user_model):
    return django_user_model.objects.create_user(
        email="wf_api_instructor@test.com",
        password="x",
        role="instructor",
    )


@pytest.fixture
def client_for():
    def _make(user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    return _make


@pytest.fixture
def created(client_for, author):
    res = client_for(author).post(
        "/api/workflows/templates/",
        {
            "name": "Licence follow-up",
            "description": "chase expiring licences",
            "definition": definition(),
        },
        format="json",
    )
    assert res.status_code == 201, res.data
    return res.data


# ── authorisation ────────────────────────────────────────────────────


def test_anonymous_is_refused(client_for):
    res = client_for(None).get("/api/workflows/templates/")
    assert res.status_code in (401, 403)


def test_institution_admin_may_author(client_for, django_user_model):
    """The administrator console that hosts the authoring screen is theirs."""
    admin = django_user_model.objects.create_user(
        email="wf_api_inst_admin@test.com",
        password="x",
        role="institution_admin",
    )
    res = client_for(admin).post(
        "/api/workflows/templates/",
        {"name": "Institution rule", "definition": definition()},
        format="json",
    )
    assert res.status_code == 201, res.data


def test_non_author_role_is_refused(client_for, instructor):
    client = client_for(instructor)
    assert client.get("/api/workflows/templates/").status_code == 403
    assert (
        client.post(
            "/api/workflows/templates/", {"name": "Nope", "definition": definition()}, format="json"
        ).status_code
        == 403
    )


# ── vocabulary ───────────────────────────────────────────────────────


def test_event_vocabulary_is_the_closed_set(client_for, author):
    res = client_for(author).get("/api/workflows/events/")
    assert res.status_code == 200
    keys = {e["key"] for e in res.data}
    assert keys == KNOWN_EVENTS
    assert all(e["label"] for e in res.data)


# ── templates & versions ─────────────────────────────────────────────


def test_create_template_starts_at_version_one(created):
    assert created["name"] == "Licence follow-up"
    current = created["current_version"]
    assert current["version_number"] == 1
    assert current["is_current"] is True
    assert current["definition"]["events"] == ["session.completed"]
    assert created["version_count"] == 1


def test_unknown_event_is_rejected_and_nothing_is_created(client_for, author):
    res = client_for(author).post(
        "/api/workflows/templates/",
        {"name": "Bad", "definition": definition(events=("made.up.event",))},
        format="json",
    )
    assert res.status_code == 400
    assert "definition" in res.data
    from workflow_engine.models import WorkflowTemplate

    assert not WorkflowTemplate.objects.filter(name="Bad").exists()


def test_new_version_demotes_old_one_and_leaves_live_rules_alone(client_for, author, created):
    client = client_for(author)
    template_id = created["id"]
    v1_id = created["current_version"]["id"]

    # A live rule instantiated from v1.
    rule = client.post(
        "/api/workflows/rules/", {"name": "Live rule", "version": v1_id}, format="json"
    )
    assert rule.status_code == 201, rule.data

    res = client.post(
        f"/api/workflows/templates/{template_id}/versions/",
        {
            "definition": definition(
                events=("certificate.issued",), actions=[{"type": "record_audit"}]
            )
        },
        format="json",
    )
    assert res.status_code == 201, res.data
    assert res.data["version_number"] == 2

    detail = client.get(f"/api/workflows/templates/{template_id}/").data
    assert detail["version_count"] == 2
    assert detail["current_version"]["version_number"] == 2

    v1 = WorkflowVersion.objects.get(pk=v1_id)
    assert v1.is_current is False  # demoted, not rewritten
    assert v1.definition == definition()  # original definition intact

    # The live rule still evaluates v1 — authoring cannot change it behind our back.
    db_rule = WorkflowRule.objects.get(pk=rule.data["id"])
    assert db_rule.version_id == v1_id
    assert db_rule.definition["events"] == ["session.completed"]


def test_template_patch_is_metadata_only(client_for, author, created):
    client = client_for(author)
    template_id = created["id"]

    rejected = client.patch(
        f"/api/workflows/templates/{template_id}/",
        {"definition": definition(events=("ncr.raised",))},
        format="json",
    )
    assert rejected.status_code == 400
    assert (
        WorkflowVersion.objects.get(pk=created["current_version"]["id"]).definition == definition()
    )

    ok = client.patch(
        f"/api/workflows/templates/{template_id}/", {"name": "Renamed"}, format="json"
    )
    assert ok.status_code == 200
    assert ok.data["name"] == "Renamed"
    assert ok.data["current_version"]["definition"] == definition()


def test_version_history_is_append_only(client_for, author, created):
    client = client_for(author)
    template_id = created["id"]
    client.post(
        f"/api/workflows/templates/{template_id}/versions/",
        {"definition": definition(events=("ncr.raised",))},
        format="json",
    )
    res = client.get(f"/api/workflows/templates/{template_id}/versions/")
    assert res.status_code == 200
    numbers = [v["version_number"] for v in res.data["results"]]
    assert numbers == [2, 1]
    assert res.data["results"][0]["is_current"] is True
    assert res.data["results"][1]["is_current"] is False


# ── rules ────────────────────────────────────────────────────────────


def test_rule_can_be_disabled_and_enabled(client_for, author, created):
    client = client_for(author)
    rule = client.post(
        "/api/workflows/rules/",
        {"name": "Toggle me", "version": created["current_version"]["id"]},
        format="json",
    )
    assert rule.status_code == 201
    assert rule.data["enabled"] is True

    off = client.patch(
        f"/api/workflows/rules/{rule.data['id']}/", {"enabled": False}, format="json"
    )
    assert off.status_code == 200
    assert off.data["enabled"] is False
    assert WorkflowRule.objects.get(pk=rule.data["id"]).enabled is False

    on = client.patch(f"/api/workflows/rules/{rule.data['id']}/", {"enabled": True}, format="json")
    assert on.status_code == 200
    assert WorkflowRule.objects.get(pk=rule.data["id"]).enabled is True


def test_rule_rejects_definition_edits(client_for, author, created):
    client = client_for(author)
    rule = client.post(
        "/api/workflows/rules/",
        {"name": "Immutable behaviour", "version": created["current_version"]["id"]},
        format="json",
    )
    res = client.patch(
        f"/api/workflows/rules/{rule.data['id']}/",
        {"overrides": {"events": ["ncr.raised"]}},
        format="json",
    )
    assert res.status_code == 400


def test_rules_can_be_filtered_by_template(client_for, author, created):
    from workflow_engine.models import WorkflowTemplate
    from workflow_engine.services import create_new_version

    client = client_for(author)
    other = WorkflowTemplate.objects.create(name="Other", author=author)
    other_v = create_new_version(other, definition=definition(), created_by=author)
    client.post(
        "/api/workflows/rules/",
        {"name": "Mine", "version": created["current_version"]["id"]},
        format="json",
    )
    client.post("/api/workflows/rules/", {"name": "Theirs", "version": other_v.pk}, format="json")

    res = client.get(f"/api/workflows/rules/?template={created['id']}")
    assert res.status_code == 200
    assert [r["name"] for r in res.data["results"]] == ["Mine"]


# ── execution history ────────────────────────────────────────────────


def test_execution_history_is_readable_and_filterable(client_for, author, created):
    client = client_for(author)
    rule = client.post(
        "/api/workflows/rules/",
        {"name": "Fires", "version": created["current_version"]["id"]},
        format="json",
    ).data
    WorkflowRuleExecution.objects.create(
        rule_id=rule["id"],
        event_id="e1",
        event_key="session.completed",
        status="fired",
        result=[{"logged": "info"}],
    )
    WorkflowRuleExecution.objects.create(
        rule_id=rule["id"],
        event_id="e2",
        event_key="session.completed",
        status="conditions_failed",
        result=[],
    )

    res = client.get("/api/workflows/executions/")
    assert res.status_code == 200
    assert len(res.data["results"]) == 2
    assert {e["status"] for e in res.data["results"]} == {"fired", "conditions_failed"}
    assert res.data["results"][0]["template_name"] == "Licence follow-up"

    fired = client.get("/api/workflows/executions/?status=fired")
    assert [e["event_id"] for e in fired.data["results"]] == ["e1"]

    by_rule = client.get(f"/api/workflows/executions/?rule={rule['id']}")
    assert len(by_rule.data["results"]) == 2
