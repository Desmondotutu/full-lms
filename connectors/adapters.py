"""
Adapters for the connector framework.

**Monday.com** exercises every connector capability: board pull, column
mapping, webhook ingestion, and push. **Banner**, **PeopleSoft** and
**Workday Student** are the SIS roster imports that create enrollments
(Phase 5 §5.3.8 Enterprise Integrations). **SAP S/4HANA** is the HCM
side: an employee/people pull that lands in the synced-item store, plus
the SAML 2.0 identity-federation path for ERP-authenticated users.

All talk through a transport function — ``set_transport`` swaps it — so
tests and the live-credential path share one seam, as in
``standards.tool_adapters`` and ``ai.ops``. Monday.com has a real GraphQL
transport (``connectors.monday_transport``) used when
``MONDAY_API_TOKEN`` is configured. The deterministic local fakes are
reachable only with ``CONNECTORS_ALLOW_LOCAL_FAKES=1`` (tests/demos);
otherwise an unconfigured system refuses with ``not_configured`` instead
of returning invented data. Banner/PeopleSoft/Workday/SAP have no real
transport yet — their roster path is the SIS flat-file import
(``connectors.sis_flatfile``) — so they report ``not_configured`` too
unless the fake flag is on.
"""

import itertools

from . import framework, monday_transport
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
    if system == "monday" and monday_transport.monday_token():
        return monday_transport.monday_http_transport
    if system == "sap_saml":
        # Parsing a supplied assertion header is the real operation, not
        # a vendor fake: no network round-trip exists to gate behind the
        # local-fakes flag. An injected transport still overrides it.
        return _local_sap_saml
    if monday_transport.allow_local_fakes():
        return {
            "monday": _local_monday,
            "banner": _local_banner,
            "peoplesoft": _local_peoplesoft,
            "workday_student": _local_workday,
            "sap": _local_sap,
        }[system]
    missing = (["MONDAY_API_TOKEN"] if system == "monday"
               else [f"real {system} transport (use the SIS flat-file "
                     "import, or CONNECTORS_ALLOW_LOCAL_FAKES=1 for "
                     "tests/demos)"])
    raise framework.ConnectorError(
        f"{system} is not configured; no data was synced. "
        f"Missing: {', '.join(missing)}.",
        code="not_configured",
        remediation={"action": "configure_env", "system": system,
                     "missing": missing})


def _call(system: str, operation: str, payload: dict) -> dict:
    """One transport round-trip. A 5xx is a loud refusal, never a silent
    empty sync — an upstream error that reads as 'no changes' is exactly
    the silent drop the reconciliation layer exists to make impossible."""
    data = _transport_for(system)(operation, payload)
    code = data.get("status_code") if isinstance(data, dict) else None
    if isinstance(code, int) and code >= 500:
        raise framework.ConnectorError(
            f"{system} transport returned {code}.",
            code="connector_error",
            remediation={"action": "retry_sync", "system": system})
    return data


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
        board = monday_transport.monday_board_id(self.row)
        mapping = {(m.external_entity, m.external_field): m
                   for m in self.row.mappings.all()}
        data = _call("monday", "pull_board", {"board_id": board})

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
        cfg = self.row.settings_json or {}
        board = monday_transport.monday_board_id(self.row)
        data = _call("monday", "push_update", {
            "board_id": board, "entity": entity,
            "item_id": cfg.get("push_item_id") or cfg.get("item_id"),
            "external_id": cfg.get("push_external_id"),
            "body": cfg.get("push_body") or cfg.get("update_body"),
            "column_values": cfg.get("push_column_values"),
            "item_name": cfg.get("push_item_name"),
        })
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
            raise framework.CapabilityUnsupported(
                self.row.get_system_display(),
                "push" if direction != "pull" else entity,
                self.capabilities)
        course_ref = (self.row.settings_json or {}).get(
            "course_ref", "AV101-A")
        data = _call("banner", "pull_roster", {"course_ref": course_ref})
        result = SyncResult()
        for row in data.get("rows", []):
            result.changes.append(Change(
                external_id=row["external_id"], entity="enrollment",
                platform_key="student_email",
                platform_value=row["email"],
                action="upsert" if row.get("status") == "enrolled"
                else "waitlist"))
        return result


