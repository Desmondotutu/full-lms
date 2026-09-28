# AviatoLMS — Final Test Report & Defect Log

**Date:** 2026-09-28 · **Scope:** full functional verification, live workflow simulation, and feature hardening of backend, frontend, infrastructure, and E2E flows
**Result: ✅ 363 passed / 0 failed (pytest) · frontend build + tsc green · all major workflows verified in real browser**

---

## 1. Executive summary

Every layer was exercised: the Django test suite (363 tests), live API over HTTP, Celery worker,
Redis cache, PostgreSQL (multi-schema, django-tenants), Vite dev server + `/api` proxy, and the
React UI in a real browser — including a full simulated semester: course creation, offerings,
enrollment with add/drop approval workflow, gradebook scoring, grade calculation/publication,
announcements, and student self-service.

New capability shipped this cycle: **complete identity lifecycle** (self-service password change,
forgot/reset password, admin invitations with email activation) and **TOTP multi-factor
authentication** with single-use recovery codes.

---

## 2. How to run

```bash
# Backend tests (handles WeasyPrint DLL PATH + verifies services are up)
cd flexicash-saas && ./run-tests.sh -q

# Frontend
cd frontend && npm run build && npx tsc -b

# Dev servers
.venv/Scripts/python manage.py runserver 127.0.0.1:8000 --noreload   # backend
cd frontend && npm run dev                                            # Vite :3000, proxies /api → :8000
.venv/Scripts/python -m celery -A flexicash worker -P solo -l info   # Celery (solo pool = Windows-safe)
```

**Windows PATH requirement:** start the Django server with `C:\msys64\mingw64\bin` prepended to
PATH, or WeasyPrint (PDF transcripts) segfaults on the system's ancient GTK2 Pango/HarfBuzz DLLs.
Postgres must run in the foreground (`postgres.exe -D D:\Postgress\data`, port 5433); `pg_ctl` is
broken on this machine (error 487). Redis 7.4+ required (Redis 5 lacks RESP3 for redis-py 8).

Health: `GET /health/` → `{"status":"degraded"}` is expected in dev — db/redis/celery all
`healthy`; "degraded" comes only from `storage: unknown` (no S3 in dev).

---

## 3. Verified defects — all fixed

Severity: 🔴 blocker · 🟠 major · 🟡 moderate

### Backend
| # | Issue | Sev | Fix |
|---|---|---|---|
| B1 | `CACHES` used nonexistent `RedisCacheBackend` + bogus CLIENT_CLASS | 🔴 | `RedisCache`, lowercase options |
| B2 | STORAGES/STATICFILES_STORAGE conflict | 🟠 | unified STORAGES; whitenoise only when not DEBUG |
| B3 | In-process rate limiter + idempotency store — wrong under multi-worker; caused order-dependent test 429s | 🟠 | moved to shared cache (atomic add/incr fixed window; cache-TTL idempotency), fail-open |
| B4 | `drf_spectacular` missing → /api/docs/ 500 | 🟡 | added to SHARED_APPS |
| B5 | Permissions-Policy blocked microphone (SpeakingTest dead) | 🟠 | `microphone=(self)` |
| B6 | TenantNotFoundRedirectMiddleware swallowed POSTs, hardcoded https | 🔴 | rewritten: GET/HEAD/OPTIONS only; skips /api/, /health/, /static/ etc. |
| B7 | Anon throttle 60/hr shared Redis → cross-suite 429s | 🟡 | conftest clears cache + legacy in-process state per test |
| B8 | TenantSerializer `created_at` FieldError; ordering on nonexistent field | 🟠 | `onboarding_completed_at`; order by `id` |
| B9 | WeasyPrint segfault (system GTK2 DLLs) | 🟠 | mingw64 PATH precedence (run-tests.sh); server must be started with it |

### Frontend
| # | Issue | Sev | Fix |
|---|---|---|---|
| F1 | Type-only import as value — build broken | 🔴 | `import { type PaginatedResponse }` |
| F2–F4 | Unused imports, wrong dashboard union — TS blockers | 🟡 | removed/widened |
| F5 | SpeakingTest countdown in `useState` initializer — never runs | 🟠 | `useEffect` + cleanup |
| F6 | Modal: no dialog role/focus trap/restore | 🟠 | full a11y rewrite |
| F7 | SRS Modal missing required props | 🟡 | fixed |
| F8 | 108× `text-neutral-400` primary text — WCAG 1.4.3 fail | 🟡 | → `neutral-500` (kept 2 disabled/placeholder uses) |
| F9 | **Admin forms submitted empty strings** → DRF 400 on optional choice fields (e.g. enrollment_source); found in live workflow test | 🟠 | strip empty values from payload + client-side required validation (generic fix for all admin forms) |
| F10 | Offerings table "undefined undefined" — renderers assumed nested objects; API returns flat `course_code`/`term_name` | 🟡 | renderers rewritten + Schedule/Location columns added |

