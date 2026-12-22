"""
Real Monday.com transport (P3 / audit H9).

Configuration comes from the environment (``MONDAY_API_TOKEN``,
``MONDAY_BOARD_ID``, ``MONDAY_WEBHOOK_SECRET``) or, equivalently, Django
settings attributes of the same name — settings win when defined, which is
also how tests configure it. ``flexicash/settings.py`` does not need to
know these names.

Honesty rule: with no token there is no transport. The deterministic
local fake in ``adapters`` is reachable only when
``CONNECTORS_ALLOW_LOCAL_FAKES=1`` is set explicitly (tests/demos);
otherwise callers get a ``not_configured`` refusal, never invented data.
"""

import json
import os
import re

import httpx
from django.conf import settings

from . import framework

MONDAY_API_URL = "https://api.monday.com/v2"
_TIMEOUT = 30.0
_MAX_PAGES = 20


def _config(name: str) -> str:
    if hasattr(settings, name):
        return str(getattr(settings, name) or "").strip()
    return (os.environ.get(name) or "").strip()


def allow_local_fakes() -> bool:
    """Explicit opt-in for the deterministic local connector fakes."""
    if hasattr(settings, "CONNECTORS_ALLOW_LOCAL_FAKES"):
        value = settings.CONNECTORS_ALLOW_LOCAL_FAKES
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    return (os.environ.get("CONNECTORS_ALLOW_LOCAL_FAKES") or "").strip().lower() in (
        "1", "true", "yes", "on")


def monday_token() -> str:
    return _config("MONDAY_API_TOKEN")


def monday_board_id(connector_row=None) -> str:
    """Board id: connector settings_json first, then MONDAY_BOARD_ID."""
    if connector_row is not None:
        board = (connector_row.settings_json or {}).get("board_id")
        if board and str(board) != "b-demo-1":
            return str(board)
        if board and allow_local_fakes():
            return str(board)
    return _config("MONDAY_BOARD_ID")


def monday_webhook_secret() -> str:
    return (_config("MONDAY_WEBHOOK_SECRET")
            or _config("CONNECTORS_INBOUND_WEBHOOK_SECRET"))


def not_configured_error(missing: list[str]) -> framework.ConnectorError:
    return framework.ConnectorError(
        "Monday.com is not configured (missing: "
        + ", ".join(missing) + "). No data was synced.",
        code="not_configured",
        remediation={"action": "configure_env", "system": "monday",
                     "missing": missing})


def monday_status(connector_row=None) -> dict:
    """Connection status for the admin API / UI. Never includes secrets."""
    token = monday_token()
    board = monday_board_id(connector_row)
    missing = []
    if not token:
        missing.append("MONDAY_API_TOKEN")
    if not board:
        missing.append("MONDAY_BOARD_ID")
    if token and board:
        state, transport = "configured", "monday_graphql"
    elif allow_local_fakes():
        state, transport = "local_fake", "local_fake"
    else:
        state, transport = "not_configured", "none"
    status = {
        "system": "monday",
        "label": "Monday.com",
        "state": state,
        "configured": state == "configured",
        "transport": transport,
        "has_api_token": bool(token),
        "board_id": board or None,
        "webhook_secret_configured": bool(monday_webhook_secret()),
        "missing_config": missing if state != "configured" else [],
        "is_authorised": bool(connector_row.is_authorised) if connector_row else False,
        "last_sync_at": connector_row.last_sync_at if connector_row else None,
        "last_sync_result": _last_sync_result(),
    }
    return status


def _last_sync_result() -> dict | None:
    """Latest sync outcome from the audit trail (no extra model needed)."""
    try:
        from communications.models import AuditEvent

        row = (AuditEvent.objects
               .filter(target_type="connector", target_id="monday",
                       action__in=["connector.synced",
                                   "connector.sync_failed"])
               .order_by("-created_at").first())
    except Exception:  # status must render even if audit table is absent
        return None
    if row is None:
        return None
    meta = row.metadata or {}
    if row.action == "connector.sync_failed":
        return {"status": "failed", "at": row.created_at,
                "code": meta.get("code", ""), "detail": meta.get("detail", "")}
    return {"status": "ok", "at": row.created_at,
            "direction": meta.get("direction", ""),
            "entity": meta.get("entity", ""),
            "applied": meta.get("applied"), "skipped": meta.get("skipped"),
            "errors": meta.get("errors")}


# ── GraphQL transport ───────────────────────────────────────────────────────

_PULL_QUERY = """
query ($boardId: [ID!], $cursor: String) {
  boards(ids: $boardId) {
    id
    name
    items_page(limit: 100, cursor: $cursor) {
      cursor
      items {
        id
        name
        updated_at
        group { title }
        column_values {
          id
          text
          value
          type
          column { title }
        }
      }
    }
  }
}
"""

_CREATE_UPDATE = """
mutation ($itemId: ID!, $body: String!) {
  create_update(item_id: $itemId, body: $body) { id }
}
"""

_CHANGE_COLUMNS = """
mutation ($boardId: ID!, $itemId: ID!, $columnValues: JSON!) {
  change_multiple_column_values(board_id: $boardId, item_id: $itemId,
                                column_values: $columnValues) { id }
}
"""

_CREATE_ITEM = """
mutation ($boardId: ID!, $itemName: String!, $columnValues: JSON) {
  create_item(board_id: $boardId, item_name: $itemName,
              column_values: $columnValues) { id }
}
"""


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (title or "").strip().lower()).strip("_")
    return slug