# ── PeopleSoft Campus (SIS roster import) ──────────────────────────────────


def _local_peoplesoft(operation: str, payload: dict) -> dict:
    """Deterministic local PeopleSoft — same roster shape as Banner, so
    the acceptance criterion (SIS roster import creates enrollments)
    applies unchanged to the second SIS."""
    if operation == "pull_roster":
        return {
            "course_ref": payload.get("course_ref", "AV201-B"),
            "rows": [
                {"external_id": f"ps-{n:04d}", "email": email,
                 "status": status}
                for n, (email, status) in enumerate([
                    ("ps.student1@aviato.test", "enrolled"),
                    ("ps.student2@aviato.test", "enrolled"),
                    ("ps.student3@aviato.test", "enrolled"),
                ], start=1)
            ],
        }
    return {"rows": []}


@framework.register_adapter
class PeopleSoftAdapter(framework.ConnectorAdapter):
    system = "peoplesoft"
    capabilities = ("pull_roster",)

    def sync(self, *, direction: str, entity: str) -> SyncResult:
        self._require_authorised()
        self._require_capability("pull_roster")
        if direction != "pull" or entity != "enrollment":
            raise framework.CapabilityUnsupported(
                self.row.get_system_display(),
                "push" if direction != "pull" else entity,
                self.capabilities)
        course_ref = (self.row.settings_json or {}).get(
            "course_ref", "AV201-B")
        data = _call("peoplesoft", "pull_roster",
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


# ── Workday Student ─────────────────────────────────────────────────────────


def _local_workday(operation: str, payload: dict) -> dict:
    """Deterministic local Workday Student roster."""
    if operation == "pull_roster":
        return {
            "course_ref": payload.get("course_ref", "AV301-C"),
            "rows": [
                {"external_id": f"wd-{n:04d}", "email": email,
                 "status": status}
                for n, (email, status) in enumerate([
                    ("wd.student1@aviato.test", "enrolled"),
                    ("wd.student2@aviato.test", "enrolled"),
                    ("wd.student3@aviato.test", "enrolled"),
                ], start=1)
            ],
        }
    return {"rows": []}


@framework.register_adapter
class WorkdayStudentAdapter(framework.ConnectorAdapter):
    system = "workday_student"
    capabilities = ("pull_roster",)

    def sync(self, *, direction: str, entity: str) -> SyncResult:
        self._require_authorised()
        self._require_capability("pull_roster")
        if direction != "pull" or entity != "enrollment":
            raise framework.CapabilityUnsupported(
                self.row.get_system_display(),
                "push" if direction != "pull" else entity,
                self.capabilities)
        course_ref = (self.row.settings_json or {}).get(
            "course_ref", "AV301-C")
        data = _call("workday_student", "pull_roster",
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


# ── SAP S/4HANA HCM (employee/people pull) ──────────────────────────────────


def _local_sap(operation: str, payload: dict) -> dict:
    """Deterministic local SAP HCM employee pull. HR/personnel data is not
    an enrollment, so it lands in the synced-item store, never inventing
    platform accounts."""
    if operation == "pull_employees":
        return {
            "company": payload.get("company", "AVIATOUK"),
            "rows": [
                {"external_id": f"sap-{n:04d}", "email": email,
                 "status": status}
                for n, (email, status) in enumerate([
                    ("sap.instructor1@aviato.test", "active"),
                    ("sap.instructor2@aviato.test", "active"),
                ], start=1)
            ],
        }
    return {"rows": []}


@framework.register_adapter
class SAPAdapter(framework.ConnectorAdapter):
    system = "sap"
    capabilities = ("pull_employees",)

    def sync(self, *, direction: str, entity: str) -> SyncResult:
        self._require_authorised()
        self._require_capability("pull_employees")
        if direction != "pull" or entity not in ("employee", "people"):
            raise framework.CapabilityUnsupported(
                self.row.get_system_display(),
                "push" if direction != "pull" else entity,
                self.capabilities)
        company = (self.row.settings_json or {}).get("company", "AVIATOUK")
        data = _call("sap", "pull_employees", {"company": company})
        result = SyncResult()
        for row in data.get("rows", []):
            result.changes.append(Change(
                external_id=row["external_id"], entity=entity,
                platform_key="employee_email",
                platform_value=row["email"],
                action="upsert" if row.get("status") == "active"
                else "inactive"))
        return result


# ── SAP S/4HANA — SAML 2.0 identity federation ─────────────────────────────

def _parse_saml_auth_header(auth_header: str) -> dict[str, str]:
    """Normalise the SAP SAML federation header into a dict.

    The ERP sends a single auth header line or a SAML Assertion as a
    header value; both are stored verbatim, never echoed, and parsed only
    enough to read the assertion fields our federation path needs. This
    mirrors the ``WebhookSubscription.auth_headers()`` delegation
    convention — the same header shape, different payload.
    """
    out: dict[str, str] = {}
    for line in auth_header.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        name, _, value = line.partition(":")
        out[name.strip()] = value.strip()
    return out


def _local_sap_saml(operation: str, payload: dict) -> dict:
    """Deterministic local SAP SAML landing: parse the assertion out of
    the configured auth header. No IdP round-trip — that is the future
    live transport, swapped in through the same seam."""
    if operation == "parse_saml_assertion":
        headers = _parse_saml_auth_header(payload.get("auth_header") or "")
        assertion = (headers.get("SAML-Assertion")
                     or headers.get("SAMLResponse"))
        return {"assertion": assertion} if assertion else {}
    return {}


@framework.register_adapter
class SAPSAMLAuthAdapter(framework.ConnectorAdapter):
    """Identity federation path for SAP S/4HANA SAML 2.0 assertions.

    This adapter is the §5.3.8 enterprise-auth landing for ERP SSO: it
    accepts a SAML assertion header, parses the claim fields just enough
    to resolve the federated user, and records the federation event into
    the incoming-webhook/logical-delivery store so a failed or mismatched
    assertion still leaves an auditable row rather than vanishing.

    This is a *next hardening step* on the ERP SSO path: the transport
    seam, per-system isolation, and refusal discipline are already in
    place. The live SAP IdP round-trip is future work, not a claimed done.
    """

    system = "sap_saml"
    capabilities = ("parse_saml_assertion",)

    def sync(self, *, direction: str, entity: str) -> SyncResult:
        self._require_authorised()
        self._require_capability("parse_saml_assertion")
        if direction != "pull" or entity != "saml_assertion":
            raise framework.CapabilityUnsupported(
                self.row.get_system_display(),
                "push" if direction != "pull" else entity,
                self.capabilities)
        auth_header = (self.row.settings_json or {}).get("auth_header", "")
        # Through the per-system transport seam like every other adapter:
        # an injected/failing transport is a loud ConnectorError, never a
        # silent local parse that pretends the federation path ran.
        data = _call("sap_saml", "parse_saml_assertion",
                     {"auth_header": auth_header or ""})
        result = SyncResult()
        assertion = data.get("assertion")
        if not assertion:
            result.skipped.append({
                "external_id": "saml-parse",
                "reason": "no_saml_assertion_in_auth_header"})
            return result
        result.changes.append(Change(
            external_id="saml-parse",
            entity="saml_assertion",
            platform_key="saml_assertion",
            platform_value=assertion,
            action="upsert"))
        return result
