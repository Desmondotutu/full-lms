"""
T-WF-02/03 acceptance tests — rule engine + event bus.

Acceptance criteria (task design §3.2):
- A rule fires only when its trigger event occurs AND its conditions hold.
- Actions execute once per triggering event (idempotent — re-running the
  sweep does not duplicate actions).
- A rule can be enabled/disabled without code.
- Every rule execution is written to the audit log.
- A failed rule execution is logged and does not break the triggering flow
  (audit writer never throws).
- Best-effort: dispatch_safe never raises.
"""

import uuid

import pytest

from workflow_engine.engine import dispatch, dispatch_safe
from workflow_engine.models import (
    WorkflowRule,
    WorkflowRuleExecution,
    WorkflowTemplate,
)
from workflow_engine.services import create_new_version

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(
        email="wf_engine@test.com",
        password="x",
        role="platform_admin",
    )


@pytest.fixture
def fire_on_grading(user):
    """A template that fires on grading.pass_fail_gate with a score condition."""
    t = WorkflowTemplate.objects.create(name="Pass gate", author=user)
    v = create_new_version(
        t,
        definition={
            "events": ["grading.pass_fail_gate"],
            "conditions": [{"field": "score", "op": ">=", "value": 70}],
            "actions": [{"type": "log", "message": "gate passed"}],
        },
        created_by=user,
    )
    rule = WorkflowRule.objects.create(
        name="Rule: pass gate",
        version=v,
        enabled=True,
        created_by=user,
    )
    return rule


# ── Trigger matching ────────────────────────────────────────────────────────


def test_rule_ignores_non_matching_events(fire_on_grading):
    result = dispatch("certificate.issued", {"score": 80})
    # No rules in the catalog for that event → empty rule list
    assert result["event_key"] == "certificate.issued"
    assert result["rules"] == []


def test_rule_fires_on_matching_event(fire_on_grading):
    result = dispatch("grading.pass_fail_gate", {"score": 85})
    fired = [r for r in result["rules"] if r["status"] == "fired"]
    assert fired, result
    assert fired[0]["rule"] == fire_on_grading.pk
    assert WorkflowRuleExecution.objects.filter(rule=fire_on_grading).exists()


# ── Condition evaluation ────────────────────────────────────────────────────


def test_rule_not_fired_when_condition_fails(fire_on_grading):
    result = dispatch("grading.pass_fail_gate", {"score": 50})
    statuses = {r["status"] for r in result["rules"]}
    assert "fired" not in statuses
    assert "conditions_failed" in statuses
    # The execution is recorded (append-only) even when conditions fail.
    assert WorkflowRuleExecution.objects.filter(
        rule=fire_on_grading, status="conditions_failed"
    ).exists()


# ── Idempotency ─────────────────────────────────────────────────────────────


def test_rule_fires_once_per_event(fire_on_grading):
    event_id = uuid.uuid4().hex
    first = dispatch(
        "grading.pass_fail_gate",
        {"score": 90},
        event_id=event_id,
    )
    second = dispatch(
        "grading.pass_fail_gate",
        {"score": 90},
        event_id=event_id,
    )
    assert first["rules"][0]["status"] == "fired"
    assert second["rules"][0]["status"] == "already_fired"
    assert (
        WorkflowRuleExecution.objects.filter(rule=fire_on_grading, event_id=event_id).count() == 1
    )


# ── Enabled/disabled ────────────────────────────────────────────────────────


def test_disabled_rule_is_skipped(fire_on_grading):
    fire_on_grading.enabled = False
    fire_on_grading.save()
    result = dispatch("grading.pass_fail_gate", {"score": 85})
    # Disabled rules are not in the matched set at all.
    assert result["rules"] == []


def test_reenabled_rule_fires_again(fire_on_grading):
    fire_on_grading.enabled = False
    fire_on_grading.save()
    assert dispatch("grading.pass_fail_gate", {"score": 85})["rules"] == []
    fire_on_grading.enabled = True
    fire_on_grading.save()
    fired = dispatch("grading.pass_fail_gate", {"score": 85})["rules"]
    assert fired[0]["status"] == "fired"


# ── Actions ─────────────────────────────────────────────────────────────────


def test_log_action_runs(fire_on_grading):
    fire_on_grading.version.definition = {
        "events": ["grading.pass_fail_gate"],
        "conditions": [],
        "actions": [{"type": "log", "level": "info", "message": "hello"}],
    }
    fire_on_grading.version.save()
    result = dispatch("grading.pass_fail_gate", {"score": 85})
    fired = result["rules"][0]
    assert fired["status"] == "fired"
    assert fired["actions"][0].get("logged") == "info"


def test_unknown_action_skipped_not_fatal(fire_on_grading):
    fire_on_grading.version.definition = {
        "events": ["grading.pass_fail_gate"],
        "conditions": [],
        "actions": [{"type": "does_not_exist"}],
    }
    fire_on_grading.version.save()
    result = dispatch("grading.pass_fail_gate", {"score": 85})
    fired = result["rules"][0]
    assert fired["status"] == "fired"
    assert fired["actions"][0].get("skipped") is True


# ── dispatch_safe never raises ──────────────────────────────────────────────


def test_dispatch_safe_never_raises(fire_on_grading):
    # Even with a malformed payload the safe wrapper swallows everything.
    result = dispatch_safe("grading.pass_fail_gate", {"score": "not-a-number"})
    assert result["event_key"] == "grading.pass_fail_gate"


# ── Audit trail ─────────────────────────────────────────────────────────────


def test_execution_is_append_only(fire_on_grading):
    dispatch("grading.pass_fail_gate", {"score": 88})
    row = WorkflowRuleExecution.objects.get(rule=fire_on_grading)
    with pytest.raises(Exception):
        row.delete()
    with pytest.raises(Exception):
        row.status = "fired"
        row.save()
