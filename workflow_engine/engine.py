"""
Workflow rule engine (T-WF-02/03).

Evaluates enabled ``WorkflowRule`` rows against workflow events and fires
their actions. Design rules (scope §4.2, §6 DoD):

* A rule fires only when its trigger event occurs AND its conditions hold.
* Actions execute **once per triggering event** — idempotent by an
  ``(rule, event_id)`` key, so re-running a sweep or re-delivering an event
  never duplicates a side effect.
* A rule can be enabled/disabled without code (``enabled`` flag).
* Every rule execution, creation, versioning, firing and failure is written
  to the core audit log. The audit writer never throws — a logging failure
  cannot break the main flow.
* Event delivery to the engine is best-effort and never load-bearing: the
  triggering business write always succeeds even if rule evaluation raises.
"""

from __future__ import annotations

import logging
import uuid

from django.db import transaction
from django.utils import timezone

from core_platform.audit import AuditLogger

from .models import WorkflowRule

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Condition evaluation
# ---------------------------------------------------------------------------
# The condition language is intentionally small (D3: no new event/action
# vocabulary in v1). Conditions are ``{"field": "...", "op": "...", "value": ...}``
# evaluated against the event payload. Supported ops:
#   ==, !=, >, >=, <, <=, in, contains, not_in, has (key present), truthy, falsy

_OPS = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: _num(a) > _num(b),
    ">=": lambda a, b: _num(a) >= _num(b),
    "<": lambda a, b: _num(a) < _num(b),
    "<=": lambda a, b: _num(a) <= _num(b),
    "in": lambda a, b: a in b,
    "not_in": lambda a, b: a not in b,
    "contains": lambda a, b: b in a,
    "has": lambda a, b: b in a if isinstance(a, dict) else False,
    "truthy": lambda a, b: bool(a) is True,
    "falsy": lambda a, b: bool(a) is False,
}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0


def _resolve(value, payload):
    """Resolve a dotted field path against the payload, e.g. ``data.score``."""
    if isinstance(value, str) and value.startswith("$"):
        cur = payload
        for part in value[1:].split("."):
            if isinstance(cur, dict):
                cur = cur.get(part)
            else:
                return None
        return cur
    return value


def _condition_holds(cond: dict, payload: dict) -> bool:
    op = cond.get("op", "==")
    fn = _OPS.get(op)
    if fn is None:
        return False
    field = cond.get("field")
    actual = payload.get(field) if field else payload
    expected = _resolve(cond.get("value"), payload)
    try:
        return fn(actual, expected) is True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Action dispatch
# ---------------------------------------------------------------------------
# v1 action vocabulary (closed, D3). Actions are JSON descriptions; the engine
# maps them to safe, in-process side effects. Unknown action types are logged
# and skipped — never fatal.

_ACTIONS = {}


def _register_action(action_type):
    def deco(fn):
        _ACTIONS[action_type] = fn
        return fn

    return deco


@_register_action("notify")
def _action_notify(payload, action):
    """Create an in-app notification. ``target`` may be a role or a user id."""
    from accounts.models import CustomUser  # noqa: PLC0415
    from communications.models import InAppNotification  # noqa: PLC0415

    target = action.get("target", "system")
    message = action.get("message") or "Workflow notification"
    recipients = []
    if isinstance(target, int):
        recipients = CustomUser.objects.filter(pk=target)
    elif target in ("head_of_training", "institution_admin", "qm", "examiner"):
        recipients = CustomUser.objects.filter(role=target)
    else:
        recipients = CustomUser.objects.filter(is_superuser=True)
    for r in recipients:
        try:
            InAppNotification.objects.create(recipient=r, message=message)
        except Exception:
            logger.debug("notify failed for user %s", r.pk, exc_info=True)
    return {"created": len(recipients)}


@_register_action("record_audit")
def _action_record_audit(payload, action):
    """Write an audit row without raising."""
    try:
        AuditLogger().log(
            actor=None,
            action=action.get("action", "workflow.action"),
            target_type=action.get("target_type", "workflow"),
            target_id=action.get("target_id"),
            metadata=action.get("metadata") or {},
        )
        return {"audited": True}
    except Exception:
        logger.debug("workflow audit action failed", exc_info=True)
        return {"audited": False}


