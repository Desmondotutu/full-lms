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
# (optional, for SSO e2e) fake OIDC IdP:  .venv/Scripts/python scripts/dev_idp.py   # :9000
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

### OIDC SSO — per-tenant (24 tests, verified end-to-end in browser)

- **Hand-rolled relying party** (requests + PyJWT + cryptography) instead of
  mozilla-django-oidc: per-tenant IdP config needs request-scoped settings
  anyway, and this keeps the dependency tree at zero new packages.
- `SsoConfig` (accounts/models/sso_config.py) is a **schema-local singleton**
  — the table exists in public + every tenant schema (same registration
  pattern as the django-otp device tables); the row in the current schema is
  that tenant's IdP config. No FK to tenants.Tenant (unresolvable during
  tenant-schema migrations).
- Endpoints: `GET /api/auth/sso/begin/` (state+nonce in session, 10-min TTL,
  tenant-bound), `GET/POST /api/auth/sso/callback/` (code exchange + full ID
  token validation: JWKS signature, iss/aud/exp/nbf/nonce/azp),
  `GET/PUT /api/auth/sso/config/` (TENANT_MANAGE_USERS; client secret is
  **write-only**), `POST /api/auth/sso/discover/` (form helper, no persist).
- IdP redirect lands on the SPA route `/sso/callback`, which relays
  code+state to the API via POST so the session cookie is set through the
  normal API path; RFC 6749 requires the token-exchange redirect_uri to be
  byte-identical to the authorize request's (test caught this).
- **JIT provisioning** with default role, optional email-domain restriction,
  JIT-off mode, existing-account linking + claim enrichment; inactive users
  rejected. MFA interplay: SSO login of a user with a confirmed TOTP device
  yields `mfa_required: true` — callback is allowlisted in
  MFAEnforcementMiddleware so the round trip completes.
- Frontend: "Sign in with University SSO" button on Login (availability via
  public `tenant-info` `features.sso_enabled/sso_label`), `SsoCallback` page,
  **Single Sign-On panel** in Admin Panel (Access Control group; discovery
  preview, write-only secret, domain restriction, JIT toggle).
- `scripts/dev_idp.py` — dev-only fake IdP on :9000 (real RS256 keypair,
  discovery/JWKS/token/userinfo + approve form). Threading server: a browser
  keep-alive socket must never block the server-side token exchange.
- Browser E2E: demo tenant → IdP consent → JIT-provisioned
  jordan.smith@university.test → student dashboard; audit events
  `auth.sso_login_success` + `user.created` (flow=sso-jit) persisted.

### GDPR/FERPA privacy pack (20 tests)

- **Models** (schema-local, public + every tenant schema):
  `ConsentRecord` (one row per purpose: terms/marketing/analytics/
  third_party_sharing, grant+revoke timestamps, source) and
  `PrivacyRequest` (export/erasure with pending → in_progress →
  completed/rejected/cancelled admin workflow).
- **Endpoints**: `GET /api/privacy/overview/`, `POST /api/privacy/consents/`
  (upsert, audited), `GET|POST /api/privacy/requests/` (subjects see only
  their own; admins see all; duplicate open requests → 409),
  `POST /api/privacy/requests/{id}/cancel/`,
  `POST /api/privacy/requests/{id}/review/` (TENANT_MANAGE_USERS; approval
  executes immediately).
- **Export (DSAR access)**: builds a single JSON document (subject,
  profile, consents, enrollments, scores, grade records, add/drops,
  announcements, audit events) into `privacy_exports/` — deliberately a
  dedicated local directory, NOT shared S3 media, delivered out-of-band by
  an admin. Export failure returns the request to `pending` (retryable).
- **Erasure = anonymization, not deletion**: identity fields replaced with
  non-reversible placeholders (`erased-{uuid}@invalid.example`, name
  "Redacted", unusable password, account deactivated); profile, MFA
  devices, consents destroyed; enrollments/scores/grade records/add-drops
  and their audit trail are **retained** (legal significance) detached from
  the erased identity. The audit event is written BEFORE the identity
  disappears so the actor row reference survives.
- **Retention sweep**: `Tenant.data_retention_enabled` +
  `data_retention_years`; `manage.py apply_data_retention [--schema X]
  [--execute]` anonymizes students/observers whose last_login AND
  date_joined are past the cutoff; users with pending privacy requests are
  excluded; dry run by default.
- **Frontend**: "Privacy & your data" card on Profile (consent toggles,
  file/cancel export & erasure requests, status badges) and a Privacy
  Requests review panel in Admin Panel → Access Control (approve/reject
  with note, erasure confirm dialog).

### i18n scaffold + accessibility baseline (8 tests)

- **Backend**: `LANGUAGES = [en, es]`, `LOCALE_PATHS`, `TenantLocaleMiddleware`
  (user preferred_language → Tenant.default_language → en) placed between
  Session and Common middleware; `CustomUser.preferred_language`;
  `Tenant.default_language`.
- **API**: `GET /api/i18n/` (public; languages + resolved language),
  `PATCH /api/auth/language/` (validated preference, activates the language).
- **Emails translated per SUBJECT** (reset + invitation): activation happens
  around send_mail with the subject's preferred_language, not the session's.
- **Catalog**: `locale/es/LC_MESSAGES/django.{po,mo}` fully translated
  (Windows console shows mojibake for accented output — codepage issue only;
  the .mo is UTF-8 and verified through tests + email bodies).
- **Frontend**: i18next + react-i18next scaffold (`src/i18n/`), language
  resolution ?lang= → localStorage → `/api/i18n/` → browser → en; async init
  before React mounts; LanguageSwitcher (buttons on Login, select in Header)
  persisting to localStorage + server; Sidebar labels via translation keys.