(F11 "stale lists after create" was a phantom — invalidation is correct; it was F9's failure.)

### Environment (documented in run-tests.sh)
Foreground Postgres (pg_ctl crash 487) · Redis 7.4 at D:\DevServices\redis7 · mingw64 PATH for
WeasyPrint · Celery `-P solo` on Windows.

---

## 4. New features shipped & verified

### Identity lifecycle (backend + UI, 21 tests)
- `POST /api/auth/change-password/` — verifies current password, enforces validators, keeps session, audited
- `POST /api/auth/forgot-password/` + `/reset-password/` — stateless single-use tokens
  (`PasswordResetTokenGenerator`), anti-enumeration (identical response for unknown emails), tenant-aware email links
- `POST /api/auth/invite-user/` (RBAC-guarded) + `/accept-invitation/` — inactive user with
  unusable password → emailed activation link → sets password, verifies email, signs in; re-invite of stale accounts; 409 on active users
- Admin UI: **✉ Invite User** dialog on Users tab (verified full loop in browser)
- SPA pages: ForgotPassword, ResetPassword, AcceptInvite + "Forgot password?" on Login
- Email links rebuilt from request host (tenant subdomain-aware); DEBUG swaps :8000→:3000
- Settings: `FRONTEND_URL`; audit action `USER_INVITED`

### TOTP MFA (10 tests, verified end-to-end in browser)
- django-otp + TOTP/static plugins. **Device tables are tenant-scoped** (registered in
  SHARED_APPS *and* TENANT_APPS) because they FK the per-schema user table — public-only
  registration breaks FK integrity, the key django-tenants gotcha
- `POST /api/auth/mfa/setup|activate|verify|disable`, `recovery/regenerate`, `GET status`
- Setup returns QR data-URL (qrcode) + manual secret; activate returns 8 single-use recovery
  codes **once**; verify accepts TOTP or recovery code; disable is password-gated
- Login sets `mfa_pending` + returns `mfa_required`; `MFAEnforcementMiddleware` blocks all other
  /api/ paths with a 403 problem-detail until verified (/me, /logout, /csrf, MFA endpoints stay open)
- Audit: MFA_ENROLLED, MFA_VERIFIED, mfa.disabled
- UI: Login two-factor step; Profile **MFA card** (QR enrollment, one-time recovery display, disable)

### django-otp API notes (v1.7.3)
`TOTPDevice(user, name, digits, tolerance)` — no `valid_window` kwarg; recovery tokens via
`random_number_token(8)` (no `StaticToken.generate_value`); no `django_otp.backends` module —
ModelBackend alone is correct here.

---

## 5. Live workflow simulation (browser, demo tenant)

Course **AVN101 Aviation Fundamentals** → offering §02 (Fall 2026, instructor, cap 35, MWF 09:00–10:30)
→ components Quiz 1 (20/10%) + Midterm (100/40%) + Final (100/50%) = 100% → student **Maria Chen**
created via UI and enrolled → scores 18/84/91 → grade record calculated **88.10 → B** (math verified:
.90×10 + .84×40 + .91×50) → **published**. Student **John Doe** self-enrolled via Catalog → pending
add request → **deadline rule fired** ("Add deadline passed 2026-09-10") → term deadline extended →
approved → enrollment active. Announcement drafted → published → visible to students read-only.
Student exports: transcript PDF (real 9.8KB PDF), grades CSV. RBAC held throughout; tenant isolation
held throughout; 3 browser sessions (superadmin, tenant admin, students) exercised.

---

## 6. Test accounts (current)

| Account | Password | Schema/Host |
|---|---|---|
| superadmin@aviatolms.com | `Turquoise#82Lamp` (changed during reset-flow test) | public / localhost |
| admin@demouniversity.edu | `admin123` | demo / demo.localhost — **MFA enabled**: TOTP device enrolled; recovery codes in test log |
| sofia.reyes@demouniversity.edu | `Harbor#63Violet` | demo — **MFA enabled** (recovery codes displayed in test run) |
| maria.chen@demouniversity.edu | `Student#2026` | demo |
| student@demouniversity.edu | `Sunrise#48Dune` | demo |
| invited.tester@aviatolms.com | `Cobalt#77Falcon` | public |

---

## 7. Not covered / remaining roadmap

- OIDC/SAML SSO (mozilla-django-oidc) — next in the acceptance-roadmap order
- i18n scaffold (django-pl + i18next) with one proof locale; WCAG audit → VPAT/EN 301 549 statement
- GDPR/FERPA DSAR endpoints (per-user export/erasure), per-tenant retention policies
- LTI 1.3 platform role, QTI/Common Cartridge import, webhooks + API keys
- Playwright suite run + Locust baseline; S3 storage config; git remote/CI green run