@_register_action("log")
def _action_log(payload, action):
    level = action.get("level", "info").lower()
    msg = action.get("message") or "Workflow action fired"
    if level == "warning":
        logger.warning("WF: %s", msg)
    elif level == "error":
        logger.error("WF: %s", msg)
    else:
        logger.info("WF: %s", msg)
    return {"logged": level}


def _run_action(action: dict, payload: dict) -> dict:
    action_type = action.get("type")
    fn = _ACTIONS.get(action_type)
    if fn is None:
        return {"skipped": True, "reason": f"unknown action type '{action_type}'"}
    try:
        return fn(payload, action) or {}
    except Exception:
        logger.exception("workflow action %s raised", action_type)
        return {"error": True}


# ---------------------------------------------------------------------------
# Rule evaluation
# ---------------------------------------------------------------------------


def _definition_for(rule: WorkflowRule) -> dict:
    """Effective definition (version definition + rule overrides)."""
    return rule.definition


def evaluate_rule(rule: WorkflowRule, event_key: str, payload: dict) -> dict:
    """Evaluate one rule against one event. Idempotent on (rule, event_id)."""
    event_id = payload.get("event_id")
    if not event_id:
        event_id = uuid.uuid4().hex

    # Idempotency: if this rule already fired for this event, do nothing.
    from .models import WorkflowRuleExecution  # noqa: PLC0415

    if WorkflowRuleExecution.objects.filter(rule=rule, event_id=event_id).exists():
        return {"status": "already_fired", "rule": rule.pk, "event_id": event_id}

    definition = _definition_for(rule)
    events = definition.get("events") or []
    if event_key not in events:
        return {"status": "not_matching", "rule": rule.pk, "event_id": event_id}

    # Conditions must ALL hold.
    conditions = definition.get("conditions") or []
    for cond in conditions:
        if not _condition_holds(cond, payload):
            _log_execution(rule, event_id, event_key, "conditions_failed")
            return {
                "status": "conditions_failed",
                "rule": rule.pk,
                "event_id": event_id,
            }

    # Fire actions.
    actions = definition.get("actions") or []
    results = [_run_action(a, payload) for a in actions]
    _log_execution(rule, event_id, event_key, "fired", results=results)
    return {
        "status": "fired",
        "rule": rule.pk,
        "event_id": event_id,
        "actions": results,
    }


def _log_execution(rule, event_id, event_key, status, results=None):
    """Write an append-only execution row + audit event. Never throws."""
    from .models import WorkflowRuleExecution  # noqa: PLC0415

    try:
        with transaction.atomic():
            WorkflowRuleExecution.objects.create(
                rule=rule,
                event_id=event_id,
                event_key=event_key,
                status=status,
                result=results if results is not None else [],
            )
    except Exception:
        logger.debug("workflow execution row failed to persist", exc_info=True)
    try:
        AuditLogger().log(
            actor=None,
            action=f"workflow.rule_{status}",
            target_type="workflow_rule",
            target_id=rule.pk,
            metadata={"event_id": event_id, "event_key": event_key},
        )
    except Exception:
        logger.debug("workflow audit logger failed", exc_info=True)


# ---------------------------------------------------------------------------
# Dispatcher — the entry point services call when an event occurs
# ---------------------------------------------------------------------------


def dispatch(event_key: str, payload: dict, *, event_id: str | None = None) -> dict:
    """
    Evaluate every enabled rule whose trigger event matches ``event_key``.

    Best-effort and never load-bearing: callers should wrap this in
    try/except (or use ``dispatch_safe``) so a rule failure can never break
    the triggering business write. Returns a summary.
    """
    event_id = event_id or payload.get("event_id") or uuid.uuid4().hex
    payload = dict(payload)
    payload["event_id"] = event_id
    payload["event_key"] = event_key
    payload["fired_at"] = timezone.now().isoformat()

    rules = WorkflowRule.objects.filter(
        enabled=True, version__definition__events__contains=[event_key]
    ).select_related("version")
    out = []
    for rule in rules:
        result = evaluate_rule(rule, event_key, payload)
        out.append(result)
    return {"event_key": event_key, "event_id": event_id, "rules": out}


def dispatch_safe(event_key: str, payload: dict, *, event_id: str | None = None) -> dict:
    """Like :func:`dispatch` but swallows all errors (audit writer never throws)."""
    try:
        return dispatch(event_key, payload, event_id=event_id)
    except Exception:
        logger.exception("workflow dispatch for %s failed", event_key)
        return {"event_key": event_key, "error": True}