- **Accessibility (see ACCESSIBILITY.md)**: skip-to-content link, `role="alert"`
  error regions on auth, `aria-expanded/haspopup/menuitem` menus, `aria-hidden`
  decorative icons, `document.documentElement.lang` sync, nav `aria-label`.
- Toolchain notes: msgfmt comes from Git-Bash's gettext (0.26);
  `python -m django makemessages/compilemessages` work with PATH prepended.

### LTI 1.3 platform (15 tests)

- AviatoLMS acts as the **platform**: registered tools launch from course
  offerings; grades flow back via AGS; rosters via NRPS.
- **Models** (tenant schema, `lti` app): LtiPlatformConfig (per-tenant RSA
  keypair + kid, auto-generated; issuer/client_id auto-seed from tenant),
  LtiTool (client_id, OIDC initiation + launch + DL URLs, JWKS or PEM,
  AGS/NRPS flags), LtiDeployment (tool × offering), LtiLineItem (AGS
  columns, optionally linked to an AssessmentComponent → tool scores land
  in the gradebook), LtiResourceLink (DL content), LtiLaunchRecord (audit),
  Lti_oidc_state (10-min single-use state/nonce rows).
- **Core launch**: `GET /api/lti/login/` (OIDC third-party initiation:
  iss/login_hint/target_link_uri validated, deployment resolved, state+nonce
  issued), `POST /api/lti/launch/ {state}` → auto-submitting form_post with
  the platform-signed RS256 id_token (sub, roles, context, AGS/NRPS
  endpoint claims, DL settings for instructors). `GET /api/lti/jwks.json`
  exposes the platform key.
- **Deep Linking 2.0**: instructor requests deep_linking state; tool returns
  LtiDeepLinkingResponse signed with ITS key to
  `POST /api/lti/deep-linking/return/{deployment_id}/` — validated (JWKS
  signature, iss=tool, aud=platform, nonce bound to the DL state), content
  stored as LtiResourceLink rows. Students get resource-launch state only.
- **Services**: `POST /api/lti/token/` (client_credentials +
  private_key_jwt: tool's client_assertion verified against its JWKS, aud =
  token endpoint URL, scope intersected with per-tool allowances) →
  platform-signed bearer tokens carrying granted scopes + tool_id.
  `GET|POST /api/lti/ags/lineitems/{dep}/` and
  `.../{li}/scores/` write ScoreEntries (enrollment-checked);
  `GET /api/lti/nrps/membership/{dep}/` returns the offering roster.
- **Gotchas hit**: Django test client posts dicts as multipart — token
  endpoint reads request.POST (covers urlencoded + multipart); lambdas are
  not migration-serializable (module-level defaults); platform client_id
  must be deterministic per schema for aud validation (auto-seeded).
- Tool admin CRUD: `/api/lti/tools/`, `/api/lti/deployments/` —
  TENANT_MANAGE_USERS gated; audited.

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

## 6b. SSO test accounts (demo tenant)

| Account | Password | Notes |
|---|---|---|
| sso.admin@demouniversity.edu | `SsoAdmin#2026` | demo tenant_admin, no MFA — for SSO admin UI |
| jordan.smith@university.test | none (SSO-only) | JIT-provisioned via dev IdP |
| any `*@university.test` | — | approve at http://localhost:9000 (`scripts/dev_idp.py`) to sign in |

---

### LTI UI + live reference tool E2E (1 new test; 431 total)

- **Admin SPA**: LTI Tools panel (Admin Panel → Courses & Content) —
  register tools (OIDC/launch/DL/JWKS URLs, PEM fallback), AGS/NRPS
  toggles, enable/disable/delete, deploy into offerings (idempotent).
- **Course page**: "External tools" row on each offering card — Launch
  opens the tool in a new tab via fresh OIDC state →
  `/api/lti/launch/?state=` (now browser-navigable GET); staff also get
  "+ Add content" (Deep Linking).
- **Spec correction**: the DL return no longer hard-requires an unexpired
  state (real tools sign a fresh return message after the launch state was
  consumed); when a live state exists, deployment + nonce are still bound.
- **scripts/dev_lti_tool.py** (:9001) — real external-tool behavior:
  validates platform id_tokens against the platform JWKS, renders the
  launch (sub/roles/context), returns two DL content items signed with its
  own key, and demos AGS (private_key_jwt token → lineitem reuse → score).
- **Live E2E (demo tenant, AVN101)**: platform→tool launch accepted with
  correct claims (Administrator+Instructor roles); DL round trip stored 2
  content items; AGS sent 9.5/20 into the gradebook for an enrolled
  student — and correctly rejected a non-enrolled user with 400.
- **Debugging lessons**: Windows dupes port listeners (two zombie tool
  processes served stale code — kill by CommandLine match, not PID);
  f-string `.get()` defaults evaluate eagerly (li_resp NameError); the
  tool derives the platform origin from the Referer (SPA :3000 → API
  :8000 normalization) plus a registry file for its client_id.

## 7. Not covered / remaining roadmap

- LTI: SPA admin UI for tools/deployments (API is complete); resource
  launch from the student course page; Assignment & Grade Service results
  (readonly) endpoint; key rotation UI
- Full translation of all SPA surfaces beyond the scaffold (nav + auth done)
- WCAG: tool-based audit (axe/Playwright + screen readers) per ACCESSIBILITY.md gaps
- QTI/Common Cartridge import, webhooks + API keys
- SAML binding (SSO ships OIDC today); SSO session binding on the API's own
  domain vs the SPA origin (dev uses same-host proxy, prod to verify)
- Privacy: scheduled (Celery beat) retention sweep + admin UI for retention
  settings; erasure of users who only appear as enrollment actors
- Playwright suite run + Locust baseline; S3 storage config; git remote/CI green run
