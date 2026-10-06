# Cutover Plan — Unification Program Go-Live

The plan for taking a pilot tenant from staging to production with the full
upgrade stack (Phases 0–5). The mechanical tenant-migration procedure —
backups, restore, schema verification — lives in
[pilot-migration-playbook.md](pilot-migration-playbook.md) and is **not**
repeated here. This document is the program-level sequence: what must be
true, in what order, and what to do when it is not.

## 0. Preconditions (all must be green)

- [ ] **Nightly gate**: `./nightly-tests.sh` fully green on the release
      commit (seed → truncate → run; the burst counters need Redis flushed
      and the demo tenant re-seeded — the script handles this; a bare
      `pytest tests/` does not and will flake).
- [ ] **Migrations**: `manage.py makemigrations --check` reports no
      pending model changes; `migrate_schemas --tenant` applied to the
      target tenant (incl. `connectors 0001-0002`, `ai 0008`,
      `aviation 0008`, `mcp 0001`).
- [ ] **Frontend gates**: `npx tsc -b` clean, `npx oxlint` clean,
      `npm run build` succeeds, i18n check passes.
- [ ] **UAT**: every scenario in [UAT-SCRIPT.md](UAT-SCRIPT.md) signed off.
- [ ] **Evidence**: ISO catalogue and pen-test plan acknowledged by the
      security owner. Certification and the external pen test remain
      **operator actions** — schedule them; go-live does not wait for the
      certificate, it waits for the acknowledgement and the staging
      findings to be dispositioned.
- [ ] **Flags**: the pilot flags exist and are **off** in production
      (`mcp.server`, the Sprint 24 trio). Enabling is a post-cutover
      decision per tenant, not a deploy step.

## 1. Go-live sequence (per tenant)

| Step | Action | Owner | Verification |
|---|---|---|---|
| 1 | Announce freeze window to tenant users | PM | comms template, playbook §8 |
| 2 | Final `backup_tenant` (checksum + PGP) | SRE | manifest entry |
| 3 | Apply tenant migrations | SRE | `migrate_schemas --tenant` output |
| 4 | Seed demo-independent config: flags dark, providers empty | Admin | feature-flag list; `/api/ai-providers/` empty |
| 5 | Deploy release build | SRE | version endpoint / release notes |
| 6 | Smoke test: login, one course view, one certificate verify, `/api/docs/` reachable | QA | screenshots into the run log |
| 7 | Enable the tenant's chosen flags **one at a time** | Admin | each enablement is its own audit line |
| 8 | Unfreeze; monitor error budget + provider health panel for 48 h | SRE | SLO dashboard, `/api/ai/provider-health/` |

## 2. Rollback

- **Code**: redeploy the previous release; the schema additions are
  additive (new tables, new nullable columns) — the previous code ignores
  them. No destructive migration exists in sprints 21–26.
- **Data**: `restore_tenant` from the step-2 backup. Recovery point: the
  freeze window. Recovery time: the playbook's 15–45 min per tenant.
- **Flags**: every new capability can be turned off independently and
  immediately — flag-off is the first rollback, redeploys are the second.

## 3. What is explicitly NOT in this cutover

1. **Live connector credentials.** Monday.com and the SIS adapters ship
   with deterministic local transports. Wiring real credentials is a
   post-cutover hardening task with its own workshop
   ([MONDAY-INTEGRATION.md](../integrations/MONDAY-INTEGRATION.md) §4).
2. **ISO 27001 certification and the external penetration test.** Planned,
   scoped, evidenced — executed by humans with certification bodies and
   test firms
   ([ISO-27001-EVIDENCE.md](../compliance/ISO-27001-EVIDENCE.md),
   [PEN-TEST-PLAN.md](../compliance/PEN-TEST-PLAN.md)).
3. **Outbound webhook dispatch.** The catalog and inbound ingest are live;
   subscription dispatch is the documented next step
   ([WEBHOOK-EVENT-CATALOG.md](../integrations/WEBHOOK-EVENT-CATALOG.md)).
4. **AI provider live keys.** The tenant brings keys after cutover; the
   health panel and rotation desk are waiting for them.

## 4. Day-2 checklist (first week)

- [ ] Nightly gate green on production build for 7 consecutive nights
- [ ] No `adapter_missing` (502) in logs — a connector was called without
      its adapter
- [ ] AI provider error rates < 5% on the health panel
- [ ] Zero unresolved MCP approval requests older than 24 h
- [ ] Audit trail sampled: exports, anchors, flag changes present
- [ ] TEST_FINDINGS.md updated with any gate flakes observed during
      cutover weekend
