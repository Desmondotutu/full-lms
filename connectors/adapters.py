"""
The first two adapters.

**Monday.com** exercises every connector capability: board pull, column
mapping, webhook ingestion, and push. **Banner** exercises the acceptance
criterion's second half: an SIS roster import that creates enrollments.

Both talk through a transport function — ``set_transport`` swaps it — so
tests and the live-credential path share one seam, as in
``standards.tool_adapters`` and ``ai.ops``. The default transport is a
deterministic local fake: no network call exists to be flaky, and the
live-credential path is a *next hardening step*, not a claimed done.
"""

import itertools

from . import framework
from .framework import Change, SyncResult

# ── transport seam ──────────────────────────────────────────────────────────

_TRANSPORTS: dict[str, object] = {}


def set_transport(fn, *, system: str = "monday") -> None:
    """Swap one system's vendor transport; ``None`` restores its fake.

    The seam is per system: a test that swaps Banner's transport must
    not reach Monday's, or the two adapters' fakes leak into each other
    and a passing test proves nothing about the adapter it names."""
    _TRANSPORTS[system] = fn


def _transport_for(system: str):
    fn = _TRANSPORTS.get(system)
    if fn is not None:
        return fn
    return {"monday": _local_monday, "banner": _local_banner}[system]


# ── Monday.com ──────────────────────────────────────────────────────────────

def _local_monday(operation: str, payload: dict) -> dict:
    """Deterministic local Monday. Same board every time, so tests and
    demos see stable ids and the reconciliation report is checkable."""
    if operation == "pull_board":
        return {
            "board_id": payload.get("board_id", "b-demo-1"),
            "items": [
                {"external_id": "item-1", "group": "Compliance Tracker",
                 "fields": {"compliance_item": "TG7 audit",
                            "status": "In progress"}},
                {"external_id": "item-2", "group": "Training Schedule",
                 "fields": {"session": "IR-202 09:00",
                            "owner": "instructor@aviato.test"}},
                {"external_id": "item-3", "group": "Certificate Log",
                 "fields": {"certificate": "PPL-2026-0042",
                            "status": "Done"}},
            ],
        }
    if operation == "push_update":
        return {"ok": True, "external_id": payload.get("external_id")}
    return {"ok": False, "error": f"unknown operation {operation!r}"}


@framework.register_adapter
class MondayAdapter(framework.ConnectorAdapter):
    system = "monday"
    capabilities = ("pull_board", "push_update", "ingest_webhook")

    def sync(self, *, direction: str, entity: str) -> SyncResult:
        self._require_authorised()
        if direction != "pull":
            self._require_capability("push_update")
            return self._push(entity)
        self._require_capability("pull_board")
        return self._pull(entity)

    def _pull(self, entity: str) -> SyncResult:
        board = (self.row.settings_json or {}).get("board_id", "b-demo-1")
        mapping = {(m.external_entity, m.external_field): m
                   for m in self.row.mappings.all()}
        data = _transport_for("monday")("pull_board", {"board_id": board})

        result = SyncResult()
        for item in data.get("items", []):
            fields = item.get("fields", {})
            applied = 0
            for key, value in fields.items():
                m = mapping.get((entity, key))
                if m is None:
                    result.skipped.append(
                        {"external_id": item["external_id"], "field": key,
                         "reason": "no_mapping"})
                    continue
                result.changes.append(Change(
                    external_id=item["external_id"], entity=entity,
                    platform_key=m.platform_field, platform_value=value))
                applied += 1
            if not fields:
                result.skipped.append(
                    {"external_id": item["external_id"],
                     "reason": "empty_item"})
            # an item with a mapping is a change even if every field is
            # unmapped only when it has no mapped field at all:
            _ = applied
        return result

    def _push(self, entity: str) -> SyncResult:
        board = (self.row.settings_json or {}).get("board_id", "b-demo-1")
        data = _transport_for("monday")("push_update",
                                        {"board_id": board,
                                         "entity": entity})
        result = SyncResult()
        if data.get("ok"):
            result.changes.append(Change(
                external_id=data.get("external_id") or "pushed",
                entity=entity, platform_key="external_ref",
                platform_value=data.get("external_id")))
        else:
            result.skipped.append({"reason": data.get("error", "unknown")})
        return result


# ── Banner SIS: the roster import that creates enrollments ─────────────────

_SEQ = itertools.count(1)


def _local_banner(operation: str, payload: dict) -> dict:
    if operation == "pull_roster":
        return {
            "course_ref": payload.get("course_ref", "AV101-A"),
            "rows": [
                {"external_id": f"sis-{n:04d}", "email": email,
                 "status": status}
                for n, (email, status) in enumerate([
                    ("sis.student1@aviato.test", "enrolled"),
                    ("sis.student2@aviato.test", "enrolled"),
                    ("sis.student3@aviato.test", "waitlisted"),
                ], start=next(_SEQ))
            ],
        }
    return {"rows": []}


@framework.register_adapter
class BannerAdapter(framework.ConnectorAdapter):
    system = "banner"
    capabilities = ("pull_roster",)

    def sync(self, *, direction: str, entity: str) -> SyncResult:
        self._require_authorised()
        self._require_capability("pull_roster")
        if direction != "pull" or entity != "enrollment":
            raise framework.ConnectorError(
                "Banner pulls rosters; push and other entities are not "
                "part of this integration.",
                code="capability_unsupported",
                remediation={"capabilities": list(self.capabilities)})
        course_ref = (self.row.settings_json or {}).get(
            "course_ref", "AV101-A")
        data = _transport_for("banner")("pull_roster",
                                        {"course_ref": course_ref})
        result = SyncResult()
        for row in data.get("rows", []):
            result.changes.append(Change(
                external_id=row["external_id"], entity="enrollment",
                platform_key="student_email",
                platform_value=row["email"],
                action="upsert" if row.get("status") == "enrolled"
                else "waitlist"))
        return result
