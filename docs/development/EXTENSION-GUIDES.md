# Extension Guides — Adding to the Platform Without Forking It

Four extension seams cover the upgrade program's surfaces. Each follows the
same shape: **a registry, a thin adapter, loud refusals, and an audit line.**
If a change you are making cannot be expressed through one of these seams, it
is probably a core change — say so in review rather than working around it.

## 1. Add an AI provider (Phase 4 Sprint 23 seam)

File: `ai/provider_config.py`, `ai/services.py`, optionally `ai/keys_service.py`.

1. **Config.** Add a `ProviderConfig` to `PROVIDER_CONFIGS` — key/URL from
   env vars with safe defaults, and a `region` matching the vendor's hosted
   locus (region pinning in `ai/hardening.py` then applies unchanged).
2. **Wire format.** Does the vendor speak OpenAI's chat-completions format?
   Add its name to `OPENAI_COMPATIBLE_PROVIDERS` and you are done —
   `create_backend` rides `OpenAIBackend` and *requires* a `base_url`.
   Otherwise write a backend: subclass `AIProviderBackend`, implement
   `_call_api(prompt, input_content, **kwargs) -> (text, request_id)` and
   `count_tokens(text)`. Forgetting `count_tokens` fails at import time —
   the base class is abstract on purpose.
3. **Registry entry.** Add the `ModelInfo` (pricing, context, capabilities)
   so `/api/ai/model-options/` can offer it.
4. **Tests.** Follow `tests/ai/test_sprint23_providers.py`: factory resolves
   the right class, missing key/URL is a loud refusal, registry entry
   resolves via `get_model_info`. No live calls — the transport is
   monkeypatched.
5. **Keys.** Multi-key load balancing, rotation and health recording come
   free via `ai/keys_service.py`; the health panel shows any provider with
   recorded probes automatically.

## 2. Add an external-system connector (Sprint 22 seam)

File: `connectors/framework.py`, `connectors/adapters.py`, `connectors/models.py`.

1. **Enum + registration.** Add the system to `ExternalConnector.System`, then
   write an adapter class and `register_adapter(MyAdapter)` at import time.
2. **Adapter contract.** Implement `capabilities` and a `sync(direction,
   entity)` returning `SyncResult(changes=[Change(...)], skipped=[...])`.
   A `Change` is one normalised row — vendor vocabulary is removed inside
   the adapter, never leaks into `services.apply_sync`.
3. **Transport seam.** Never call the vendor from the adapter body directly;
   go through `set_transport(fn, *, system="<name>")` /
   `_transport_for(system)`. The default is a deterministic local fake
   (see `_local_monday`), so tests and demos work with no credentials, and
   a live-credential transport is a later, contained swap.
4. **Refusals.** Raise `NotAuthorised`, `CapabilityUnsupported` or
   `ConnectorError` — the API layer translates them into the standard
   envelope (403 names the vendor, 400 lists capabilities, 502
   `adapter_missing`). Never return a bare failure; the reconciliation
   report (`applied/skipped/errors`) is the deliverable — **no silent
   drops**.
5. **Tests.** `tests/connectors/test_connectors.py` is the pattern:
   applied+skipped+errors must equal the field count, ingest is idempotent
   on delivery id, roster import reports unmatched emails.

## 3. Add an MCP tool (Sprint 21 seam)

File: `mcp/tools.py`, `mcp/registry.py`.

1. Define a handler `def tool_name(user, params) -> dict` and register it
   with `Tool(name=…, description=…, permission=Permission.X, handler=…,
   params={...}, mutates=False)`.
2. `params` is the schema of what the handler needs; `_require_params`
   **refuses smuggled args** — an LLM cannot pass parameters the schema does
   not declare.
3. `mutates=True` routes the call through the human approval desk
   (`mcp/approvals_api.py`): the decision requires `tenant.manage` *and* the
   tool's own permission, and the handler runs as the requesting agent's
   principal.
4. Every call is rate-limited, RBAC-checked, and audited before it runs.
   Follow `tests/mcp/test_mcp_server.py` — including the "staff gate above
   the flag" test: students hold `course.view`, which is exactly why the
   door is `is_staff` above the flag.

## 4. Add an outbound webhook event (Sprint 20/22 seam)

File: `connectors/services.py`.

1. Append `(key, description)` to `OUTBOUND_EVENTS` and bump the schema
   version only if an existing field's meaning changes. The contract is
   **fields added, never removed**; `sync_outbound_catalog` mirrors the list
   into `WebhookEventDefinition` for the admin.
2. Emit via the ingest/emit helpers in `connectors/services.py` — payloads
   carry the platform ids a subscriber needs to reconcile, and delivery is
   idempotent on `X-Delivery-Id`.
3. Test the payload shape, not the transport: a subscriber integrates
   against the catalog document (`docs/integrations/WEBHOOK-EVENT-CATALOG.md`)
   plus the schema version, and that pair must not drift silently.

## The house rules every extension inherits

- **Flags ship dark.** A new capability is seeded `enabled=False` and its
  enabling is a per-tenant decision (see `_seed_mcp` / `_seed_sprint24`).
- **Audits before effects.** If the action is worth doing, it is worth an
  `AuditLogger` line — with the nullable-actor path for system actions.
- **Refusals are loud and specific.** A 400 that lists the valid choices, a
  403 that names the missing permission, a 502 that says which adapter is
  missing. A vague refusal is a support ticket generator.
- **The nightly gate is the contract.** `./nightly-tests.sh` is the single
  regression gate: seed → truncate → run. New tests join the gate or they
  do not exist.