def _graphql(query: str, variables: dict) -> dict:
    token = monday_token()
    if not token:
        raise not_configured_error(["MONDAY_API_TOKEN"])
    headers = {"Authorization": token, "Content-Type": "application/json",
               "API-Version": "2024-10"}
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            resp = client.post(MONDAY_API_URL,
                               json={"query": query, "variables": variables},
                               headers=headers)
    except httpx.TimeoutException as exc:
        raise framework.ConnectorError(
            f"Monday.com request timed out: {exc}", code="connector_error",
            remediation={"action": "retry_sync", "system": "monday"}) from exc
    except httpx.RequestError as exc:
        raise framework.ConnectorError(
            f"Monday.com request failed: {exc}", code="connector_error",
            remediation={"action": "retry_sync", "system": "monday"}) from exc
    code = int(getattr(resp, "status_code", 0) or 0)
    if code in (401, 403):
        raise framework.ConnectorError(
            f"Monday.com rejected the API token (HTTP {code}).",
            code="monday_auth_failed",
            remediation={"action": "configure_env", "system": "monday",
                         "missing": ["MONDAY_API_TOKEN"]})
    if not (200 <= code < 300):
        snippet = (getattr(resp, "text", "") or "")[:200]
        raise framework.ConnectorError(
            f"Monday.com returned HTTP {code}: {snippet}",
            code="connector_error",
            remediation={"action": "retry_sync", "system": "monday"})
    try:
        body = resp.json()
    except Exception as exc:
        raise framework.ConnectorError(
            "Monday.com returned a non-JSON response.",
            code="connector_error",
            remediation={"action": "retry_sync", "system": "monday"}) from exc
    errors = body.get("errors") if isinstance(body, dict) else None
    if errors:
        messages = "; ".join(str(e.get("message", e)) if isinstance(e, dict)
                             else str(e) for e in errors)
        raise framework.ConnectorError(
            f"Monday.com GraphQL error: {messages[:500]}",
            code="connector_error",
            remediation={"action": "retry_sync", "system": "monday"})
    return (body or {}).get("data") or {}


def _pull_board(payload: dict) -> dict:
    board = str(payload.get("board_id") or "") or _config("MONDAY_BOARD_ID")
    if not board or board == "b-demo-1":
        raise not_configured_error(["MONDAY_BOARD_ID"])
    items, cursor = [], None
    for _ in range(_MAX_PAGES):
        data = _graphql(_PULL_QUERY, {"boardId": [board], "cursor": cursor})
        boards = data.get("boards") or []
        if not boards:
            raise framework.ConnectorError(
                f"Monday.com board {board} was not found or is not "
                "visible to this token.", code="connector_error",
                remediation={"action": "configure_env", "system": "monday",
                             "missing": ["MONDAY_BOARD_ID"]})
        page = boards[0].get("items_page") or {}
        for item in page.get("items") or []:
            fields = {}
            if item.get("name"):
                fields["name"] = item["name"]
            for col in item.get("column_values") or []:
                text = col.get("text")
                if text is None or text == "":
                    continue
                title = ((col.get("column") or {}).get("title")
                         or col.get("id") or "")
                key = _slug(title) or str(col.get("id") or "")
                if key:
                    fields[key] = text
            items.append({
                "external_id": str(item.get("id")),
                "group": (item.get("group") or {}).get("title", ""),
                "fields": fields,
                "updated_at": item.get("updated_at"),
            })
        cursor = page.get("cursor")
        if not cursor:
            break
    return {"board_id": board, "items": items}


def _push_update(payload: dict) -> dict:
    board = str(payload.get("board_id") or "") or _config("MONDAY_BOARD_ID")
    if not board or board == "b-demo-1":
        raise not_configured_error(["MONDAY_BOARD_ID"])
    item_id = payload.get("item_id") or payload.get("external_id")
    body = payload.get("body") or payload.get("update_body")
    column_values = payload.get("column_values")
    item_name = payload.get("item_name") or payload.get("name")

    if item_id and column_values:
        data = _graphql(_CHANGE_COLUMNS, {
            "boardId": board, "itemId": str(item_id),
            "columnValues": json.dumps(column_values)})
        changed = data.get("change_multiple_column_values") or {}
        return {"ok": True, "external_id": str(changed.get("id") or item_id)}
    if item_id and body:
        data = _graphql(_CREATE_UPDATE,
                        {"itemId": str(item_id), "body": str(body)})
        created = data.get("create_update") or {}
        return {"ok": True, "external_id": str(item_id),
                "update_id": str(created.get("id") or "")}
    if item_name:
        variables = {"boardId": board, "itemName": str(item_name),
                     "columnValues": (json.dumps(column_values)
                                      if column_values else None)}
        data = _graphql(_CREATE_ITEM, variables)
        created = data.get("create_item") or {}
        return {"ok": True, "external_id": str(created.get("id") or "")}
    # Nothing concrete to push: say so instead of reporting fake success.
    return {"ok": False,
            "error": "monday_push_not_configured: set settings_json "
                     "push_item_id + push_body, push_item_id + "
                     "push_column_values, or push_item_name on the "
                     "Monday connector."}


def monday_http_transport(operation: str, payload: dict) -> dict:
    """Transport seam shape: (operation, payload) -> dict, like the fake."""
    if operation == "pull_board":
        return _pull_board(payload)
    if operation == "push_update":
        return _push_update(payload)
    return {"ok": False, "error": f"unknown operation {operation!r}"}
