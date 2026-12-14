# AviatoLMS / UTOP — Platform Build

Django (DRF) backend + React/Vite frontend for the Unified Training Operations
Platform: an aviation training centre LMS covering courses, scheduling,
simulator sessions, examinations & certification, QMS, hospitality, inventory
and platform services, plus a workflow engine.

## Where the documentation lives

The specification is **not** kept in this repository. It lives one level up, in
[`../docs`](../docs), and [`../docs/00-index/README.md`](../docs/00-index/README.md)
is the entry point:

| Folder | Contents |
|---|---|
| `../docs/00-index` | Package README and `MASTER-INDEX.md` (the document map) |
| `../docs/01-architecture` | Architecture and RBAC |
| `../docs/02-features` | Feature specs and the Blackboard parity checklist |
| `../docs/03-specs` | Module specifications |
| `../docs/04-operations` | SDLC, deployment runbook, risk register |
| `../docs/05-training` | Operator, instructor and student guides |
| `../docs/06-compliance` | Security spec, audits, ISO 27001 evidence |
| `../docs/07-integrations` | CRM/webhook/connector references |
| `../docs/08-reference` | API documentation and indexes |
| `../docs/09-plans` | Task design and implementation plan |
| `../docs/10-progress` | Progress and verification records |

Read `../docs/00-index/README.md` first: it states which documents are final,
which decisions are still open, and the order of authority between documents.

## Running the project

Backend (from this directory):

```bash
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

Frontend (from `frontend/`):

```bash
npm install
npm run dev      # http://127.0.0.1:3000
```

## End-to-end tests

The Playwright suite runs against a production build, not the dev server:

```bash
cd frontend
npm run test:e2e
```

That builds the app (`vite build --mode e2e`) into `frontend/dist-e2e`, then
Playwright starts `vite preview` on :3000 and a multi-worker `uvicorn` backend
on :8000. Both servers take the ports themselves, so stop `npm run dev` and
`runserver` first. `npm run test:e2e` checks both ports first and stops with a
message if one is busy. To iterate, build once and run `npx playwright test`
(this skips the port check).

The suite uses 4 workers by default. On a smaller machine, set `E2E_WORKERS`.
The backend gets the same count:

```bash
E2E_WORKERS=2 npm run test:e2e
```

The local PostgreSQL allows 30 connections, so 27 are usable. A 4-worker run
peaks at 8 connections. When you raise `E2E_WORKERS`, watch the limit of 30,
not 100.

CI runs the same suite in the `e2e` job of `.github/workflows/ci.yml`. That job
starts Postgres and Redis, runs the migrations and `seed_tenant_data`, then runs
the specs with `E2E_WORKERS=2`.
