# AviatoLMS — Final Test Report & Defect Log

**Date:** 2026-09-30 · **Scope:** full functional verification, live workflow simulation, and feature hardening of backend, frontend, infrastructure, and E2E flows (updated through Blackboard-parity Phase F)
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

## 6. Test accounts (current — passwords re-verified against live DB 2026-10-01)

| Account | Password | Schema/Host | Notes |
|---|---|---|---|
| superadmin@aviatolms.com | `Turquoise#82Lamp` | public / localhost | Platform superuser |
| admin@demouniversity.edu | `admin123` | demo / demo.localhost | tenant_admin — **MFA currently disabled** (no TOTP device as of 2026-10-01) |
| sofia.reyes@demouniversity.edu | `Harbor#63Violet` | demo | instructor — **MFA enabled** (TOTP confirmed) |
| maria.chen@demouniversity.edu | `Student#2026` | demo | student — enrolled in AVN101 §02 |
| student@demouniversity.edu | `Sunrise#48Dune` | demo | student (John Doe) — enrolled in AVN101 §02 |
| invited.tester@aviatolms.com | `Cobalt#77Falcon` | public | |
| sso.admin@demouniversity.edu | `SsoAdmin#2026` | demo | tenant_admin, **no MFA** — for SSO admin UI (see 6b) |

---

## 6b. SSO test accounts (demo tenant)

| Account | Password | Notes |
|---|---|---|
| sso.admin@demouniversity.edu | `SsoAdmin#2026` | demo tenant_admin, no MFA — for SSO admin UI |
| jordan.smith@university.test | none (SSO-only, JIT-provisioned) | demo schema as of 2026-10-01; also `e2e.sso@` / `casey.jones@` (casey has MFA on) |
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

## 6b. Instructor tooling & communication (chat, course copy, roles)

**Status: implemented + tested (32 new tests; full suite 463 passing).**

- **Course group chat (TG-6.1)**: instructor-configured per-offering
  channels with two membership policies — `all_students` (any actively
  enrolled student) and `selected_members` (explicit membership rows via
  `POST /api/chat/channels/{id}/set_members/`). Polling REST feed
  (`GET/POST /api/chat/channels/{id}/messages/`, `?after=<id>` incremental
  cursor, 4000-char limit, soft-delete moderation, pin by staff). Access
  rules centralized in `academic/services/chat_service.py`; hidden channels
  404 (no existence leak). Audit events for post/delete/pin/member changes.
  SPA: `# Chat` tab in CourseDetail with channel sidebar, 4s polling,
  composer, hover moderation (delete own; staff delete/pin any).
- **Course copy (TG-6.2)**: `POST /api/course-copy/copy/` duplicates an
  offering into a target term/section — assessment components always;
  modules+content only on cross-course copies (they're course-scoped,
  same-course rollover shares content by design — response includes a
  warning). Copied modules/content start unpublished; new offering starts
  draft. Duplicate (course, term, section) → 400. UI: “Copy →” on each
  offering card with term picker.
- **Course-level teaching roles (TG-6.3)**: `TeachingAssignment` model
  (instructor / course_builder / ta / assistant / examiner, one row per
  user per offering, `assigned_by` audit trail). API
  `/api/teaching-assignments/`; staff or tenant admins manage; students
  rejected; primary-instructor duplicate guarded (model clean + serializer).
  Integration: TAs get chat read/post/moderate rights across the offering —
  covered by a dedicated test.
- **Tenant custom roles (TG-6.4)**: `CustomRole` (tenant-scoped FK,
  base_role, is_active) + `CustomRolePermission` (validated against the
  canonical Permission catalogue) + `CustomUserRoleAssignment`. RBAC engine
  `has_permission()` now falls back to custom roles after the built-in
  matrix (deny-by-default preserved; table-missing → deny). Admin API
  `/api/admin/roles/` with `permissions/`, `assign/`, `unassign/` actions
  (TENANT_MANAGE gated). Tests prove an observer+custom-role can gain
  `gradebook.edit` while unknown permissions/inactive roles grant nothing.
- **Test gotchas**: the pytest `test` schema must be migrated explicitly
  (`migrate_schemas --schema test`) after adding tenant-app models — the
  suite reuses the pre-seeded schema and won't create new tables itself;
  DRF serializers hard-fail on declared-but-not-listed fields (495s are
  actually 500s from the assert); two smoke isolation tests are order-
  sensitive in the full run but pass standalone and in smoke+isolation.

## 6c. Content delivery — conditional availability & progress tracking

**Status: implemented + tested (24 new tests; full suite 487 passing).**
Blackboard Ultra parity Phase A (traceability matrix:
`docs/compare/blackboard-gap-analysis.md`, rows #8, #11, #16–17, #19,
#21, #37, #48–49).

- **Release windows**: `release_at` / `hide_at` on CourseModule and
  ContentItem. Learners see future-dated or expired items locked inline
  with a reason; staff bypass every window.
- **Conditional availability rules**: `ContentAvailabilityRule`
  (date / performance / sequence / user / group) with a params-JSON
  contract validated at the model and serializer layer. Evaluation is
  centralized in `academic/services/content_delivery_service.py`
  (`item_state`, `module_state`, `visible_content_for_user`). Group rules
  fail **closed** until Phase C course groups exist. All rules AND
  together; staff (primary instructor, TeachingAssignment roles,
  tenant admins) bypass.
- **Learner experience**: `/api/student/my_courses/` now returns
  `locked` / `lock_reason` / `progress_status` / `is_formative` per item;
  `complete` and `cancelled` offerings are excluded. SPA course list got
  a completion bar, per-item circular check-off buttons, 🔒 lock rows,
  and formative tags.
- **Progress tracking**: `ContentProgress` (unique enrollment × item,
  started_at/completed_at) with
  `POST /api/content-progress/{item}/mark-started/ | mark-completed/`
  and a per-course summary. Unenrolled users get 400; audit log records
  completions.
- **Instructor progress matrix**: `GET
  /api/progress-reports/offering/?offering_id=` returns the student ×
  item grid (Blackboard “Student progress” tab); rendered as an
  expandable 📊 panel on each offering card. Non-staff → 403.
- **Content search**: `?search=` icontains filter on
  `/api/content-items/`.
- **Course shell**: CourseOffering gains `complete` status and
  `banner_image`; CourseModule gains `appearance`.
- **Gotchas**: DRF default router derives action URLs from `url_path`
  (hyphens: `mark-started`) — the SPA client must match exactly; a
  learner-scoped progress summary only returns items with a progress row
  (absence = not started); `courses_taught` is offering-related, so
  scoping must map through `course_id`.

## 6d. Instructor operations — attendance, exceptions, non-starters

**Status: implemented + tested (21 new tests; full suite 508 passing).**
Blackboard parity Phase B (traceability matrix:
`docs/compare/blackboard-gap-analysis.md`, rows #38, #50, #61, #66).

- **Attendance (row #66)**: `AttendanceMeeting` (per-offering class date,
  topic, lock flag) + `AttendanceRecord` (present/late/absent/excused,
  unique per meeting × enrollment, ownership-validated via model.clean).
  Service contract: ratio = (present + late×0.5) / (marked − excused).
  API `/api/attendance-meetings/` — CRUD (staff-scoped), `mark/` bulk
  upsert, `grid/` roster + ratios, `lock/`/`unlock/`, `sync_gradebook/`
  (creates/refreshes a weighted "Attendance" component, is_offline=True,
  writes ScoreEntry per active student; idempotent). SPA: Attendance
  panel on each offering card (date picker, per-student status buttons,
  lock, sync).
- **Assessment exceptions (row #61)**: `AssessmentException` — extra
  attempts + show_results_at + hide_results_at per student per assessment,
  must grant something (model.clean), show < hide validated, granted_by
  audit. `effective_max_attempts` / `attempt_limit_reached` now gate
  attempt starts (unlimited assessments stay unlimited); 
  `results_visible_to` precedence: hide-at > show-at > show_results_after.
  API `/api/assessment-exceptions/` (assessment-staff scoped; create
  re-checks staff on the target assessment).
- **Non-starters messaging (row #50)**:
  `POST /api/assessment-exceptions/message-non-starters/` — staff-only;
  finds active enrollees with zero started content, creates in-app
  notifications (delivery failure never aborts the batch).
- **Offline submissions (row #38)**: `is_offline` flag on
  AssessmentComponent.
- **Gotchas**: DRF router action URLs derive from method names — pass
  `url_path="message-non-starters"` explicitly (underscore method names
  yield underscore URLs by default); a list-type ValidationError has no
  `message_dict` (guard with hasattr before converting to a serializer
  error); Response payload keys come from serializer field names
  (`enrollment`, not `enrollment_id`).

## 6e. Collaboration & enrollment — groups, group grades, self-enroll codes

**Status: implemented + tested (16 new tests; full suite 524 passing).**
Blackboard parity Phase C (traceability matrix:
`docs/compare/blackboard-gap-analysis.md`, rows #12, #33, #43–47).

- **Course groups (rows #43–45)**: `GroupSet` (manual / random /
  self_enrollment with open/close window, max_group_size), `CourseGroup`,
  `GroupMembership` (enrollment-scoped, unique per (group, enrollment),
  one group per set enforced in the service). API `/api/group-sets/` —
  CRUD + `add_group/`, `distribute/` (random-enroll ungrouped students
  into N groups), `copy/` (Reuse: duplicates groups, not members),
  `assign/`, and student `join/` / `leave/` / `my_group/`. Queryset scoped
  to taught-or-enrolled offerings. SPA `Groups` panel on offering cards.
- **Group assignments (rows #33/#46/#47)**:
  `group_service.apply_group_grade` applies one score to every member via
  `ScoreEntry` (so the weighted engine, moderation, and publication all
  work unchanged), with per-member `overrides`
  ({enrollment_id: {earned_score, status}}) — excused members keep the
  exclusion semantics. Staff-only, audited.
- **Self-enrollment + access codes (row #12)**: `self_enrollment_enabled`
  + `access_code` (write-only by contract — never serialized) on
  CourseOffering; `POST /api/offerings/{id}/self_enroll/` verifies the
  flag, open status, and code (case-sensitive), then enrolls through
  `EnrollmentService.enroll_student` — capacity, duplicate,
  prerequisite, and add-deadline rules all apply and audit. Serializer
  exposes `self_enrollment_enabled` + `requires_access_code` only.
  Catalog: Join button + code prompt; success/error banners.
- **Phase A activation**: `ContentAvailabilityRule` type `group` now
  evaluates real `GroupMembership` (member → unlocked, non-member →
  locked) — the previous fail-closed behaviour is covered by a live
  two-student test.
- **Gotchas**: `get_object_or_404` needs the model class, not a string
  label (unlike `get_object_or_404("app.Model")` in some codebases);
  test terms must have future add/drop deadlines or enrollment rules
  reject the fixtures; DRF `SerializerMethodField` is the safe way to
  expose a boolean derived from a secret field.

## 6f. Advanced assessment & grading — codes, peer review, preview, calculations

**Status: implemented + tested (15 new tests; full suite 539 passing).**
Blackboard parity Phase D (traceability matrix:
`docs/compare/blackboard-gap-analysis.md`, rows #29–32, #41, #42, #51, #67).

- **Assessment access codes (row #29)**: `access_code` on Assessment
  (write-only serializer field; `requires_access_code` boolean out).
  Attempt start returns 403 on wrong/missing code; no-code assessments
  unchanged.
- **Anonymous / parallel grading (rows #30–31)**: `anonymous_grading`
  none/blind/double. Blind masks student identity from graders
  (ManualMarking.is_blind); double marks the assessment for two-marker
  flows with the existing discrepancy-threshold machinery.
- **Peer review (row #32)**: `PeerReview` (unique reviewer × attempt,
  model clean bans self-review). `distribute` round-robins each submitted
  attempt to `peer_review_count` distinct other submitters (idempotent);
  `my_reviews` lists assignments; `payload` returns the anonymized
  attempt (sections + answers, no identity); `submit` enforces ownership
  and single submission (score or rubric_scores required). Students see
  only their own rows in the queryset.
- **Student preview (row #41)**:
  `/api/progress-reports/student-preview/?course_id=` renders the exact
  learner view (staff bypass off, no progress, lock reasons included) for
  course staff.
- **Per-course grading schemas (row #42)**: grade-record publication now
  passes `course_offering.course.grading_scale` so every published record
  snapshots its course's scale (audit data was already modeled).
- **Course activity report (row #51)**:
  `/api/activity-reports/course/?offering_id=` — 8 ISO-week buckets of
  content completions (by enrollment) and assessment submissions (by
  student); SPA bar chart in the offering panel.
- **Calculation columns (row #67)**: `CalculationColumn` per offering with
  formula syntax `[Component] * 0.4 + [Final] * 0.6` evaluated by a
  whitelisted AST walker (Constants, + - * /, unary minus, column refs
  only — calls/attributes/subscripts raise). Values endpoint computes
  per-student results from ScoreEntry ratios; injection and unknown-
  column attempts are unit-tested. Model clean() smoke-evaluates the
  formula at save time.
- **Gotchas**: `AssessmentAttempt.deadline_at` is NOT NULL — fixtures must
  set it; a preview stub object needs every attribute `is_course_staff`
  probes (simpler: pass user=None for pure learner semantics); AST
  evaluator must raise (not NameError) on unknown identifiers so DRF
  surfaces a 400.

## 6g. Integrations & platform polish — ICS, activity stream, receipts, SCORM, originality

**Status: implemented + tested (16 new tests; full suite 555 passing).**
Blackboard parity Phase E (traceability matrix:
`docs/compare/blackboard-gap-analysis.md`, rows #1, #6–7, #18, #34, #65).

- **Activity stream (row #1)**:
  `academic/services/activity_stream_service.py` — pure read-model
  aggregation (no new state): students get upcoming deadlines (14 days,
  with done flags), own completed content, announcements, calendar
  events; staff get recent submissions to grade. Role-aware, capped,
  newest-first. SPA panel on both dashboards (60s auto-refresh).
- **ICS calendar feed (rows #6–7)**: `CalendarFeedToken` (OneToOne per
  user, `secrets.token_urlsafe`, rotation endpoint). The feed view is
  session-free — the token IS the credential — and merges tenant-wide
  events with enrolled/taught-course events, rendered by
  `ics_service.build_ics` (RFC 5545 escaping incl. commas/semicolons/
  newlines; UTC basic format). SPA subscribe card with copy + reset.
- **Originality interface (row #34)**: `OriginalityProvider` ABC with a
  built-in `internal` provider (SequenceMatcher over other submissions'
  free-text answers, ≥40-char guard, top-5 matches, synchronous
  complete). External providers register in `PROVIDERS` — the API
  accepts `provider` passthrough. Student-owned reports visible only to
  owner/staff.
- **Submission receipts (row #65)**: WeasyPrint PDF (same pipeline as
  transcripts) with receipt id, submitted-at, counts, time spent;
  owner or assessment staff only (403 otherwise).
- **SCORM (row #18)**: `SCORMPackage` CRUD (staff-scoped by course;
  `courses_taught` yields offering ids — map `course_id`!). Zip manifest
  parsing + player remain roadmap.
- **Gotchas**: fixtures sharing one assessment must reuse the assessment
  object (the originality pool is per-assessment); `Question` requires
  `title` + `question_type` only; `QuestionVersion` uses
  `version_number`; ICS `timezone.utc` is deprecated in this Django —
  use `datetime.timezone.utc`.

## 6h. FERPA burst guard + §5.1 per-course attendance export (Phase 1, Sprint 6)

**Status: implemented + tested (75 new tests; suite now 883 collected).**

### FERPA burst detection across sensitive read endpoints

- `core_platform/ferpa_guard.py`: fixed-window counters
  (`ACCESS_WINDOW` 900s) + latched burst alerts
  (`education_record.burst_alert`, WARNING → CRITICAL at 3x).
  Per-student reads log `access_frequency` on every
  `user.record_accessed` event, so a record's access history is one
  audit query away (runbook §3 triage source).
- Applied beyond the education-record endpoints to gradebook
  (`grade-records`, `score-entries`, `scoring_grid`), transcripts
  (self, staff, `export_csv`) and the progress-report matrix.
  **No rate limiter on those** — the guard is the only control, so
  bursts trip directly.
- `guard_record_bulk_access` (lists/matrices spanning many students)
  draws the **same** `actor_read` bucket as per-student reads, so
  rotating endpoints cannot dilute a burst — proven end-to-end by
  `TestSharedActorBudget`.
- `guard_record_bulk_export` (new): roster PDF/CSV downloads draw
  the same `actor_export` bucket as single-record exports, and carry
  `students_in_document` on the alert as the blast radius.

### §5.1 "Per-Course Attendance" print/export (the Sprint 6 gap)

Blueprint matrix row: *Student, Instructor, Administrator → PDF, JSON,
CSV → session dates, attendance status, hours attended, absence
reasons*. Routes follow §5.2:

- `GET /api/courses/{offering_id}/attendance/print/?format=json|pdf|csv`
  — one offering's whole roster. Course staff / tenant admin only
  (a roster spans every enrollee, so a student is 403'd).
- `GET /api/students/{student_id}/attendance/` — one student across
  their enrollments; subject or school official (reuses
  `_can_access_student_record`, i.e. legitimate educational interest).
- `GET /api/students/{student_id}/attendance/summary/` — dashboard
  roll-up, read budget only, never a document.
- Format picks the budget: `json` = read (`user.record_accessed`),
  `pdf`/`csv` = export (`education_record.exported`). `?detail=1`
  switches CSV from the per-student sheet to the session matrix where
  absence reasons live. Unknown format → 400 naming the set
  (`LenientFormatContentNegotiation` so it reaches the view).
- New services: `attendance_report_service` (document
  `aviatolms-attendance/1` + CSV) and `attendance_report_pdf`
  (reportlab, importing `education_record_pdf`'s styles/`_table`/
  `NumberedCanvas` rather than duplicating them).
- Model additions (`academic.0018`, reversible — **rollback rehearsed**
  forward→back→forward against the test schema):
  `AttendanceMeeting.duration_minutes` and `AttendanceRecord.reason`,
  both exposed through the meeting/record serializers and
  `mark_attendance`. Without them "hours attended" and "absence
  reasons" were unrepresentable.

Two contracts, deliberately distinct and labelled on every document:
**hours attended** counts a `late` session in full (the student was in
the room), while the existing **gradebook ratio** keeps counting late
as 0.5 — one reports facts, the other a score. A meeting with no
recorded duration contributes 0 hours, and the document publishes
`meetings_without_duration` so a reader sees how much of the figure is
estimate-free rather than quietly assuming the total is complete.
Waitlisted rows are skipped by default (opt-in `include_waitlisted`);
**dropped** enrollments are kept — their history is exactly what a
disciplinary/regulatory review asks for.

### §5.1 "Per-Assessment Result" print/export (Phase 1, Sprint 6)

Blueprint matrix row: *Student, Instructor, Administrator → PDF, JSON →
assessment name, score, rubric breakdown, feedback, attempt history*.
Routes follow §5.2:

- `GET /api/assessments/{assessment_id}/result/?format=json|pdf` — the
  caller's own result; `?attempt=N` selects an earlier attempt.
- `GET /api/assessments/{assessment_id}/result/{student_id}/?format=json|pdf`
  — a named student's result: `_is_assessment_staff` (offering
  instructor, teaching assignment, tenant admin) or the student
  themself (which then becomes *self* scope, gate and all).
- The row specifies **PDF and JSON only, no CSV** — a result is a
  narrative document (marker comments span paragraphs), so an unknown
  format is a 400 naming the set rather than a silent fall-back to
  JSON. `json` draws the FERPA read budget, `pdf` the export budget.
- New services: `assessment_result_service` (document
  `aviatolms-assessment-result/1`) and `assessment_result_pdf`
  (reportlab, reusing `education_record_pdf`'s styles/`_table`/
  `NumberedCanvas`).

**The answer-key problem, and why this export is a whitelist.**
`show_correct_answers` exists on `Assessment` but **nothing in the
codebase reads it**, and the keys live *inside*
`QuestionVersion.content` (`is_correct`, `acceptable_answers`,
`suggested_answer`) next to the stem, plus `ObjectiveAnswerKey.correct_answer`.
So the service never copies `content`: it projects a named set of
fields (stem, points, type, status, mark, rubric rows, feedback). A
filter-the-sensitive-keys approach would leak the first new key shape
anyone invents. Six tests pin specific planted tokens out of both JSON
and PDF, including a key added *after* the attempt.

**Release gate.** `results_visible_to` also existed unwired; this
export is the first consumer, so a student asking for an unreleased
result gets a 403 carrying the reason, audited as a denied access
(`metadata.denied=results_not_released`) — denial of an *entitled*
caller is signal. Officials are not gated: they marked the work.

**Deliberate authz decision worth knowing:** the self route has *no*
enrollment check. The subject is the caller, so there is no
third-party disclosure to prevent, FERPA gives a student their own
record regardless of enrollment status, and the same document is
reachable via `/result/{own_id}/` — an enrollment rule on one route
and not the other is bypassable, not protective. Pinned by
`test_both_routes_agree_for_an_unenrolled_caller`.

### ⚠ Correction to §2 / B9: the weasyprint segfault is PATH order, not Windows

Earlier guidance here (and one of my own passes) treated "weasyprint
segfaults" as an OS limitation and stubbed PDF rendering in tests. That
is wrong. Root cause, as `run-tests.sh` documents: `C:\Program
Files\GTK2-Runtime Win64\bin` ships ancient Pango/HarfBuzz DLLs that
win the load order. **Prepending `/c/msys64/mingw64/bin` fixes it** —
verified: a bare `HTML(...).write_pdf()` returns a PDF with that PATH
and segfaults (exit 139) without it.

Consequence for anyone reading this: run tests through `./run-tests.sh`
(or export that PATH first), and **do not conclude a PDF failure is
environmental until you have tried with the mingw64 bin prepended**.
The transcript serving tests render real weasyprint PDFs again; only
the 50-request burst loops stub the renderer, and there for runtime
(rendering is not what those tests assert).

### Gotchas hit

- reportlab `Table` has **no `getStyle()`** — to add per-cell tints,
  pass them into the shared `_table(..., extra_commands=[...])` (added
  for this) instead of mutating the style after the fact.
- `("BACKGROUND", start, end, colour)` is a **4-tuple**; adding a line
  width (that belongs to `LINE*`) raises
  `ValueError: too many values to unpack` at *draw* time, not at
  construction.
- A rate-limit bucket **lower than the burst threshold** makes the
  limiter 429 before the guard can trip (bucket 30/min vs threshold 50)
  — patch `check_rate_limit` in the *owning* module, which is why the
  attendance views have their own `_rate_limited` rather than importing
  the education-record one.
- `makemigrations` swept unrelated `ContentAccessibilityReport` drift
  (index name, `help_text`, pk class) into 0018; trimmed by hand so
  this migration carries only its own change. `--check --dry-run`
  still reports that drift — pre-existing, left for its owner.
- `HttpResponse` for CSV/PDF bypasses DRF rendering, so audit + guard
  must run *before* the render; a failed render then still leaves the
  access event on the trail.
- **reportlab `Paragraph` parses its input as markup.** Free text from
  an author or marker (`<i>`, `&`, `R&D`) must go through `_esc()`
  before it reaches `Paragraph`, or the tag is silently consumed and
  `R&D` is drawn as `R&D;`. Table cells are already escaped by the
  shared `_table`/`_kv_table`; standalone `Paragraph(...)` calls are
  the ones to watch. Caught by `test_escapes_markup_in_marker_text`.
- A **burst loop and a rate-limit bucket fight each other**: the guard
  needs 50 reads, the bucket allows 30/min. Patch `check_rate_limit`
  in the owning views module (so it must be a module-level name, not
  imported inside the function) and keep the *ordering* tests —
  limiter before `get_object_or_404`, format validation before the
  limiter — under their own names so the patch doesn't hide them.
- A DRF 429 built by `too_many_requests` is a plain `JsonResponse`
  (RFC 7807), so `response.data` raises `AttributeError` — assert on
  `json.loads(response.content)`.
- `Attendance` burst alerts attribute by **subject, not actor**: a
  `read_actor` alert's `target_id` is the last student read (who was
  exposed), while `actor_id` is the official. Only bulk (`_bulk_*`)
  alerts target the actor themself, because there is no single
  subject. Asserting `target_id == actor.id` on a per-student alert
  is wrong.

### Sprint 6 test totals (all under the mingw64 PATH)

- `tests/assessment/test_assessment_result.py` — **70** (service 10,
  redaction 7, PDF 5, release gate 4, self API 13, staff API 8,
  format/gate 7, burst 8, rate limit 4, fail-open 4 — parametrized
  cases included)
- `tests/api/test_attendance_report.py` — **49**
- `tests/security/test_ferpa_guard.py` — **26**
- `tests/api/test_education_record.py` — **40** (regression; `_audit`
  and `_table` are shared code now)
- OpenAPI: both result routes generate; 5 new `unable to guess
  serializer` warnings match the pre-existing pattern on every
  document-returning `APIView` (`EducationRecordSelfView`,
  `ReceiptPdfView`, …) — 72 such warnings repo-wide, none of them
  blocking schema generation.

## 6h. Two-layer role model — course membership, catalogue authority (Phase 1, Sprint 6)

**Status: implemented + tested (tests/security/test_role_model.py +
tests/security/test_course_access.py + tests/api/test_course_copy_and_roles.py;
full suite 1041 passing, 2 pre-existing fixture errors fixed).**

The role model now matches the reference two-layer design: **system roles**
answer "what may this person do anywhere in the institution", **course roles**
answer "what may they do *in this course*" — and neither can be inferred from
the other.

### The rules as implemented

- **One course role per user per course** (not per offering):
  `TeachingAssignment.clean()` and the DRF serializer both reject a second,
  *different* role anywhere in the same course — "Grader" in section 01 while
  holding "Course Builder" in section 02 of the same course is refused; the
  same role across two sections is fine. One role *carries many permissions*;
  that is what `COURSE_ROLE_PERMISSIONS` maps it to.
- **System roles ≠ course roles.** A `user_admin` manages users
  institution-wide but is *not* a member of any course they were not assigned
  to — the course content API 403s them (fail-closed, not an empty 200).
  Conversely a `student` can be given the `instructor` **course** role of one
  course and gains CONTENT_BUILD/GRADE_MARK *there only* — they still see no
  admin pages, because `has_course_permission` never widens the system layer
  and `RoleGuard`/`ROUTE_ROLES` on the SPA read system roles only.
- **Only catalogue roles create courses.** `POST /api/courses/` requires
  `COURSE_CREATE` via `can_create_courses()` — platform_admin, tenant_admin,
  course_admin, training_coordinator — plus the tenant's explicit
  `allow_instructor_course_creation` flag for instructors. The flag path
  (checked against the live tenant, audited) is the only way an instructor
  creates; `instructor` no longer holds COURSE_CREATE/COURSE_DELETE by
  default. `platform_admin` gained them because its documented "superset of
  tenant_admin" claim must hold *inside* a tenant schema (authorize()'s
  blanket applies only in `public`).
- **Instructors edit content; never delete the course.** Course content
  writes (modules, content items, assessment components, score entries) are
  gated by `require_course_perm` — the caller's role **in that course** — so a
  student course-instructor authors their course and a system `instructor`
  who teaches course A cannot write into course B. Course deletion remains
  `can_delete_courses()` = COURSE_DELETE system grant only; a course's own
  staff get 403 with a message distinguishing content deletion from course
  deletion.
- **Copying a section is not creating a course**: `/api/course-copy/copy/` is
  gated on `COURSE_EDIT` (staff of the source offering), and a cross-course
  copy additionally requires edit rights on the *target* course.
- **scoring_grid FERPA fix**: the gradebook matrix endpoint previously
  returned the whole class to any student (all students hold
  ASSESSMENT_VIEW). Now non-members get 403; learners get only their own row;
  audit scope distinguishes `student` from `offering`.
- **Course-view gating**: everything inside an opened course (modules,
  content, announcements, gradebook, chat, roster) is scoped by membership
  (`IsCourseMember` + `restrict_to_member_courses`); the SPA CourseDetail
  derives Edit/Preview/Gradebook controls from `course.viewer` (server-
  resolved membership + permissions), not from the user's system role, and
  renders an access-denied screen for non-members.

### Defects found while verifying

- `limit_choices_to` on a ForeignKey lives on `field.remote_field`, not on
  the field itself — the original parity test would have compared against
  nothing.
- DRF does not call `Model.clean()`: every model-level rule (one-role-per-
  course, primary-instructor duplicate) needs a mirror in the serializer's
  `validate()`, or the API and the admin disagree.
- `Program.code` is globally unique but the integration fixture hardcoded
  "BSCS" — order-dependent full-suite errors; now suffixed with a run-unique
  hex.
- A membership resolver that unions system-role permissions into the course
  set must still *gate on membership* (`CourseAccess.can()`), or every
  student's institution-wide `COURSE_VIEW` would open every course.

## 6i. Phase 2 Sprint 7 — training program management (TG-7.1)

**Status: implemented + tested (24 new tests, tests/aviation/; full suite
1065 passing, 0 failed). Backend first — the Sprint 7 UI surface is the
Training Programs page.**

New `aviation` app (tenant-scoped), the progression spine Sprints 8–11 hang
off:

- **Syllabus versioning + approval workflow** (`Syllabus`,
  `SyllabusVersion`): draft → submitted → approved → published → retired.
  Publishing **supersedes** the previous published version (stamped
  `superseded_at`, never deleted) so "what syllabus was in force on this
  date?" always resolves. Published versions are immutable — the payload
  cannot be edited after publication (model clean + serializer validate,
  since DRF skips clean()). Approve refuses the submitting user
  (segregation of duties). `current_version` respects `effective_from`.
- **Stage progression with prerequisite enforcement**
  (`TrainingStage`, `ProgressionRecord`, `StageWaiver`):
  `services.progression.enter_stage()` blocks entry while prerequisites are
  unmet — completing (not merely entering) a prerequisite is what unlocks
  the next stage. The only override is a **recorded waiver** row naming who
  approved and why; the service validates it belongs to this student/stage
  and has not expired (an expired or mismatched waiver is no waiver). The
  API enforces the same split: `/progressions/enter/` is the enforced path
  (409 with the unmet list + `waiver_required` flag); direct writes are the
  waiver path only, so there is no unaudited bypass. Re-entry is idempotent.
- **Aircraft type certificates** (`AircraftType`,
  `AircraftTypeCertificate`): `can_act_on_type()` is the gate Sprint 10's
  scheduler consults — no certificate, expired, revoked, or not-yet-valid
  all refuse, with dispatcher-facing reasons. The `/can_act/` endpoint
  returns 200 with `can_act:false` because a scheduling refusal is data,
  not an authorization failure.
- **RBAC**: `schedule.manage` granted additively to `training_coordinator`
  (Part VII: owner of "classrooms, instructors, simulators, schedules") and
  to `tenant_admin` (the tenant administrator administers every tenant
  surface — the tests/security/test_role_model.py superset/singleton checks
  still pass). Syllabus/stage authoring requires `course.create` OR
  `schedule.manage` (`ProgramAuthorOrScheduler`); certificate management
  requires `schedule.manage`.
- **API**: `/api/aviation/{syllabi, syllabus-versions, stages,
  progressions, stage-waivers, aircraft-types, type-certificates}/` with
  workflow actions (submit/approve/publish) and the
  `prerequisite_check` audit probe. All mutations audit-logged.
- **Frontend**: `TrainingPrograms.tsx` (syllabus picker, version workflow
  buttons, stage list, aircraft type table) mounted at `/training-programs`,
  in the Tools nav for tenant_admin/course_admin/training_coordinator/
  chief_flight_instructor; i18n keys added in all five locales.
- **Gotchas**: `require_perm(...)` is a decorator, not a permission-class
  factory — `get_permissions` needs a `BasePermission` wrapper
  (`RequireSystemPerm`); a package `__init__.py` that imports models at
  module scope breaks `manage.py` before the app registry loads; the
  waiver-write path needs its own `CreateModelMixin` on the progression
  viewset (ReadOnly + one action is not enough for the serializer-validated
  waiver row).

## 6j. Phase 2 Sprint 8 — flight & simulator training records (Part III §3.2)

**Status: ✅ implemented + tested (28 tests, `tests/aviation/test_training_records.py`;
aviation suite 52 passing; security+viewsets regression 191 passing).**

- **Flight & simulator log** (`FlightLogEntry`): hours by type, scenario,
  conditions, time-of-day; ``hours`` derived from stored minutes (never
  stored twice). Simulator-only types (FNPT) refuse ``kind='flight'`` rows
  in both serializer and model. A student's POST is coerced to their own
  log (they can never write for someone else); training staff write for
  anyone. A future-dated entry or zero duration is rejected.
- **E-signatures** (`InstructorEndorsement`): HMAC-SHA256 over a canonical
  positional payload (student, signer, type, statement, targets, ISO
  timestamp) keyed with ``settings.SECRET_KEY`` — method ``hmac-sha256-v1``.
  ``verify()`` uses ``hmac.compare_digest``; the tamper test rewrites a
  statement directly in the DB and asserts verification fails, and the
  training record surfaces ``signature_status`` so a breach is *reported*,
  not hidden. The signer is always ``request.user`` (the column is
  read-only at the API), self-endorsement is refused, and a signed row is
  immutable (serializer refuses any update).
- **Endorsement lock**: an entry covered by a signature rejects fact edits
  (``FlightLogEntry.SIGNED_FIELDS``) in model ``clean`` AND the serializer
  — the model rule is mirrored in DRF because Django never calls
  ``Model.clean()`` on ``save()``.
- **Offline capture** (task 4): ``POST /flight-logs/sync/`` takes an entry
  list, is **idempotent on ``client_uuid``** (replays report
  ``duplicated``, never duplicate rows) and stamps ``source='offline'``.
- **Training checks** (`TrainingCheck`): stage/proficiency/line with
  result + remarks; a fail/conditional without remarks is refused (an
  authority needs the remediation story).
- **Single traceable record**: ``GET /training-records/{student_id}/`` —
  own record or training staff (role set in
  ``services.training_record.TRAINING_STAFF_ROLES``, deliberately NOT
  COURSE_VIEW so every course instructor can't read flight histories);
  assembles serialized hours/checks/endorsements/certificates/progression
  via the same DRF serializers the list endpoints use.
- **Migration note**: the endorsement→check FK had to be named
  ``training_check`` — ``check`` shadows ``Model.check()`` (models.E020).

## 6k. Phase 2 Sprint 9 — CBTA (Part III §3.2)

**Status: ✅ implemented + tested (12 tests, `tests/aviation/test_cbta.py`;
aviation suite 64 passing; security+viewsets regression 191 passing).**

- **Versioned frameworks** (`CompetencyFramework`): amendments publish a
  new version derived via ``based_on`` and supersede the previous active
  one (exactly one active per institution+code, enforced in model ``clean``
  and the serializer). ``import_easa_100ksa`` seeds the reference
  **EASA Area 100 KSA** framework: 10 competencies (APP/COM/WLM/KNO/FPA/
  FPM/OPM/SAW/PSD/UTW, K/S/A clusters) with 24 observable behaviours and
  the 5-level KSA ``CompetencyScale`` (1 Below standard → 5 Exemplary).
- **Point-of-grading** (`CompetencyAssessment`): one row per OB per
  session, anchored to a FlightLogEntry XOR TrainingCheck (a grade without
  an event is an opinion), level must be on the institution's default
  scale. Grading authority = the Sprint 8 signer set via the ``MayGrade``
  DRF permission class — 403 **before** validation, so probes can't map
  the surface from validation errors. Grader is always ``request.user``.
- **Dashboard + report**: ``competency_progress`` aggregates latest level
  per OB → per-competency average → framework average (standard = ≥ 3.0);
  ungraded OBs are null, not zero. ``GET .../report/`` exports the §5.1
  Competency Progress Report: grading scale + progression status (PDF in
  Phase 4). Read access reuses ``can_view_record`` (own or staff).
- **Gotchas**: a model field named ``check`` collides with Django's
  ``Model.check()`` (E020); ``aviation.CompetencyScale`` needed a distinct
  related_name (``cbta_grading_scales``) because ``academic.GradingScale``
  already claims ``grading_scales`` on Institution; raising in
  ``initialize_request`` 500s (bypasses the DRF exception handler) — use a
  permission class instead. Watch for str_replace-style rewrites of whole
  files: a ``write_file`` clobbered ``aviation/models.py`` mid-sprint;
  restored from migrations + context and re-verified with
  ``makemigrations --check`` (clean) + the full suite.
- **End-to-end verification (demo tenant, browser)**: EASA framework
  imported via the UI button (v1 then v2 — import supersedes correctly);
  admin dashboard shows Maria Chen's seeded progression (3.67/5, 6/23 OBs,
  meets-standard verdict, ungraded OBs as n/a); Maria (student) lands on
  her OWN progression with the ID box locked (auto-resolved from
  ``/auth/me``), staff still get the ID picker; her attempts to read other
  students' progress 403 (read rule enforced); learner sidebar shows only
  learner tools. Console clean on both views.
- **Full suite after Sprint 8+9: 1105 passed, 0 failed (15m21s),
  ``makemigrations --check`` clean, ``vite build`` clean, ``tsc -b``
  clean.**

## 6l. Suggested-features bundle (docs/Suggested_features.md)

**Status: ✅ implemented + tested (20 tests, `tests/api/test_suggested_features.py`;
regression: viewsets + FERPA guard + sprint3 security = 101 passing,
isolation + smoke = 62 passing; `tsc -b` + `vite build` green).**

All 14 items from `docs/Suggested_features.md` except the PG partitioning
half of §1.2 (deferred — rationale recorded in that document). Status table
lives in the spec itself; the engineering notes:

- **1.1 migration sync hook** (`tests/conftest.py`): an existing test schema
  is only reused when `_schema_migrations_applied("test")` says every
  migration is present — MigrationLoader diff against the schema's recorded
  state; mismatch → shared migrate + recreate. Kills the "works locally,
  column missing on CI's second run" class of failure.
- **3.2 auto-freeze**: `freeze_offerings_for_ended_terms(grace_days=7,
  now=…)` flips `open|closed → complete` for offerings whose term ended
  before the cutoff; **drafts untouched**; daily beat 04:15 + management
  command `freeze_completed_offerings --dry-run` (prints "Dry run: … would
  be frozen"). Gotcha: `CourseOffering` unique on (course, term, section) —
  test fixtures need distinct sections.
- **4.2 course copy**: `copy_course(source, target_term, target_course=…,
  shift_days=N)` shifts content `release_at` by the target/source term
  start-date delta; cross-course copies **duplicate** content items,
  same-course copies share modules (don't assert duplication on
  same-course).
- **4.3 soft lock**: Redis `SETNX` key `gradebook:lock:offering:{id}` TTL
  120s; `bulk_scores` → **409** while held, `force: "true"` bypasses
  (string, not boolean, from the JSON body). Wrong-holder release is a
  no-op.
- **4.1 CSV roundtrip**: export headers embed `[id={component_id}]` after
  the display name; `diff_gradebook_csv` parses **the header line** — an
  upload that omits it fails with "No recognizable component columns".
  Endpoint reads `offering_id` from **query params**; `csv_diff` body is
  `{"csv": …}`.
- **3.1 PDF batch**: `POST /api/students/education-record/batch-pdf/` with
  `student_ids` **in the body** → 202 `{job_id}`; job state in
  `pdf-job:{id}` cache (TTL 1h); GET `?job_id=` polls. FERPA gate: a
  stranger with no enrollment in the caller's course → **403**.
- **5.3 audit chain**: `verify_audit_chain()` walks oldest→newest checking
  linkage + recomputed payload hash; tampering (an in-place
  `UPDATE actor_email`) flips `valid` and lists the row in
  `unverified_payload`. The nightly task writes an `audit.trail_tampered`
  **CRITICAL** verdict row (or `audit.trail_verified` INFO) into the same
  trail.
- **5.1 AI probe**: mock at `httpx.Client` **class** (the task uses
  `with httpx.Client(…) as client`), not `httpx.Client.head`; wire the
  `__enter__` return value to the mock instance. Failure path:
  `side_effect=Exception("network down")` → `last_check_ok=False`,
  message embedded.
- **1.2 severity triage**: `/api/audit/events/?severity=warning,critical`
  (comma list; single values unchanged). Panel defaults to
  **Warning & critical (triage)** per INCIDENT-RESPONSE-RUNBOOK §3.
- **5.2 tenant telemetry**: `TenantTelemetryMiddleware` (after
  `TenantMainMiddleware`) binds `tenant.schema_name` to a contextvar and
  tags the active OTel span — OpenTelemetry is **not installed**, so
  `tag_current_span` no-ops on ImportError (test injects a fake
  `opentelemetry` module via `sys.modules` to prove the attribute path).
  `TenantSchemaLogFilter` stamps `tenant_id` on `django.db.backends`
  records; SQL lines only emit with `SQL_QUERY_LOG=1` (dev-console noise
  otherwise). Contextvar resets in `finally` — threads are reused across
  tenants.
- **Frontend 2.1**: one scroll container drives **both** virtualizers
  (rows + columns); off-window cells are width/height spacer `<td>`s, and
  the student column + header are `sticky` (left/top + z-order: header
  z-30, student header z-30, column header z-20, student cell z-10).
  Hooks must stay unconditional — the container stays mounted while
  `isLoading`.
- **Frontend 2.2**: every optimistic mutation snapshots via
  `cancelQueries → getQueryData → setQueryData`, rolls back in
  `onError`, re-syncs in `onSettled`. Grade save clears local
  `editedScores` **only on success** so a failed batch can be retried.
- **Frontend 2.3**: `CommandPalette` mounts in `AppLayout`, reuses
  `navSectionsFor()` (exported from `Sidebar.tsx`) so palette
  destinations can never offer a route the sidebar hides for that role;
  student search hits `/admin/users?search=` (TENANT_VIEW_USERS-gated)
  and `GenericAdminTable` reads `?search=` on mount. Combobox ARIA
  (`aria-activedescendant`), Esc via the shared `useModalBehavior` stack.

## 6m. Suggested-features E2E workflow verification (2026-10-03)

**Status: full suite 1124 passed / 1 skipped / 0 failed; every shipped
feature re-exercised against the seeded `test` schema over HTTP + browser.**

### Shared-schema gotcha (caused all 12 first-run failures)

- `tests/gradebook/test_publication.py` uses `django_db(transaction=True)`;
  its teardown **flushes every table in the shared `test` schema** — wiping
  the seed data *and* any live browser session's user rows mid-run.
- Symptoms: 12 suite failures (audit-chain count, assessment/CBTA/
  lifecycle order-sensitivity) + browser 403s on `favorite/`,
  `notifications/unread_count/`, `student-preview/state/` after the flush
  deleted the session's user. All 12 passed in isolation afterwards;
  re-running the suite cleanly (no concurrent browser) → green.
- Fix applied: `test_audit_chain_verify_valid_and_tampered` now asserts
  `checked >= 2` (schema may already hold audit rows from seeded/browser
  activity) instead of `== 2`.
- Operating rule: **run the full suite first, then `seed_tenant_data`,
  then browser sessions** — never concurrently with a `transaction=True`
  run.

### Workflow evidence (all 200 unless noted)

| Feature | Evidence |
|---|---|
| Seed | `seed_tenant_data --schema=test` ×2 → 7 users / 3 courses / 3 offerings / 5 enrollments / 9 components / 6 scores / 2 grades both runs (idempotent) |
| 1.2 severity triage | Audit panel default `severity=warning,critical`; switching to All fires `?page=1` unfiltered; backend accepts comma-list |
| 2.1 virtualized gradebook | CS101 grid renders seeded scores; edit 35→40 → dirty counter → `bulk_scores` 200 → DB `40.00 graded_by=admin` |
| 2.2 optimistic mutations | favorite toggle `DELETE .../favorite/` 200 + refetch; module visibility `PATCH /api/modules/8233/` 200 |
| 2.3 command palette | Ctrl+K → Courses/Go to/Tools/Admin groups; `grade` filter → Enter → `/gradebook`; student palette has **no Admin group**; `/admin/users?search=charlie` pre-fills and filters to one row |
| 3.x (covered by suite) | PDF batch/freeze tasks in the 1124 green run |
| 4.1 CSV sync | `csv_export` → `[id=N]` headers; `csv_diff` → cell-level update list; `csv_apply` → 400 on over-max ("42.00 out of range (max 40.00)"), 200 `applied:1` on valid. **UI**: Gradebook toolbar ⤓ Export / ⤒ Import → diff-review modal (summary chips, per-cell current→new table, error lists) → Apply |
| 4.2 course copy | `POST /api/course-copy/copy/` section 01 dup → 400; section 02 + `shift_days=14` → **201**, same-course shared-modules warning |
| 4.3 grade lock | lock → `{locked:true,ttl:120}`; 2nd (different grader) → **409** `lock_holder user:94613` + human `detail`; `bulk_scores` while locked by other → **409**; `force:true` → 200; `unlock` → re-acquire OK. **Re-entrant for the holder** (own save never 409s; explicit lock survives a save). **UI**: Lock/Unlock button + holder badge driven by `GET /score-entries/lock/` |
| 5.3 audit verify | Audit panel "Verify integrity" → `chain intact — 4 events verified (linkage + payload hashes)` |
| FERPA student view | student gradebook grid: **0 inputs (read-only)**, only own row; student dashboard shows GPA/grades + Transcript PDF / Export CSV buttons |
| RBAC | instructor sees only own offerings (`?instructor_id=`); admin favorite 200 after re-seed (earlier 403 was the flush, not a bug) |
| **4.1/4.3 toolbar UI (2026-10-03)** | Instructor Gradebook shows ⤓ Export CSV (`csv_export` 200), ⤒ Import CSV → injected 2-row matrix → **review modal** ("2 rows read · 1 update", Charlie HW 36.00→34.50, unchanged Diana row excluded) → Apply → `csv_apply` 200 → **DB 34.50** + grid refetch + modal close. Lock: 🔓 Lock → `POST lock` 200 → badge **"Locked by you"**; edited + `bulk_scores` **200 while locked** (re-entrant fix) → **lock survives save**; 🔒 Unlock → `POST unlock` 200 → badge back to "No editing lock". Student role: **0 toolbar buttons, 0 editable inputs**. Console clean. |

### API contract notes

- `csv_apply` takes `offering_id` as a **query param** and cells carry
  `earned_score` (not `new_score` — that key is for `csv_diff` output).
- Lock release is `POST /api/score-entries/unlock/` (there is no
  `DELETE /lock/` — 405 by design). Lock status is
  `GET /api/score-entries/lock/?offering_id=N` →
  `{locked, lock_holder, mine}`; the lock action is **re-entrant for the
  holder** (a grader holding the lock re-acquires instead of 409-ing), and
  `bulk_scores` no longer releases a lock the caller already held — only
  the transient per-save lock is dropped. Non-member graders get 403 from
  `IsCourseMember` before any lock logic runs.
- `course-copy` body keys are `source_offering` / `target_term` (not
  `*_id`), route is `/api/course-copy/copy/` (the `url_path=""` action
  still nests under the basename).

## 6l. Phase 2 Sprint 10 — scheduling & resource management (Part III §3.2)

**47 tests in `tests/aviation/test_scheduling.py`; aviation suite 111 passing.**
Booking engine + duty-time management, wired to the Sprint 7 gates.

| Requirement | What shipped |
|---|---|
| 1. Automated scheduling + aircraft booking | `ResourceBooking` over aircraft type (optionally a **tail number**), instructor, student, stage. `POST /api/aviation/bookings/` (writes need `schedule.manage`) |
| 2. Conflict detection + alternatives | Aircraft / instructor / student conflicts → **409** `{code:"conflict", detail, alternatives}`; alternatives scan 06:00–20:00 in 30-min steps over 4 days, one per day, and are **free for every involved resource** |
| 3. Duty-time management | `DutyTimePolicy` (day/week flight hours, max consecutive days, `warn_at_percent`, `hard_block`) — warnings ride back on the created booking, breaches are **409 `duty`** with next-day alternatives; `hard_block=False` downgrades them to warnings |
| 4. Calendar visibility | Scheduling page **My schedule** vs **Operational** (`?view=mine|all`), plus `date_from`/`date_to`/`booking_type`/`status`/`student`/`instructor`/`aircraft_type` filters |
| 5. Type-certificate gate reused | `can_act_on_type` (Sprint 7) refuses a student with no/expired/revoked/future certificate → 409 `type_certificate` |
| 6. Prerequisite gate reused | `check_prerequisites` (Sprint 7) refuses a stage-gated lesson unless prerequisites are complete or an unexpired, approved `StageWaiver` exists → 409 `prerequisite` |
| 7. Audit | `aviation.booking_created` / `_updated` / `_cancelled` / `_deleted`, `aviation.duty_policy_created` / `_updated` / `_deleted`, `aviation.duty_status_read` (duty ledgers are personal data) |
| 8. Dispatcher roster | `GET /api/aviation/schedule-people/?role=&search=` (scheduler-only) returning id/name/role + the aircraft types each pilot is certificated for |

### Design decisions worth keeping

- **Half-open intervals**: a booking ending 10:00 and one starting 10:00 do not
  conflict (`start < other_end and other_start < end`).
- **Tail scoping**: a booking naming a tail claims that airframe (it also
  collides with type-level, tail-less claims); a booking with no tail claims
  the **whole type**. Case-insensitive on the tail.
- **Only `scheduled` holds a slot**: cancelled and completed bookings release
  it (a completed slot's hours live in the flight log, so it is never counted
  twice in duty).
- **One active duty policy per tenant** — enforced in `clean()` — because the
  scheduler resolves the active policy tenant-wide; two conflicting limit
  sets would make every refusal unauditable.
- **Cancelled/completed bookings are history**: the only edit they accept is
  `status=scheduled` (a reopen), which re-runs every gate.
- Refusals are **409 data, not authorization** — the same stance as the Sprint 7
  `can_act` probe; structural problems stay 400.

### Browser verification (2026-10-03, coordinator session at `/scheduling`)

| Step | Evidence |
|---|---|
| Operational view | 3 seeded bookings listed (flight C172, simulator FNPT-II, ground **cancelled**) with status badges and Cancel actions |
| Duty panel | Policy line "EASA training base (EASA) · warns at 80% · breaches are blocked"; "Look up" picker lists all 8 tenant users |
| Booking a clash | Form filled (C172 / Charlie / Bob / 16:00–17:00) → **409** → "**Double-booked** `conflict`" + "C172 is already booked 14:00–16:00 on 2026-10-03 (booking #207, Navigation — sector 4). Also busy: instructor Bob Instructor, student Charlie Student." + **three one-click free slots** (Oct 3/4/5, 07:00) |
| One-click alternative | Clicked "Oct 4, 07:00 AM – 08:00 AM" → POST **201** → table gained "Oct 4 · 07:00 AM–08:00 AM (60m) · Flight · C172 · Charlie Student · Bob Instructor · Conflict probe" |
| Duty lookup | "Look up → Charlie Student" → Day **7.5 / 8.0h** (amber bar + "7.5 of 8.0 daily flight hours used (80% threshold)"), Week 12.5 / 35.0h, Consecutive 2 / 6 |
| Cancel | Cancel on the new row → status **cancelled**, Cancel action gone, `aviation.booking_cancelled` in `audit_events` |
| Audit trail | `aviation.booking_created` → `aviation.booking_cancelled` → `aviation.duty_status_read` (coordinator + Charlie) |
| Console | Clean (only the deliberate 409 probe) |

### Seed data (idempotent, `--schema=test`)

`_seed_aviation()` adds a PPL syllabus + S1/S2 stages, C172/PA28/FNPT-II, type
certificates for both students and both instructors, the active "EASA training
base" policy, a week of flight-log hours (student1 is deliberately at 7.5/8.0h
today so the warning state is visible), three bookings, and a
`coordinator@aviato.test / coordinator123` account so the dispatcher role can
be exercised directly. `--clean` wipes the aviation tables too.

### Bug found & fixed while verifying

`duty_report()` built its warning list from window dicts with a `message` key
they never had — a **KeyError → 500** on any duty status in the warned state
(the tests had only covered the clean state). Windows now carry
`warned`/`breached` flags and the report composes the sentences.

### API contract notes

- `POST /api/aviation/bookings/` — 409 body is `{code, detail, alternatives}`;
  `code` ∈ `conflict | duty | type_certificate | prerequisite`. 201/200 bodies
  carry `duty_warnings` (array; empty when nothing is close).
- `GET /api/aviation/duty-status/` needs the **trailing slash** (`/duty-status/`).
- `GET /api/aviation/schedule-people/` returns `{count, results}` (not paginated).
- `aviation/competency-frameworks/import_easa_100ksa/` now accepts an optional
  `institution` (body or query) instead of always taking `Institution.objects.first()` —
  a tenant with several schools cannot otherwise say which one gets the framework.


## 6n. Phase 2 Sprint 11 — QMS/SMS + licensing (Part III §3.2, §3.8)

**44 tests in `tests/aviation/test_compliance.py`; aviation suite 155 passing;
`tests/api` + `tests/security` 743 passing.** Migration
`aviation/0005_complianceaudit_compliancefinding_and_more.py` (rollback rehearsed
0005 → 0004 → 0005).

| Requirement | What shipped |
|---|---|
| 1. QMS Tier 1 / Tier 2 | `ComplianceAudit` with `tier` (internal / external-authority), `standard` (ICAO Annex 19, Part-ORA/FCL, Part 141, CAAC MH/T 2016, Part-IS, internal) and planned → in_progress → closed |
| 2. Compliance monitoring audits | `ComplianceFinding` per audit (major / minor / observation, due date, closed-by), `GET /aviation/audits/{id}/report/` |
| 3. Corrective action tracking | `CorrectiveAction` — owner, due date, evidence list, verification notes, per-stage timestamps; `POST /corrective-actions/{id}/transition/` driven by `LEGAL_TRANSITIONS` |
| 4. Safety risk register | `SafetyRiskEntry` — likelihood × severity 1–5, derived `risk_band` + residual rating, controls, owner, review date, mitigate / accept / close; `GET /safety-risks/summary/` |
| 5. Licence tracking | `PilotLicense` (ppl/cpl/atpl/ir/instructor/mia/other, country issued) over `LicenceRecordBase` |
| 6. Medicals + expiry alerts | `MedicalCertificate`; `send_expiry_alerts()` fans out in-app alerts to pilot + instructor + coordinator, dry-run supported; `manage.py alert_licence_expiry` |
| 7. Type ratings + currency | `TypeRating` with `proficiency_check_due` → `proficiency_state`; `GET /aviation/currency/?user=&horizon_days=` = `can_fly` + blockers + next expiry |
| 8. Part-IS mapping | Idempotent 12-item IS.A catalogue import; `ComplianceRequirement` + `RequirementEvidence` with derived `coverage_state` (met / partial / gap); `GET /compliance-coverage/?authority=` |
| 9. Audit | `aviation.corrective_action_*`, `aviation.risk_*`, `aviation.currency_viewed`, `aviation.licence_*_alert_sent`, `aviation.compliance_evidence_recorded` |

### Design decisions worth keeping

- **Evidence before verification, and never your own.** `submit_evidence` requires a
  non-empty note; `verify`/`close` require evidence first; and the owner **cannot** verify
  their own action (`segregation_of_duties`) unless the caller holds `AUDIT_EXPORT`.
  Both are 409 refusals with `{code, detail}` — the UI renders the server's
  `allowed_transitions`, so it can never offer a move the server will refuse.
- **Risk bands are derived, never stored**: `initial_risk()` → `band()` for the
  initial rating and a separate residual chain, so re-scoring after controls never
  rewrites history.
- **A risk acceptance must name its accepter** — an unowned acceptance is not a
  decision, so `clean()` refuses it.
- **`coverage_state` is derived from evidence**, not a status field: *met* requires
  verified evidence, unverified evidence is *partial*, nothing is a *gap*. The
  compliance page records evidence per requirement with an explicit
  "record as verified" choice rather than silently asserting verification.
- **Currency reads another pilot only with QMS authority** (403 otherwise), and every
  read is audited — a duty ledger is personal data.
- **Live vs history**: `risk_summary()` counts open/mitigated/accepted risks. A closed
  risk is history, not health. (Found while verifying: the tab label counted live risks
  while the table below showed the whole register — the label now counts the register.)
- **Conditional unique constraints and DRF**: `UniqueConstraint(fields=[...],
  condition=~Q(reference=""))` makes DRF mark the field required, so `reference`/`code`
  are declared explicitly with `required=False, allow_blank=True`.

### Browser verification (2026-10-03, coordinator + tenant-admin sessions at `/compliance`)

| Step | Evidence |
|---|---|
| Corrective actions tab | 3 seeded actions across states (in_progress / evidence_submitted / open) with buttons rendered from `allowed_transitions` |
| Full workflow | "Re-issue the simulator ops card": **Start work** → **Submit evidence** (note required, recorded with the recorder's email) → **Verify** → **Close** |
| Segregation of duties | Verify clicked as the action's own owner → 409 banner "…officer or the auditor to verify"; the same click as tenant admin verified it |
| Safety risks | Register of 4 rows with initial → residual scores, band chips, review date, status and Mitigate/Accept/Close actions |
| Currency | Pilot picker → "Bob Instructor — instructor" → **Blocked**, 1 expired (instructor rating, −12 days), medical + C172 rating current, proficiency check in 200 days |
| Expiry scan | "Dry-run alert scan" → "3 pilot(s) with expiries in 30 days — would send 15 alert(s)." |
| Part-IS coverage | "25% covered · 3 met · 0 partial · 9 gap(s) · 9 mandatory gap(s)"; recording verified evidence on IS.A.1.1 → 4 met / 8 gaps; recording unverified evidence on IS.A.2.2 → **1 partial** |

### Seed data (idempotent, `--schema=test`)

`_seed_compliance()` adds three audits (closed / in_progress / planned), four findings
(one major actioned, one minor with two actions, two closed observations), corrective
actions seeded in **three different workflow states**, four safety risks across the
bands (one mitigated, one accepted by a named person, one closed), 3 licences / 4
medical certificates / 3 type ratings with one licence already **expired** (so the
currency tab opens with a real blocker) and three credentials expiring inside 30 days,
plus the Part-IS catalogue with three verified evidence links. `_clean()` wipes the
compliance tables first (they hang off users and aircraft types).

### API contract notes

- Workflow refusals are **409** `{code, detail, ...}`; structural problems are 400.
- `GET /api/aviation/currency/` reads **your own** currency; `?user=<id>` needs
  `schedule.manage` **or** `audit.export`, otherwise 403.
- Every aviation endpoint needs the trailing slash (`/safety-risks/summary/`).
- Conditional-unique fields (`reference`, `code`) are optional on the wire.
- New notification templates: `corrective_action_assigned`, `corrective_action_evidence`,
  `corrective_action_closed`, `licence_expiry_alert`.


## 6o. Phase 2 Sprint 12 — audit readiness + AI hardening (Part III §3.2/§3.8, A16)

**29 tests in `tests/aviation/test_audit_readiness.py` + 31 in
`tests/api/test_ai_governance.py`; aviation suite 184 passing.** Migrations
`aviation/0005_*` and `ai/0004_sprint12_ai_governance`, each rolled back and
re-applied cleanly.

### 1. One-click audit readiness (Part V/VI)

| Requirement | What shipped |
|---|---|
| 8 authorities | FAA (14 CFR §142), EASA (Part-ORA/FCL/IS), CASA (CASR 141), ANAC (RBAC 157), TCCA (CARs 705), DGCA (Part VII), GCAA (Part VIII), CAAP (Part 5) — each with its rule references |
| Complete traceability | `audit_package()` gathers syllabus, hours by kind + aircraft, endorsements (with signatures), training checks, type certificates, licences/medicals/ratings with expiry state, competency levels, waivers, day-by-day hours |
| Named gaps | Every requirement reports `met` + `evidence`; a gap names the **rule** that failed, not just "not ready" |
| Currency feeds readiness | Expired/revoked licences, medicals and due proficiency checks become blockers and fail the currency/medical lines |
| Export | `GET /api/aviation/training-records/{id}/export?authority=&as=json\|pdf` — the PDF is rendered with reportlab (as the education record), not weasyprint |
| Matrix | `GET /api/aviation/audit-readiness/` = pilot × authority readiness with `ready_for` and named gaps |

### 2. AI hardening & governance (§3.8, A16)

| Control | Where it is enforced |
|---|---|
| Region pinning | `ai/hardening.assert_region_allowed` — each provider declares its region (`local` for self-hosted); a call outside the tenant's policy raises `RegionRefusal` → 409 `{code, detail, region, allowed_regions}` |
| Self-hosted adapter | `SelfHostedBackend` serves Ollama / vLLM / LM Studio over the OpenAI-compatible wire format: no vendor key, `region="local"`, zero cost, JSON mode opt-in, long read timeout |
| PII redaction | `redact_pii()` — e-mail, phone, IBAN, Luhn-checked card, national id, passport, IP. Dates, times and "chapter 3-4-5" are **kept**: over-redaction destroys an aviation answer |
| Zero retention | `store=false` + `X-AviatoLMS-Zero-Retention` header; only hashes reach the log |
| Immutable log | `AIInvocationLog`: `save()` refuses updates, `delete()` refuses outright, and each row's SHA-256 chains onto the previous row's hash |
| Report / export | `report()` (volume, spend, residency, redactions, chain status) and CSV `export()`, both `audit.export`; reading needs `ai.audit.view` or `audit.view` |
| Tenant policy | `AIDataPolicy` per institution or tenant-wide; changes audited with before/after |

### Design decisions worth keeping

- **Region pinning runs before the backend is built.** Refusing after the client
  exists meant a refused call could be reported as "could not create backend" when
  the provider simply had no API key — the audit trail would have lied about *why*.
- **The catalogue is data.** `Requirement` records carry `label`, `reference` and a
  `check` callable; adding an authority is a dict entry and the matrix, gap report,
  PDF and exports all follow.
- **A syllabus is attributed, never guessed.** Progression records resolve it first;
  then the institution; then, only when the tenant has exactly one course, it is
  attributed with `resolved_by="sole_tenant_syllabus"` — visible in the evidence. With
  two courses on file we report a gap instead: a wrong course attribution is worse
  than an honest gap a human resolves.
- **Reading the AI log ≠ exporting it.** `require_any_perm` (new in `core_platform/rbac.py`)
  lets `ai.audit.view` *or* `audit.view` read the rows while `audit.export` stays
  platform-admin-only for the report, the CSV and the chain check.
- **Never `?format=`.** DRF reserves `format` for content negotiation and answers 404
  for a value it does not know — both the AI export and the audit-package export read
  `?as=` instead, or a typo looks like a missing route.
- **A mitigated risk is still live register health** (Sprint 11 follow-up): closed
  risks are history; the Compliance tab label counts the register, the health line
  counts live risks.

### Bugs found & fixed while verifying

1. `redact_pii` mangled aviation prose twice — first a date range (`2026-10-03`), then
   a UK phone group (`07700 900123`). Fixed with a date-shaped guard and a
   digit-count guard, plus tests that assert dates, times and lesson numbers survive.
2. The AI invocation log's `report()` verified the hash chain against the queryset's
   **newest-first** default ordering, so a valid chain read as broken. `verify_chain()`
   now sorts by id — the only order a chain means anything in.
3. The seed's compliance rows left `risk_summary()` counting 2 while the register
   showed 4; the tab label now counts the register and the health line counts live
   risks.
4. `AIInvocations` crashed on rows whose `redactions` payload predates the summary
   fields (`labels.map` of undefined). The UI now derives labels from either shape.
5. The audit-readiness tab showed PDF/JSON export links to users who would get 403 —
   export now renders only for `audit.export` holders and says why when it is absent.

### Test-isolation note

`tests/api/test_ai_governance.py` clears the AI tables **before and after** each test:
the shared `test` schema carries seeded governance rows (a tenant data policy and six
invocations), which otherwise inflated every count in the file. Aviation suites keep
the "own rows only" discipline the rest of the project uses.

### API contract notes

- `GET /api/ai/data-policy/` returns the defaults when nothing is saved (with
  `configured: false`) rather than 404, so the UI always has something to render.
- `GET /api/ai/preflight/` answers **409** `region_refused` for a forbidden provider —
  the same body shape the evaluation path refuses with.
- `GET /api/aviation/audit-readiness/{id}/` and `?authority=` need the trailing slash
  and must not be built by concatenating a base that already ends in one.


## 6p. Phase 3 Sprint 13 — classroom & session management (Part III §3.5, A8)

**43 tests in `tests/operations/test_classrooms.py`; operations suite 43 passing,
aviation 184 unaffected, api 610 and security 164 green.** Migration
`operations/0001_initial.py` rolled back to zero and re-applied cleanly.

### What is verified

1. **Registry** — physical / virtual / hybrid rooms; a code is unique per
   institution; a physical room must declare seats and no room may claim more
   than 500; a virtual room fits any headcount. A room holding scheduled
   bookings cannot be deleted.
2. **A clash is refused, never overwritten** — `book/` answers **409** with
   `code/detail/overlapping/alternatives`. The overlapping session carries its
   title, type, window and instructor, so the coordinator knows *what* stands in
   the way rather than just that something does.
3. **The alternatives are real** — ranked rooms first, then free slots in the
   requested room. Capacity-aware: a 12-seat room is never offered for 30
   students. With a single-room estate the fallback becomes *times*, so the
   refusal always carries a way out.
4. **Half-open intervals** — 10:00–11:00 and 11:00–12:00 do not clash; a 10:30
   start and a 15-minute intrusion both do. The boundary case is asserted
   directly because that is where booking engines are usually wrong.
5. **Availability is derived** — the hour strip marks every teaching hour free
   or in-use with the holding session, and `booked_hours`/`utilisation_percent`
   are computed from the bookings (2h of a 14h day ⇒ 14%), never stored.
6. **Only `scheduled` holds a room** — cancelling releases the slot for a
   neighbour (and is idempotence-safe); completing a session also releases it,
   because a finished session is history and must not block a future booking in
   the same window.
7. **Structural problems stay 400** — room too small, booking in the past, end
   before start, a window over twelve hours. None of these are conflicts, so
   none of them answer with alternatives.
8. **Day conflicts are an audit aid** — `ClassroomBooking.clean` prevents an
   overlap on the write path, so `GET /classroom-conflicts/?date=` reports only
   what an import or a direct write left behind. A cancelled overlap does not count.
9. **Authority** — a student reads the estate and books nothing; writes need
   `schedule.manage`; anonymous callers are refused.

### Bugs found while verifying (all fixed)

- **Campus time was being re-rendered in the browser's zone.** The server owns
  the room (slots are built in `settings.TIME_ZONE`) but the UI formatted
  through `toLocaleString`, so a clash the server described as `09:00–12:00`
  appeared to the coordinator as `10:00 AM–01:00 PM` on a machine east of
  campus. Fixed by declaring the zone: availability, the calendar, day
  conflicts and every 409 now carry `timezone`, and the client formats with
  `Intl.DateTimeFormat({timeZone})`. Wall-clock picks from `<input type=date>`
  and `type=time` are converted against the same zone rather than the laptop's.
  This was invisible to tests — every test and the server share one clock — and
  only surfaced because the browser was checked against the API response.
- **`NotificationService.send` is keyword-only.** The classroom fan-out was
  written with positional arguments and raised `TypeError` at the end of a
  successful booking — the room was booked but the instructor never heard
  about it. Caught by `test_a_booking_records_the_instructor_and_notifies`.
- **`from accounts.models import User`** does not exist in this project
  (the model is `accounts.models.custom_user.CustomUser`); assigning an
  instructor to a booking raised `ImportError`.
- **The operations app was mounted at `api/`, not `api/operations/`**, so
  every endpoint 404'd with `text/html` — the DRF-shaped errors that let it
  pass unnoticed until a test read `.data` off an `HttpResponseNotFound`.

### Test-suite problems found and fixed (pre-existing, not caused by Sprint 13)

- **`tests/aviation/test_training_records.py` used the OS clock.** 28 tests
  dated entries with `datetime.date.today()` while the application validates
  against `timezone.localdate()` (campus time). On a machine east of campus
  the OS date is a day ahead between local midnight and campus midnight, so
  every "performed today" entry arrived future-dated and was refused —
  `A check cannot be performed in the future.` The application invariant was
  right; the test clock was wrong. Replaced with a `_today()` helper reading
  the application clock, which also makes the file pass for any runner in any
  zone at any hour.
- **`tests/api/test_gradebook_ferpa_guard.py` leaked rate-limit state.**
  `ferpa_guard` counts in the shared Django cache (Redis in production), which
  is process-global and is *not* rolled back with the test transaction, so an
  earlier guard read in another file spent part of the actor's burst budget and
  `test_rotating_endpoints_cannot_dilute_burst` only passed when that file ran
  first. Added an autouse fixture that clears the cache before and after each
  test; the file now passes in file order and in random order.
- **`tests/operations` fixture cleaned up in the wrong direction.** The
  autouse fixture deleted rows in teardown, which is inside the test's
  transaction and therefore rolled back — so the five seeded rooms and
  fourteen seeded sessions leaked into every test. Deleting *before* the test
  (the discipline the aviation suites already use) fixed it: 43/43 with the
  demo data present.

### Environment notes (not product defects)

- The shared `test` schema is seeded for browser work. Browser activity leaves
  rows in `test.audit_events`, and `tests/api/test_attendance_report.py` reads
  that table as its FERPA baseline — 3 failures until
  `truncate test.audit_events restart identity`. Cleared before the final run.
- `manage.py runserver` does **not** accept `--schema`; the tenant is resolved
  from the `Host` header (`test.localhost`).

### API contract notes

- `POST /api/operations/classroom-bookings/book/` is the write path the UI
  uses; the plain `create/` remains for imports. A clash is **409**, everything
  structural is **400**.
- `GET /api/operations/room-calendar/?days=` takes a **window in days** (default
  30, clamped 1–365), not a list of sampled dates — a month grid with holes in
  it is not a calendar.
- Reading the estate needs authentication only; every write needs
  `schedule.manage`. The UI mirrors this with `hasAnyRole` but the API stays
  the authority.


## 6q. Phase 3 Sprint 14 — instructor availability & assignment (Part III §3.6, A9/I8)

**40 tests in `tests/operations/test_instructors.py`; operations suite 83 passing
(43 Sprint 13 + 40 Sprint 14), aviation 184, api 610 and security 164 green.**
Migration `operations/0002_classroominstructorassignment_and_more` rolled back to
zero and re-applied cleanly.

### What is verified

1. **Declared availability** — recurring weekly windows, effective-dated so
   last term's declaration does not authorise this term's timetable; a window
   must end after it starts; a day *name* is accepted and normalised to an index.
2. **Live status is derived, never stored** — nobody declared means
   **unavailable**, not free; a covering declaration reads available; a
   `preferred` declaration is distinguishable; an **approved** absence reads on
   leave; a **pending** request does not; and *working wins over leave* — an
   instructor demonstrably in session is not shown as on leave, because that
   would hide a real conflict.
3. **The board sorts exceptions first.** A board sorted alphabetically makes you
   read to find the problem; in-session and on-leave lead.
4. **Cross-booking conflict detection** — the point of the sprint. An instructor
   booked to *fly* (Sprint 10 `ResourceBooking`) cannot also be assigned to a
   room session (Sprint 13 `ClassroomBooking`), and neither earlier engine could
   see it because each knew only its own table. Back-to-back is not a clash.
5. **An assistant is as busy as a nominal teacher** — `room_commitments` reads
   both the booking's teacher and its staffing rows.
6. **The refusal carries the way out** — 409 with the clashing commitments, the
   covering absence (naming the substitute), the duty warnings, and the
   instructors who *are* free.
7. **Absence blocks assignment, pending does not**; approval is a coordinator's
   act and a second approval is a 409; the instructor is notified.
8. **Duty** — a warning is not a refusal, and a `hard_block` policy refuses;
   the surrounding day's standing travels with the commitments view.
9. **Workload merges both tables** — room sessions plus flight hours in one
   load, by day, with duty delegated to the Sprint 10 ledger.
10. **Unified calendar** — rooms and aircraft in one sorted feed, with
    `by_resource` counts; **coverage gaps** — declared-but-unstaffed hours,
    deduplicated per person, naming *which* hours are open.
11. **Authority** — an instructor declares only their own hours and reads only
    their own board row and workload; a student can read neither.

### Bugs found while verifying (all fixed)

- **The whole week was being projected as one candidate booking.** The workload
  view called `duty_warnings_for(instructor, start_of_week, end_of_week)`, and
  that helper asks "what if this window were a booking?" — so a coordinator was
  told the instructor "would reach **168.00** flight hours on a day". The helper
  is right for *assignment* and wrong for a *standing report*; the standing now
  derives from `duty_report`'s per-rule windows, which already carry
  used/limit/percent. Only visible in the browser — the numbers are internally
  consistent, just nonsense.
- **Two shapes for one concept.** `check_duty` returns structured
  `DutyIssue` objects; `duty_report` returns human-readable *strings* because
  the Sprint 10 page renders them verbatim. The new UI assumed objects and
  rendered an empty `<li>` per warning. The workload payload now carries the
  structured form alongside the strings rather than replacing the Sprint 10
  contract.
- **`AvailabilityManager` refused self-declaration.** The permission class
  allowed any write only with `schedule.manage`, so the *common* case — an
  instructor declaring their own hours — was a 403. It now allows a write that
  names nobody (self) or names the request user; the view re-checks.
- **`instructor` was required on the availability serializer.** DRF infers
  `required=True` from the non-nullable FK, so the self-declaration payload that
  omits it was rejected. Declared explicitly optional.
- **`weekday` rejected a day name.** An `IntegerField` validates before
  `validate_weekday` runs, so `"Tuesday"` failed in the field's own validation.
  A small `DayField` now accepts a name or an index and renders the index.
- **`AssignmentRequestSerializer` required `booking`**, which the URL already
  carries — one source of truth, and no way for the two to disagree.
- **`datetime.date.today` without the call** in
  `InstructorAvailabilityWindow.minutes`, raising `TypeError` on any row.
- **Staffing matched zero seeded sessions** because the titles carry a course
  prefix (`PPL Ground School — Air Law`) and the seed used an exact match on the
  bare lesson name.

### Test-suite problems found and fixed

- **The clash tests asserted the opposite of their names.** They booked a second
  session at 14:00–16:00 against a first at 09:00–11:00 — no overlap — then
  asserted a 409. Two tests also booked both sessions in the *same* room, which
  Sprint 13 correctly refused first. A person-clash needs two rooms.
- **Week-scoped tests placed sessions outside the week they read.** The workload
  view defaults to the *current* week, and on a Saturday evening "this week" is
  already spent, so the booking engine's own past-guard refused them. Tests now
  anchor on next Monday and pass `week_of`.
- **The operations roster fixture did not own `ResourceBooking`**, so seeded
  aviation bookings leaked into the unified-calendar counts (4 aircraft entries
  where 1 was expected).

### Environment notes

- `manage.py runserver` does not accept `--schema`; the tenant comes from the
  `Host` header (`test.localhost`).
- The demo board reads "unavailable" for everyone outside declared hours,
  because the application clock (UTC) was ~00:30 during verification and the
  roster declares 07:00–20:00. That is the correct answer, not a bug — probing
  a 10:00 instant two days out yields `in_session` / `on_leave` / `available`
  exactly as designed.

### API contract notes

- `GET /api/operations/instructor-board/` needs `schedule.manage`, or being an
  instructor — who then receives `scope: "self"` and one row.
- `POST /classroom-bookings/{id}/assign/` takes only `{instructor, role,
  enforce_declaration}`; the booking is the URL. `enforce_declaration` is
  opt-in because working outside a declared window is often legitimate.
- `GET /instructors/{id}/workload/` accepts `?week_of=YYYY-MM-DD`.
- `GET /coverage-gaps/` accepts `from`/`to` and returns per-gap `hours`
  (which hours are open) plus deduplicated `free_instructors`.


## 6r. Phase 3 Sprint 14 (cont.) — staffing a session from the Classrooms page

**5 tests in `tests/operations/test_instructors.py::TestRosterOnTheBooking`;
operations suite 88 passing (43 Sprint 13 + 40 Sprint 14 + 5 roster). Full
regression 1046 passed — operations 88, aviation 184, api 610, security 164.**

Sprint 14 built the assignment engine and left the *act* of staffing on
another page, so a coordinator who chose a session had to leave the list,
open the board, remember an assignment id and come back. The engine already
answered 409 correctly; nobody could see it where the work happens.

### What is verified

1. **The roster rides along with the booking.** `assignments` on both the
   detail and the list payload, so the table can render the crew and the
   unstaff button without a second round-trip. Prefetched
   (`assignments` with `instructor` and `booking` selected) because an
   assignment's `start_at`/`end_at` are properties that reach back through
   its booking — a naive `assignments__instructor` prefetch would have left
   one query per row.
2. **Nominal teacher and roster are complementary, not duplicates** — a
   booking with `instructor` set and no staffing rows is not a bug.
3. **Unstaffing shrinks the roster** and releases the person, so a session
   can be re-staffed without cancelling and re-booking the room.
4. **Browser-verified, end to end**: the picker (driven by the live board,
   free people first, nobody hidden), the selected person's live status and
   the reason for it, the role, and the opt-in "refuse anyone who has not
   declared these hours" switch.
5. **The cross-booking refusal reads in one screen** — the headline, then
   each clashing commitment with its **source badge** (`FLIGHT` / `SIMULATOR`
   / `GROUND SCHOOL` / `ROOM`), label, reference, campus-local window and
   whether it counts as duty; then the covering absence (category, reason,
   window, who is covering), the declaration problem, and the duty warnings
   coloured by severity.
6. **The alternatives are one click** — unlike the room-alternative buttons,
   which pre-fill a form because booking has several fields, taking a free
   name *is* the whole action, so it assigns immediately and the row
   updates in place. Verified: refusal → click `Casey Flight (declared)` →
   roster shows `Casey Flight LEAD`, and the unstaffed counter fell from 7
   to 6 of 14.
7. **One refusal at a time.** The banner is keyed to the open row, so a
   refusal from the session you just closed cannot appear over the next one;
   changing the pick clears it.

### Findings worth keeping

- **The demo clash was a room clash, not the flight one.** The seeded
  5–6 Oct ground-school `ResourceBooking`s are `cancelled`, and
  `flight_commitments` filters `status="scheduled"`, so they are correctly
  invisible to the engine. A verifier who expects the seed's flight to
  produce a flight refusal will read correct behaviour as a miss — probe
  the 5 Oct 09:00 session with Grace Professor (`FNPT-II` simulator
  booking 267) for a genuine aircraft-side cross-booking.
- **The seeded estate disappears from the shared `test` schema** when it has
  been wiped by something outside the suites: the Classrooms page renders
  empty with "Every scheduled session is staffed (0 in all)". Re-run
  `manage.py seed_tenant_data --schema=test`. The suites' own pre-test
  deletes are *not* the culprit — verified by counting rows after a run:
  5 rooms / 14 bookings / 8 assignments survived a full
  `tests/operations` run.

### API contract notes

- `GET/POST /api/operations/classroom-bookings/` now carry `assignments`
  (`id`, `instructor`, `instructor_name`, `role`, `start_at`, `end_at`).
  The roster's own write endpoints are unchanged: `POST
  /classroom-bookings/{id}/assign/` and `DELETE
  /classroom-assignments/{id}/`.


## 6s. Duty ledger consolidation — one limits query service (Phase 3 cross-sprint)

**21 new tests in `tests/aviation/test_duty_limits.py`; aviation 205 passing
(184 + 21). Full regression: operations 88, aviation 205, api 610, security
164 — 1067 passed.** No migration: the service is code, not data.

### What it replaces

Three readings of the same three regulatory numbers existed:

| Surface | Implementation | Shape |
| --- | --- | --- |
| Booking write | `scheduling.check_duty` | `DutyIssue` objects |
| Duty panel (`GET /aviation/duty-status/`) | `scheduling.duty_report` | windows **+ prose strings** |
| Instructor workload | `instructors._warnings_from_windows` | rebuilt from the panel's windows, with its own prose |

The third existed only because the second was unstyleable prose: it parsed
the windows back into structured warnings and wrote **new sentences**, so the
same breach could read "Duty limit reached: 7.5 of 8.0 flight hours on
2026-10-04 (EASA training base)." on one page and something else on another.

### What it is now

`aviation/services/limits.py` — `active_policy()`, `limit_windows()`,
`duty_issues()`, `duty_status()`. One `LimitWindow` dataclass per rule (day,
week, consecutive days) decides `used`, `projected`, `severity`, `code` and
the message; a standing report and a candidate projection differ only by the
verb ("has reached" / "would reach"). `check_duty` and `duty_report` are gone;
`check_duty` remains as a two-line delegation for the booking gate, because it
takes *participants* rather than one person.

**The string warnings are retired.** `duty_status()` answers `issues` (each
with `severity`, `code`, `unit`, used/limit/projected) and there is no `warnings`
key anywhere — asserted explicitly, so the shape cannot creep back in.

### Verified

1. **Both questions, one computation** — a standing report and a projection of
   the same person agree on `used`; only `projected` moves.
2. **Severity is decided once** — healthy, approaching, breached-with-hard-block,
   breached-under-soft-policy, including the last one: severity `warning` but
   `code` stays `duty_day`, because the code names the *rule*, not the
   enforcement decision. This was the one real regression the first draft
   introduced, caught by `test_soft_policy_warns_instead_of_blocking`.
3. **Cross-surface equality** — `check_duty([p], …)` is byte-identical to
   `duty_issues(p, …)`; `workload()["duty_warnings"]` **is**
   `duty_status()["issues"]`. These are the two assertions the old code could
   not have passed.
4. **No policy means nothing to enforce** — no windows, no issues,
   `enforced: false`, from every entry point.
5. **The streak is measured through today**, so a day with no activity reads 0
   standing, while a candidate booking on that day makes it count.
6. **Browser-verified on both surfaces**: the Scheduling duty panel renders a
   breached day as a red bar plus a red pill reading *"Bob Instructor has reached
   7.5 flight hours on 2026-10-04, over the 1h daily limit (EASA training
   base)."*, and the Instructors workload's "Duty standing" shows the identical
   sentence for the same rule — which, before this change, they did not.

### API contract changes

- `GET /api/aviation/duty-status/`: **`warnings` removed**, `issues` added.
  Windows gain `unit`, `used`, `limit`, `severity`, `code`; the per-window
  keys (`used_hours`, `limit_hours`, `date`, `week_start`, `days`) are kept.
- `GET /api/operations/instructors/{id}/workload/`: `duty.warnings` removed,
  `duty.issues` added; `duty_warnings` is now the same list verbatim rather
  than a re-derived copy.
- Booking create/update `duty_warnings` unchanged (already structured), plus a
  `unit` field.


## 6t. Phase 3 Sprint 15 — simulator fleet, maintenance & session logging (Part III §3.2)

**51 new tests in `tests/aviation/test_simulators.py`, across registry, board,
booking, session logging, maintenance, utilisation and compliance.** Migration
`aviation/migrations/0006_simulator_alter_flightlogentry_source_and_more.py`.

**Full regression: operations 88, aviation 256, api 609, security 164 —
1118 passed** (`pytest tests/operations tests/aviation tests/api tests/security`,
12m55s, no xdist). Frontend gates clean: `tsc -b`, `oxlint`, `npm run build`.

### What it adds

`Simulator` (the unit in the registry), `SimulatorMaintenance` (the work on a
unit) and `SimulatorSession` (a delivered session, OneToOne to the Sprint 10
booking it came from). `aviation/services/simulators.py` answers one question —
*what can we actually put a student in right now?* — and derives the answer:
`unit_state` resolves retired › maintenance › in use › reserved › available, all
server-side, and `fleet()` returns exceptions first.

The hours are not retyped. `log_session()` writes the `FlightLogEntry` **and**
the `SimulatorSession` in one transaction, completes the booking, and the hours
land in the training record through the existing `hours_summary`/`regulatory`
path — so simulator time counts toward `FCL.210(a)` because it is the same
record, not a parallel tally.

### Verified

1. **A unit's standing is derived, never stored** — flipping a maintenance
   record to `in_progress` moves the board from *available* to *maintenance*
   with no other write, and completing it re-arms the unit.
2. **A maintenance window only blocks the window it covers** — a calibration
   running today refuses a booking for today but does *not* refuse logging the
   session that already happened yesterday. This is what `overlaps()` (a
   half-open interval test) exists for; the first draft compared dates and
   locked the unit for the whole day.
3. **A refusal carries somewhere to go** — the 409 names the *other units of the
   same type* that are free, not just "unavailable".
4. **Logging is once only** — a second attempt is refused, as is logging a
   booking that never started, one that was cancelled, or one naming a unit that
   is not in the registry. A 25% overrun ceiling catches a slot logged as
   far longer than it was booked.
5. **Reads are open, writes are gated** — the board, the bookings and the
   maintenance record are readable by any enrolled user (a student needs to see
   what is free before asking); booking, logging and scheduling maintenance all
   require `schedule.manage`, re-checked server-side.

### Bugs this sprint found

- `FlightLogEntry.source` was `max_length=10` against a 17-character choice
  value — `E009`, which only surfaces on a migration run.
- `institution` is read-only on the serializer, so `perform_create` has to
  derive it from the aircraft type rather than trusting the payload.
- DRF does not map `UniqueConstraint` to a field error: a duplicate unit code
  was a 500. `_validate_unique_code` turns it back into a 400.
- `log_entry = IntegerField()` on a `OneToOne` returns the *row*, not the id, so
  the session payload serialised a nested object where a number belonged.
- `board` and `utilisation` were missing from the viewset's open-reads list, so
  the page a student is entitled to see answered 403.
- The compliance payload used `sessions` for **both** the hour count and the
  session rows. The count kept the name; the rows became `session_log`.

### Cross-sprint seam bug (worth naming)

The Sprint 10 seed created a `booking_type="simulator"` booking naming only an
*aircraft type* (`FNPT-II`), leaving `tail_number` blank. That was harmless
while "simulator" just meant "book against this type". Once Sprint 15 gave the
fleet real units, it became a phantom: a scheduled booking with no unit that
the board could not account for, the logging form could not resolve, and the
bookable worklist offered as **"· Mon, Oct 5, 10:00 AM · Diana Learner"** — an
option with no unit in it. The seed now names the unit (`TAIL_FOR_KIND`), and
`_seed_simulators`'s idempotency wipe was fixed alongside it: it passed
`list(units)` (Simulator **objects**) to `tail_number__in`, which matched
nothing, so a re-run silently stacked a second timetable on top of the first.

### Browser-verified

Coordinator at `/simulators`, all four tabs: **Fleet** (4 units, exceptions
first, live counts, utilisation), **Book & log** (4 logged sessions, the
bookable worklist, write-to-record and cancel), **Maintenance** (open records
with next-due and out-of-service flags, plus schedule-a-check), **Hours**
(authority selector, hours against `FCL.210(a)`, the sessions behind the
number).

Two presentation defects were found this way and fixed:

- The **available** branch of `unit_state` spent its `detail` on the
  qualification level and location — which the board card already prints on the
  same line — so a free unit read *"Flight Navigation Procedural Trainer (FNPT)
  · Simulator hall · Flight Navigation Procedural Trainer (FNPT) · Simulator
  hall"*. Every other status spends `detail` on the fact that is *not* already
  on the card; an available unit now names its hardware instead.
- The logged-sessions table printed `{log_entry} → log #{log_entry}` — the same
  id twice. It now reads `booking 965 → log #6191`, which is the link the row is
  actually evidence of.

One honest-representation fix rather than a cosmetic one: **"SESSIONS 3" beside
a two-row list** read as a missing session. Both numbers were right — the count
is every simulator entry in the record, the list is only the entries a unit can
be named against, and the seed carries one manual entry with no bay behind it.
The card is relabelled **Log entries** and the page says so out loud when the
two differ.

### API surface

`/api/aviation/simulators` (+ `board/`, `utilisation/`, `book/`),
`/api/aviation/simulator-sessions` (+ `log/`, `cancel/`, on the **booking** id),
`/api/aviation/simulator-maintenance` (+ `complete/`),
`/api/aviation/simulator-compliance/` (`?user=&authority=`).

## 6u. Phase 3 Sprint 16 — certificate lifecycle (Part III §3.4, S7/I7/A7)

**60 tests in `tests/aviation/test_certificates.py`**, across templates, the six
stages, pass-mark blocking, role enforcement, stage order, visibility, download,
public verification, audit, the desk, signing and rendering. Migration
`aviation/migrations/0007_certificate_lifecycle.py` (reversible).
`python-docx>=1.1` added for the Word artefact.

**Full regression: `pytest tests/operations tests/aviation tests/api tests/security`
— 1178 passed, 0 failed (15m56s, no xdist).** Frontend and Django gates clean:
`tsc -b`, `oxlint`, `npm run build` (2.28s), `check_i18n_keys.py` (269 keys ×
5 locales), `manage.py check`, `makemigrations --check` (no changes detected).

### What it adds

Six models (`CertificateTemplate`, `CertificateRun`, `ExaminerResult`,
`CertificateSigningIdentity`, `CertificateStageEvent`, `Certificate`) and one
engine, `aviation/services/certificates.py`. `CertificateRun.STAGE_ORDER` is the
rule the engine walks and nothing else may move `run.stage`:

    course_completion → examiner_assessment → pass_mark_verification
    → admin_approval → certificate_generation → student_release

A stage is entered by *performing* it — there is no PATCH on a run. Every
function takes the actor, checks what the actor may do, and writes a
`CertificateStageEvent` **whether the attempt succeeded or was refused**, because
"examiner tried to approve their own certificate" is a fact an auditor wants to
find. Refusals come in two kinds and the split is the API contract: **403** is
about the *actor* (nothing they sent will ever work), **409** is about the *run*
(send it again after the other side acts, or follow `remediation`).

`visible_certificate(run)` is what makes "appears only after approval" a single
rule rather than a condition repeated per serializer: before release it returns
`None`, and the student sees "Pending approval", never the number, the bytes or
a download link.

### Bugs found and fixed during the sprint

The interesting ones are in the engine, not the UI.

- **Refusals rolled back their own audit rows.** Every stage function was
  `@transaction.atomic` *and* validated inside it, so a refusal raised, the
  transaction rolled back, and the audit row it had just written went with it.
  The blueprint's "blocked **and logged**" guarantee silently did nothing — the
  seed proved it: 0 certificate rows in schema `test`, all 30 in `public`.
  Validation now happens *outside* and `with transaction.atomic():` wraps only
  the writes. No function-level `@transaction.atomic` remains.
- **`verify_pass_mark` raised without blocking.** A failing run was left
  `in_progress` and healthy-looking, so the very next call — the remediation it
  had just promised — was refused with *"Only a blocked run needs remediation."*
  Rewritten around a single `reason`, a single blocked state and a single code;
  the refusal is **returned from** the transaction and raised after it, so the
  block commits.
- **`?format=pdf` is not a free parameter.** DRF reserves it for renderer
  overrides; with only `JSONRenderer` registered the framework answers **404**,
  which is indistinguishable from a broken link in a browser. The download
  endpoint is `?as=pdf` / `?as=docx` (the convention `aviation.audit_views.py`
  already used), and a regression test pins that `?format=pdf` stays 404.
- **reportlab 5 changed `QrCodeWidget.draw()` to return a `Group`** instead of
  mutating itself. The old code imported a module that does not exist, and a
  "fix" that merely stopped throwing produced a certificate with **no QR and no
  error**. `qr_drawing(payload, side=68.0)` is extracted and the test counts the
  drawn rectangles (>40), because "the certificate *has* a verification code"
  passes even when the QR silently fails to draw.
- **The override in `mark_delivered` used `COURSE_EDIT`** — a permission *every
  instructor holds*, so any instructor could sign off somebody else's course.
  Now `actor.is_staff`, and authority is checked **before** the stage so an
  outsider never learns which stage the run is sitting at.
- `_audit(event, …)` collided with callers passing `action=` in the metadata
  kwargs (`TypeError: got multiple values for argument 'action'`); `record_result`
  returned an `ExaminerResult` where every other stage returned the run, so the
  frontend got two shapes from one page. Both fixed at the source rather than
  special-cased in the caller.
- `generate` 500'd on a run with no template. It is now a clear 409 `no_template`
  with `remediation: {action: "create_template"}`.

### Browser verification (the gate that found the rest)

Walked as all five roles: instructor → examiner → coordinator → admin →
student. The run panel opens **above** the desk (on a six-table page it used to
open off-screen), the action for the current stage is enabled only for the roles
that own it, and the pair-of-eyes rule holds — an examiner who records a result
cannot verify it.

Three findings came only from the browser:

- **Every printed QR code was dead.** `verification_url()` built from the global
  `SITE_URL`, i.e. the **apex** domain — and django-tenants picks the schema
  from the `Host` header, so the request resolved to the *public* schema, the
  tenant urlconf never loaded, and the code **404**d. Opened the URL from an
  incognito tab: *"Page not found"*. `_public_origin()` now derives the base
  from the tenant's own registered `Domain` row (the string django-tenants
  actually matches on), falling back to `SITE_URL`; `CERTIFICATE_VERIFY_BASE_URL`
  overrides it for deployments where the tenant domain is not publicly
  reachable, which is also how dev gets a port. The regression test does not
  assert on a string: it takes the host **out of the generated URL** and uses it
  as `SERVER_NAME`, so an apex-domain regression fails as a 404.
- **The desk showed revoked certificates as issued.** `run_view` correctly
  reported `status_label: "Revoked"`, but the desk table rendered the raw
  lifecycle `state`, so a dead certificate sat in the Issued bucket as a green
  "completed" chip. `runStanding()` now gives a released run its certificate's
  standing.
- **The panel did not follow its own revoke.** `revoke()` returns the run, but
  the client typed it as `IssuedCertificate` and the mutation discarded the
  response, so the open panel kept offering a Revoke button for a certificate
  that was already dead — the operator's next move would be to revoke it twice.

Also verified by hand: PDF download (`%PDF`, 3941 bytes, `Content-Disposition:
attachment`) and DOCX (`PK`, 36772 bytes) over `?as=`; the public verify page in
a logged-out incognito tab returning `{found, valid, certificate_number, holder,
course, institution, issued_at, signature_method, signing_identity, revoked}` and
no score, no internal id, no template; and the Templates tab rendering both
seeded templates with their placeholders.

### Test hygiene

`frontend/scripts/check_i18n_keys.py` was added during Sprint 16 after an
accidental `git checkout -- frontend/src/i18n/locales/` destroyed every
uncommitted Sprint 10–16 translation (269 keys × 5 locales, unrecoverable from
stash, `dist` or `fsck`). All five locales were reconstructed by hand. A missing
key is now a gate failure rather than a raw `nav.certificates` typed into the
sidebar. Those files have **duplicate keys** — a `json.loads`/`json.dumps` round
trip silently collapses them, so edit them as text.

### API surface

`/api/aviation/certificate-runs` (+ `desk/`), `/api/aviation/certificates`
(+ `mine/`, `download/?as=pdf|docx`, `revoke/`), `/api/aviation/certificate-templates`
(+ `preview/`), and the unauthenticated `/api/certificates/verify/<code>`.

## 6v. Phase 3 Sprint 17 — live classroom integration (Part III §3.3, S6/I6)

**46 tests in `tests/lti/test_live_sessions.py`**, across providers, scheduling,
joining, attendance capture, recordings and the API. Migration
`lti/migrations/0003_live_classroom.py` (reversible — applied, reverted and
reapplied against schema `test`).

**Full regression: `pytest tests/operations tests/aviation tests/api tests/security
tests/lti` — 1224 passed, 0 failed (21m, no xdist).** Frontend and Django gates clean:
`tsc -b`, `oxlint` (0 warnings in the new files; 15 pre-existing project-wide,
none from this sprint), `npm run build`, `check_i18n_keys.py` (271 keys × 5
locales), `manage.py check`, `makemigrations --check` (no changes detected).

### What it adds

A live classroom is a **layer on top of LTI 1.3**, not a second integration
sitting beside it. `LiveProvider.tool` is a real `LtiTool`,
`LiveSession.deployment` is a real `LtiDeployment`, and the signed URL the
browser is handed is the platform's own OIDC third-party-initiated login
initiation — so a student joins without a second login and the launch that
returns carries the platform's identity, not the provider's.

Four models (`LiveProvider`, `LiveSession`, `LiveAttendance`, `LiveRecording`)
in `lti/models_live.py`, re-exported from `lti/models.py` (without the
re-export `makemigrations` finds nothing to do). One engine,
`lti/services_live.py`. `lti/adapters.py` holds the provider adapters —
`GoogleMeetAdapter`, `ZoomAdapter`, `MicrosoftTeamsAdapter` — behind a
`Transport` seam (`set_transport` / `get_transport`) shaped exactly like Sprint
16's `get_esign_adapter`, so the default local transport is deterministic and
the real OAuth path can be dropped in without touching the core.

**Attendance is written by the launch, not by a person.** `launch_view` calls
`record_launch_attendance` in a `try/except` that logs via `logger.exception` and
swallows: a broken attendance write must never cost a student their class. The
register is derived from `LiveAttendance` rows, each of which cites the launch
that produced it.

### RBAC: the permission is a course permission, not a system one

`Permission.LIVE_SESSION_MANAGE` lives in `COURSE_ROLE_PERMISSIONS`
(`core_platform/rbac.py`), granted per-offering to `live_session_host` and
`instructor` through an `academic.models.teaching.TeachingAssignment` row. So
`has_permission(user, LIVE_SESSION_MANAGE)` — the system-level check —
**returns False for every user including an administrator**. Authority lives in
`has_course_permission` / `course_role_permissions`, which is why
`LiveSessionViewSet` carries no DRF permission class beyond `IsAuthenticated`
and every decision is made in the service against the offering at hand.

Two consequences that are easy to get wrong:

- Gating the register on `GRADEBOOK_VIEW` would publish the entire roster,
  because **`student` holds that permission system-wide** (to read their own
  transcript). `_may_read_register()` therefore accepts `is_staff`, the
  offering's instructor, a course role holding `GRADE_MARK`/`GRADEBOOK_EDIT`, or
  the system `SCHEDULE_MANAGE` — and a student's panel shows "Attendance for a
  live class is not shown to students", not the names of their classmates.
- The course list in the scheduling form is fetched from
  `GET /api/lti/live-sessions/offerings/`, which uses the **same** rule as the
  check itself. Had the form listed a different set than the service accepts,
  the user would have been offered courses that then refuse them with a 403.

### Design decisions worth naming

- **Attendance is matched on the deployment, not the tool.** Two providers
  configured against the same LTI tool cannot cross-credit each other's
  meetings. `LiveSession.attendance_meeting` points at
  `academic.models.attendance.AttendanceMeeting`, which is unique per
  `(offering, date)`; two live classes on one day deliberately **share** one
  register. It is a plain FK, not a `OneToOne`, for exactly that reason.
- **Validate outside the transaction** — carried forward from Sprint 16. Every
  refusal raises before `transaction.atomic()` opens, so a refused cancellation
  still leaves an audit row. `test_a_refused_cancellation_still_leaves_an_audit_row`
  pins it.
- **403 vs 409** keeps the Sprint 16 meaning: `LiveForbidden` is about the actor
  (403), `LiveRefused` is about the run (409, and carries `remediation`).
- **A withheld recording is absent, not greyed out.** `LiveClasses.tsx` renders
  "No recording has been released for this class." A student never learns a
  recording exists.
- **Recording download is gated on every request**, in `can_play`, never behind
  a signed URL that outlives the permission.
- The blueprint's `POST /courses/{id}/live-sessions` became
  `POST /api/lti/live-sessions` with `course_offering` in the body, because the
  permission is on the offering and the URL would otherwise imply a course-level
  authority. This is documented in the module docstring.

### Browser verification (the gate that found the rest)

As **instructor**: the form offers CS101/CS201/MATH101 and Google Meet/Zoom, and
lists *"Not available: Microsoft Teams — No LTI tool is deployed for this
provider yet."* — the unconfigured-vs-missing distinction is shown, not
silently dropped. Scheduling a class through the UI worked (CS201 / Google Meet →
appeared under Scheduled with an empty register naming the two absent
students). **End it now** moved the class to Finished, cleared the host
controls and revealed the Recordings section.

A 409 refusal surfaces correctly: a backdated start renders the amber panel
*"A live class cannot start in the past."* with the machine code
`starts_in_past` beneath it.

As **student**: no schedule form, no End/Cancel, no register. **Join with one
click** opened a correctly signed OIDC login initiation —
`scope=openid&response_type=id_token&response_mode=form_post`, a
`client_id`, **`lti_deployment_id` rather than a tool id**, plus `state` and
`nonce`. The released Calculus recording showed its duration (`1h 14m`) and a
**Play** link; the withheld CS101 office-hours recording showed **no item at
all**. Posting a host action as the student returns
`403 {"code": "forbidden", "detail": "Only this course's instructor or host may
end a live class.", "remediation": null}`.

### Bug the browser found outside Sprint 17's own code

**The login page reported a rate-limited server as a wrong password.**
`Login.tsx`'s `handleSubmit` had a bare `catch` that discarded the server's
`detail` and always set `auth.invalidCredentials`. During verification the login
POST came back **429** — DRF's `anon: 60/hour` bucket, spent by the login page's
own bootstrap calls (`/api/i18n/`, `/api/auth/me/`, `/api/auth/csrf/`,
`/api/tenant-info/`) — and the user was told *"Invalid email or password."*
That is actively harmful: it tells a legitimate user their password is bad and
invites them to keep retrying straight into the throttle. The handler now
surfaces `response.data.detail` when the server sent one, falls back to a new
`auth.tooManyAttempts` on a 429, and only says "invalid credentials" when the
server really said so. `handleMfaSubmit` already did this correctly; the two are
now the same shape.

Worth noting for later: the anon bucket is shared by the login page's bootstrap
traffic, so a handful of verification sign-ins exhausted an hourly budget that
exists to slow credential stuffing. That is a Phase 4 TG-4.3 observation rather
than a Sprint 17 defect, and is recorded here so it is not rediscovered as a
mystery 429.

### A test that was asserting about test order, not about the code

`test_a_refused_schedule_writes_no_partial_session` ended with an unscoped
`assert not CalendarEvent.objects.exists()`. It passed when the file ran alone
in an earlier ordering and failed in the full suite — not because the engine
misbehaved but because the assertion was about **the whole table**, including
rows an earlier test had already made.

The leak is real and worth naming: `empty_live_state` deletes the
`LiveSession` rows, but `LiveSession.calendar_event` and
`LiveSession.attendance_meeting` are FKs running *from* the session *outwards*,
so deleting the session leaves an orphan `CalendarEvent` and an orphan
`AttendanceMeeting` behind for the next test to trip over. Both are now cleaned
in the fixture, and the assertion is scoped to the offering *and* paired with
`assert not LiveSession.objects.filter(title="Partial").exists()` — which is
what the test's name actually promises. A cleanup fixture that only deletes the
rows a model owns will always leak its relations.

### The same trap, one level up: browser verification poisons the test schema

The next full run failed four *pre-existing* tests in
`tests/api/test_attendance_report.py` and `tests/security/test_ferpa_guard.py` —
all four asserting on `AuditEvent.objects.filter(...)` **globally**. The rows they
found were not from another test; they were mine:

    <AuditEvent: [user.record_accessed] user/136381 by student1@aviato.test>

`136381` is the account I signed into with the browser during Sprint 17
verification. `runserver` serves the **`test`** schema, so every click I made
wrote real audit rows into the database the suite runs against, and the suite's
global assertions then saw them. `TRUNCATE test.audit_events RESTART IDENTITY
CASCADE` before a regression run clears it; all four pass immediately afterwards.

Two lessons, both now written down rather than rediscovered: a browser pass
against `test` is a **write** to the test database, so the regression needs a
clean audit table; and an unscoped assertion over a shared, append-only table
will fail for whoever used the app last, which is a different failure every time
and reads like a product bug.

### API surface

`/api/lti/live-sessions` (+ `offerings/`, `<id>/join/`, `<id>/end/`,
`<id>/cancel/`, `<id>/attendance/`, `<id>/recordings/`,
`<id>/recordings/<id>/download/`) and `/api/lti/live-providers`.

## 6w. Phase 3 Sprint 18 — AI operations (Part III §3.8, S9/S10/I9–I12/A13–A15)

**151 tests in `tests/ai/`**, across routing and budgets, the failover engine, the
tutor, both generators and the operations API. Three migrations —
`ai/migrations/0005_sprint18_ai_operations`, `0006_aiusagelog_spend_attribution`
and `0007_sprint18_ai_tutor` — each applied, reverted and reapplied against
schema `test`.

**Full regression: `pytest tests/operations tests/aviation tests/api
tests/security tests/lti tests/ai` — 1375 passed, 0 failed (27m, no xdist).**
Frontend gates clean: `tsc -b`, `oxlint` (0 warnings in the new files),
`npm run build` ✓2.48s, `check_i18n_keys.py` (272 keys × 5 locales).
`manage.py check` and `makemigrations --check` clean.

That clean run is the **third** attempt; the first two are described under
*"The test-suite problems this sprint's regression found"*, and they are the
more useful part of this section. A suite that only passes at certain hours is
not passing.

### What it adds

Eight models in `ai/ops_models.py`, re-exported from `ai/models.py`:
`AIFeatureRoute`, `AIBudget`, `AIBudgetAlert`, `AIIncident`, `AIContentDraft`,
`AIDraftEvent`, `TutorConversation`, `TutorMessage`. `AIUsageLog` gained
`course_offering` and `actor` plus two indexes, because a cost report that
cannot say *which course* and *which person* cannot answer the question it
exists for.

Four engines: `ai/ops.py` (routing, budgets, failover, cost reporting),
`ai/drafts.py` (the human-in-the-loop lifecycle), `ai/tutor.py` (retrieval,
guardrails, the ask loop) and `ai/design.py` (both generators).

### Design decisions worth naming

- **A feature with no route is refused (`no_route`).** There is no implicit
  fallback to `AIModel.is_default`. `generate(model=…)` *pins* a route rather
  than bypassing the chain — the rest of the chain still stands behind it — and
  naming an **unrouted** model is a refusal, not a shortcut.
- **Budget scopes are ceilings, not shares.** A request must pass the provider
  budget *and* the tenant budget *and* the course and user budgets if they
  apply. Dividing one allowance between them would mean a request that is
  within its course share can still be refused, which is not what "we gave
  this course an allowance" means to anyone.
- **`check_budget` runs before the call**, against `spend + projected_cost`.
  Checking afterwards can only report an overspend; this refuses one. Soft
  budgets still alert on breach without blocking.
- **One alert per period.** `AIBudgetAlert` is unique on
  `(budget, period_start, level)`, so a dashboard does not fill with a hundred
  copies of the same warning.
- **The failover incident names the provider that died**, not the one that
  served. The terminal row carries `all_providers_down=True,
  resolved_by='degraded'` so "we served it from the backup" and "nothing could
  serve it" are distinguishable after the fact.
- **The transport seam is the same shape as Sprint 17's `lti.adapters`** —
  `ops.set_transport(fn)` / `get_transport()`, `fn(model, prompt, input_content,
  context) -> AICompletion`, with `_default_transport` delegating to
  `create_backend(model.provider, model.model_id, actor=…, feature=…)`.
  Every test installs its own transport, which is exactly why bug 4 below
  survived 151 passing tests.
- **Retrieval scores coverage of the question's tokens**, with Jaccard only as
  a tiebreak. Redaction runs **before** retrieval, never after, and the
  guardrails (`solicitation`, `answer_key`, `too_short`, `no_material`) run
  before any spend — a refusal must cost nothing. Refusals are stored as
  `blocked` turns so the guardrail totals are auditable.
- **`visible_to_student()` is one rule, one place**: `status == 'published'`
  and `latest` and `is_ai_generated`. `AIContentDraft.save()` re-asserts
  `is_ai_generated=True`, so a row cannot be laundered by writing the column
  directly.
- **Generators never publish.** They return structured JSON that is parsed and
  validated (module count, Bloom and difficulty vocabulary, outcome alignment,
  rubric weights summing to 1) or refused with a 409 carrying the
  `raw_response`. Calling `drafts.publish` from a generator would put an
  unapproved document in front of a student by construction.
- **The model selector is an allowlist**: it offers exactly the routed chain
  for a feature and can never offer an unrouted model.
- **Validate outside the transaction** — carried forward from Sprints 16 and 17.

### Bugs found and fixed

1. **`check_budget` returned on the first hard stop**, so a spent provider
   ceiling suppressed the tenant allowance's 80% warning alert. Blocking now
   short-circuits the *decision*, not the *alerting* — a `blocker` accumulator
   keeps walking the remaining budgets. Two tests pin it, and the seeded state
   shows it: the GPT-4o ceiling at 235% blocks OpenAI while the tenant
   allowance at 98% still raises its warning.
2. **The Approve button was disabled for everyone** on an in-review draft. It
   now compares `useAuth().user`'s name against `draft.requested_by_name`, so a
   second pair of eyes is still a second pair of eyes.
3. **The draft panel's audit trail did not refresh.** `refresh()` now also
   invalidates `['ai-draft-history', id]` and `['ai-draft-diff', id]`.
4. **`_default_transport` called `create_backend(capability=…)`** — the
   parameter is `feature` — which was a **500 on every live tutor question**.
   Invisible to the test suite because all 151 tests install their own
   transport; `generate()` now merges `actor`/`feature` into `context`
   centrally, and a new `TestTheRealTransport` class exercises the real path
   rather than the stub.
5. **The tutor said "temporarily unavailable" for a spent budget**, conflating
   an outage with an exhausted allowance. It now has a distinct message that
   points at the allowance.
6. **The instructor half of task 4 had no UI.** `TutorThreads` adds the thread
   summary table and a transcript drill-in.

Engine and test fixes in the same pass: `_refused()` was missing the
`remediation` kwarg; `version_history` walked only *up* the revision chain, so
it had no answer for the version you were actually looking at (now up-then-down);
`_period_spend` was not quantised, so the same spend compared as `"0"` against
`"0.000000"`; a **URL collision** — `language/api/urls.py` already registers
`ai/models` for the model registry and is included *before* `ai/urls.py`, so
the selector is `ai/model-options/`, because the first include wins and the
missing route would not have surfaced until someone noticed the other one;
viewsets were missing `queryset`; a `_Halt` exception was removed, since a
`raise` inside a DRF hook is a 500; and `AIBudget` scopes had no ledger to sum.

### Browser verification

As **admin**: routes, budgets, the approval desk and the incident log all
render; a complete approve → publish walk shows the full audit trail; the
generator is refused live on the breached budget with the machine code
`budget_exceeded`. As **student**: only the tutor and published content, each
labelled *"Drafted by GPT-4o, approved by Grace Professor"*. As **instructor**:
tutor threads with the guardrail banner — *"4 questions declined:
`all_providers_down` ×1, `budget_exceeded` ×1, `no_material` ×1,
`solicitation` ×1"* — and a transcript drill-in.

The instructor's own live tutor attempts produced `no_backend` incidents for
all three providers. That is **expected and correct** here: this environment
has no provider credentials, so the real transport degrades rather than 500s.
It is worth stating plainly, because "every provider failed" reads like an
outage and is really just the absence of an API key.

### The test-suite problems this sprint's regression found

The first full run of Sprint 18 came back **2 failed, 1373 passed, 31 errors** —
and only one of the three causes was Sprint 18's. The second came back
**3 failed, 1372 passed, 0 errors**, all in a file nothing in Sprint 18 had
touched, because that run started two hours later in the evening.

**1. A new relation broke a fixture three directories away (31 errors).**
`tests/api/test_ai_governance.py` cleared the AI tables with raw SQL and ended
in `DELETE FROM ai_aimodel`. Sprint 18 added `ai_budget.model_id` →
`ai_aimodel.id`, and the fixture stopped dead:

    psycopg2.errors.ForeignKeyViolation: update or delete on table "ai_aimodel"
    violates foreign key constraint "ai_budget_model_id_85abc579_fk_ai_aimodel_id"

The lesson is sharper than §6v's: `on_delete=models.CASCADE` is implemented in
**Django's collector**, not as a database-level `ON DELETE CASCADE`. A raw
`DELETE FROM` bypasses it entirely. Suites that clear tables with SQL because
the ORM refuses them — which is the correct thing to do for an append-only log
— silently lose every cascade they were relying on. The fixture now uses SQL
for `AIInvocationLog` alone (the one table whose `delete()` is refused by
design) and the ORM for everything else, so the trap cannot re-arm on the next
table.

**2. Five tests across three files were reading the wall clock, and only
failed at night.** All pre-existing, all green in Sprint 17's regression, all
found by running this one late. Three distinct mechanisms:

- **Straddling midnight.** `test_two_live_classes_on_one_day_share_one_register`
  derived its second class as `scheduled.starts_at + timedelta(hours=3)` from a
  fixture that is "an hour from now" — so the pair sat four hours from the wall
  clock. Within four hours of midnight the two classes landed on **different
  calendar days**, `AttendanceMeeting` correctly opened a second register, and
  the assertion failed. Both starts are now pinned to a fixed afternoon three
  days out.
- **A teaching-day surface read at the wrong time of day.**
  `test_a_free_unit_still_shows_its_next_booking` asked the simulator board "is
  this unit free?" with no `at`, and asserted that tomorrow's 09:00 booking is
  still news. Probing `unit_state` across the day shows exactly why that is
  hour-dependent — the board's lookahead window ends at `CLOSING_HOUR` and rolls
  into the next teaching day once the day is over:

      now=18:00Z  window=[10-04 18:00, 10-04 20:00]  -> available
      now=19:00Z  window=[10-04 19:00, 10-04 20:00]  -> available
      now=20:00Z  window=[10-04 20:00, 10-05 20:00]  -> reserved
      now=23:00Z  window=[10-04 23:00, 10-05 20:00]  -> reserved

  That behaviour is right — an operator looking at the board at 23:00 wants to
  see tomorrow, not a wall of "Available". The test now states the moment it is
  asking about, via `?at=`.
- **End-of-day written as `23:00` rather than `23:59`.** Three tests in
  `TestLiveStatus` declared availability with `_declare(…, 0, 23)` and then
  asked `live_status`, which reads the clock. That window really is
  00:00–23:00, so from 23:00 onward a fully available instructor reads
  `unavailable` — true of the window, false of the instructor. A fourth test,
  `test_the_board_sorts_exceptions_first`, passed by luck for the same reason:
  it asserted `unavailable` for that row and got it from the truncated window
  rather than from the absence it meant to test. All four use
  `_declare_all_day` now.

  These three only surfaced on the **second** run. The first regression crossed
  20:00Z and caught the simulator case; the second started at 23:07Z and caught
  the instructor ones. A static grep for the pattern found none of them —
  `_declare_all_day` had to be introduced by reading the code behind the
  failures.

The rule to carry forward: **a test that asserts something about a calendar day,
a teaching day, or the current hour must pin that day and that hour, not derive
it from `timezone.now()`.** One place in the suite had already learned this —
`tests/operations/test_instructors.py`'s `_next_monday` carries a comment
explaining that anchoring on *this* week breaks on a Saturday evening because
"today" is already spent.

**3. A real API defect, found only because the test above needed `?at=`.**
`GET /api/aviation/simulators/board/?at=` is documented as taking an ISO 8601
instant, but a query string decodes `+` as a space, so
`?at=2026-10-04T10:00:00+01:00` arrived as `...T10:00:00 01:00`, failed to
parse, and **silently fell back to `now`**. An operator asking to see the fleet
at a moment got *now* instead, with nothing in the response to say so.
`_at_param` now retries with the space restored to `+`.

### Two smaller things worth recording

**Browser verification writes into the `test` schema** — §6v's lesson, now
re-confirmed. The regression baseline is
`TRUNCATE test.audit_events RESTART IDENTITY CASCADE` plus a Redis flush, both
of which are needed because the browser session and the suite share a schema.

**API tests must construct `APIClient(SERVER_NAME="test.localhost")`.**
django-tenants resolves the host *before* any view runs, so an unmatched host
is a 404 rather than a 403 — a test asserting "this is refused" passes for the
wrong reason. The constant is `TEST_DOMAIN` in each module
(`tests/api/test_lti.py:23`, `tests/api/test_ai_governance.py`).

### Seed

`_seed_ai_operations()` and four helpers in `seed_tenant_data.py`, wired into
`handle()`, `_clean` and `_print_summary`; **idempotent across repeated runs**
(`8 routes, 3 budgets, 4 drafts`). The budgets are seeded **last** on purpose: a
provider ceiling created first makes the seed refuse its own next call.

### API surface

`/api/ai/feature-routes`, `/api/ai/budgets`, `/api/ai/budget-alerts`,
`/api/ai/incidents`, `/api/ai/drafts` (+ `<id>/submit/`, `/approve/`,
`/publish/`, `/reject/`, `/revise/`, `/history/`, `/diff/`),
`/api/ai/tutor/{ask,threads,threads/<pk>}/`, `/api/ai/design/course/`,
`/api/ai/generate/assessment/`, `/api/ai/model-options/` and
`/api/ai/content/`.

## 6x. Phase 3 rollback rehearsal (exit criterion 5)

**The rehearsal: every migration in the tenant schema rolled back to zero and
forward to latest, on the populated tenant, one app at a time, every step
timed and verified.** Final pass — 32 migrate steps, all rc=0, 187s of migrate
time (slowest single step: `aviation` zero, 19.1s); midpoint census found one
table left in schema `test`, `django_migrations` itself; post-census matched
pre exactly (188 → 188 tables, none missing, none extra, zero migration-count
drift). The gate is green — but only after the rehearsal caught **four real
defects in the reverse path**, every one of which would have broken a
production rollback.

### Scope and method

Rehearsed: the 16 apps with migrations recorded in the tenant schema — the 10
custom apps, the tenant-scoped `otp_static`/`otp_totp` (their device tables
foreign-key the per-tenant user table), and `django.contrib`'s
admin/auth/contenttypes/sessions, which are legitimately in `TENANT_APPS` and
whose `django_admin_log` holds a real foreign key to `accounts_customuser` —
excluding them would have blocked `migrate accounts zero` at the foreign key.
Excluded: `tenants` and `django_celery_results`, whose tables live in the
shared schema; the rows in the tenant's `django_migrations` are bookkeeping
mirrors.

App order came from the graph's own node-level forwards plan, not an app-level
sort — `academic` and `assessment` form an app-level cycle (legal in Django,
resolved per node), and an app-level topological sort stalls on it. Taking
apps by first appearance in the node plan is a valid app order.

Per the runbook's evidence rule (§3), state was preserved before touching
anything: a `pg_dump` of schema `test` (188 tables, 993 KB) plus a row census
of every table. The driver verified after **every** step — an app rolled back
must leave zero tables — and ran the forward pass even when a backward step
failed, so the schema was never left half-rolled.

### Defect 1 — communications 0005/0006: the rollback added the same constraint twice

Both migrations drop the FK on `in_app_notifications.recipient` (0005 via
`AlterField(db_constraint=False)` plus a belt-and-braces `DROP CONSTRAINT IF
EXISTS`; 0006 as a plain `RunSQL` drop of an already-dropped constraint). Both
`reverse_sql` blocks **re-added** it. Rolling back 0006 restored the
constraint, then rolling back 0005 tried to add it a second time:

    ProgrammingError: constraint "in_app_notifications_recipient_id_…_fk_accounts_"
    for relation "in_app_notifications" already exists

Fix: both reverses are now `RunSQL.noop` — 0006 has nothing to restore (0005's
state already lacks the constraint), and 0005's `AlterField` reverse re-adds
the constraint exactly once, generating the same deterministic name.

### Defects 2–4 — three widenings whose reverse narrows a populated column

The same shape three times, in three apps. Each migration widened a column to
fit Sprint 14–17 vocabulary; each reverse narrowed it again; Postgres refuses
to narrow a populated column:

    DataError: value too long for type character varying(10)   ← and (20)

- **aviation 0006** widened `flightlogentry.source` 10 → 18 for
  `simulator_session`; every entry logged from a simulator session blocks the
  narrow.
- **academic 0019** widened `teachingassignment.role` 10 → 30 for the Sprint 17
  course roles (`live_session_host`, `chief_flight_instructor`); every seeded
  assignment holding one blocks the narrow.
- **accounts 0012** widened `customuser.role` 20 → 32 for the role catalogue;
  the seeded chief flight instructor and training centre director block it.

An empty database rolls all three back without complaint — which is why this
gate exists: **the failure only appears on a populated tenant.**

The fixes differ by what the row is:

- *Log entries and role assignments* (aviation 0006, academic 0019) cannot be
  represented in the narrowed vocabulary, so a reverse guard deletes them —
  a `RunPython(noop, drop_long_rows)` placed **after** the `AlterField` in the
  ops list, so backward order runs it before the column narrows. Deleting a
  training record or a teaching assignment is a documented cost of rolling
  back past that sprint; rewriting it into a value the old choices never
  allowed would be worse.
- *Users* (accounts 0012) cannot be deleted at all — an instructor account
  anchors flight logs, grades and audit rows through PROTECT foreign keys, and
  a rollback that deleted people would be worse than one that downgrades them.
  The guard **remaps** each over-long role to the closest representable one
  (`chief_flight_instructor → instructor`, `training_center_director →
  tenant_admin`) and says so on stderr.

### The cascade is why one defect looked like seven

Run 1 reported **7 failed apps** from 3 root causes. Django's backward plan
follows reverse dependencies: rolling `accounts` back to zero first unapplies
every applied migration that depends on it — so one broken reverse in
`communications` surfaced as the failure of `accounts`, `auth` and
`contenttypes` too, and the broken `academic 0019` narrows surfaced through
`aviation` and `assessment`. Worse, the cascades **masked** defects: the
accounts narrowing was invisible until communications was fixed, because the
rollback died in communications first. A rehearsal must re-run after each fix
or it reports the shallowest defect and calls the rest clean.

### Two Postgres lessons from making the guards work

- **DML before ALTER TYPE in one atomic migration trips "pending trigger
  events."** With the guards in place, the narrow succeeded — and the next
  statement on the table died with `cannot ALTER TABLE because it has pending
  trigger events`: the rewrite queues trigger events that a later ALTER in the
  same transaction refuses to work around. The standard remedy is
  `atomic = False` on the migration, so each statement commits and the queued
  events flush between them.
- **`Length` lives in `django.db.models.functions`**, not `django.db.models` —
  an easy import to get wrong in a migration file precisely because nothing
  imports it until the rollback runs. Both of these were caught by the
  rehearsal itself, not by inspection.

### The post-rehearsal regression found one more of the same class

The full suite re-run against the round-tripped schema came back with two
failures, both the wall-clock class, one of them a **second copy of the
`?at=` defect**:

- **`GET /api/operations/coverage-gaps/?from=&to=` silently ignored its own
  arguments.** `_parse` failed on the `+`-as-space mangling and fell back to
  "today → today+7" — the same silent-fallback shape as the simulator board's
  `?at=`, fixed in Sprint 18, and missed by that fix's sweep. It surfaced only
  because the fallback's behaviour depends on the day of the week: the test
  passed six days out of seven and failed when the suite happened to run **on
  a Monday**, the one day the fallback range contains an unstaffed Monday. The
  sweep lesson upgrades again: after fixing a query-string parser, grep for
  the *pattern* across every view — there were two of these, not one.
  (Coverage gaps is also the endpoint a coordinator reads to publish a
  timetable, so "answered a different week than asked" was a real product
  bug, not a test convenience.)
- **`test_an_open_maintenance_record_takes_the_unit_out_of_service`** booked
  maintenance for "today 06:00" and read the board off the wall clock —
  correct between 06:00 and midnight, `available` (wrong) between midnight and
  06:00, because `maintenance_window` only takes a unit out of service from
  `scheduled_for` on. Now asks the board at a pinned 10:00, like its sibling.

The audit export's `since`/`until` were checked for the same defect and are
**loud**, not silent: a mangled instant is a 400, so an operator cannot be
quietly handed the wrong range. That is the behaviour the other two parsers
now approximate with their retry.

One cosmetic observation logged for the backlog, found while probing: the
gaps response's `hours` list can repeat an hour when two instructors share a
declaration start and both leave it uncovered — `free_instructors` is
deduplicated, `hours` is not.

### What a production rollback costs (the operational finding)

The round trip is lossy by design, and the losses are now named:

- **All tenant data in the rolled-back tables** — the demo rebuilds via
  `seed_tenant_data`, which is idempotent and was re-run afterwards (8 routes,
  3 budgets, 4 drafts; accounts verified — `cfi@aviato.test` back to
  `chief_flight_instructor`).
- **The append-only records** — `AIInvocationLog` and `AuditEvent` rows do not
  survive; the runbook's §3 evidence rule (export NDJSON, archive, verify
  chain) must run **before** any rollback, not after.
- **Role downgrades** per the accounts 0012 guard above.
- **Two `RunSQL` drops reverse to `noop`** (academic 0005, communications
  0004 — both drop DB-level audit FK constraints), so a rollback leaves the
  schema without constraints the forward pass had dropped. Harmless to the
  older code, but the schema is not byte-identical to its pre-migration state.

### Timings (final green pass)

Backward, zero → per app: sessions 2.9s, otp_totp 4.3s, otp_static 5.8s,
operations 6.1s, onboarding 3.2s, lti 8.9s, communications 10.5s, aviation
19.1s, ai 10.5s, language 7.2s, admin 3.1s, assessment 12.8s, academic 6.0s,
accounts 3.5s, auth 2.6s, contenttypes 2.6s. Forward, all 16 apps: 2.3–12.7s
each. Total migrate time 187.1s; the rehearsal including censuses ran ~4
minutes. A production rollback of this upgrade is a **~3-minute operation** —
plus the evidence export, plus the data you accept losing.

Post-rehearsal verification: `manage.py check` and `makemigrations --check`
clean, seed re-applied, tenant API reachable (`Host: test.localhost` → 403 on
the AI surface, 200 on tenant-info — reachable, not 404), and the full suite
re-run green against the round-tripped schema.

### The durable answer: the nightly pinned-clock run

The full suite now runs nightly with its clock **pinned to 23:30** — the hour
that trips every known trap at once (past the 20:00 teaching-day rollover,
past the 23:00 declaration boundary, inside the midnight-straddle window for
`now + N hours`, before the 06:00 maintenance start). `nightly-tests.sh`
does the §6v pre-flight (audit truncate + Redis flush), runs the whole suite
through `NIGHTLY_CLOCK` — an opt-in autouse fixture in `tests/conftest.py`;
regular runs and CI never set it and get the real clock — re-applies the demo
seed for the morning, and exits non-zero on failure, which is what a Windows
Task Scheduler entry surfaces as Last Run Result.

Two things the pinning itself taught, both worth knowing before copying it:

- **freezegun must not reach DRF's throttle clock.**
  `SimpleRateThrottle.timer = time.time` is a class attribute; a builtin
  stored there does not bind on call, but freezegun replaces it with a Python
  function, which does — every throttled request died with
  `fake_time() takes 0 positional arguments but 1 was given`. The conftest
  wraps the builtin in `staticmethod` at import: call shape identical,
  attribute unrecognisable to the patch. Throttling keeps the real clock
  (infrastructure, not product time logic) while the app runs pinned.
- **`tick=True` is what makes it safe.** Every test *starts* at the pinned
  instant and the clock advances at real speed from there, so intra-test
  monotonicity (`auto_now_add` ordering, window math) is preserved and only
  the *starting* wall clock is deterministic.

The first full pinned run failed 8 tests — the mechanism working exactly as
intended, surfacing latent breakage the regular hour never touches. Triage
divided them cleanly into two families:

- **A freeze artifact, not product time-dependence (7 tests).**
  pyotp's `now()` reads *naive* `datetime.now()` and converts with
  `time.mktime` — the **machine's** local timezone (UTC+1 here) — while
  django_otp verifies against the frozen UTC epoch, so every MFA code was
  computed an hour away from what the server verified. On a real clock the
  naive-local round trip is self-consistent; only the freeze exposes the
  disagreement. The conftest patches `pyotp.TOTP.now` to read aware UTC for
  the duration of the pin (exactly what a real authenticator does) and
  restores it after. Its sibling survived the same way: the test helpers'
  `_totp_code_next_window` passed an **int** to `pyotp.at()`, which pyotp
  round-trips through naive `fromtimestamp` + `mktime` — under freeze the two
  disagree by the UTC offset (`fromtimestamp` renders UTC wall time, `mktime`
  reads it as local), silently shifting the requested window an hour back.
  Both helpers (`tests/api/test_mfa.py`, `tests/api/test_sso.py`) now pass an
  aware-UTC datetime, which is correct frozen *and* unfrozen.
- **A real latent failure, pinned or not (1 test).** The nightly runs the
  **whole** `tests/` tree, which includes `tests/integration/` — a suite the
  regression scope had never covered. Its `test_full_lifecycle` asserted
  **global table counts** (`Institution.objects.count() == 1`,
  `ScoreEntry.objects.count() == 15`, `published == 5`) — §6v's
  unscoped-assertion trap verbatim: written when it ran alone against an
  empty schema, false against the seeded `test` schema the nightly shares.
  It fails **unpinned too**; the nightly's wider scope is what exposed it.
  All its counts are now scoped to the pilot institution/offerings, and the
  file passes (29/29).

Second full pinned run: green end-to-end.

## 6y. Phase 4 Sprint 19 — unified calendar & communications suite (Part III §3.4/§3.7)

**One new app (`collaboration`), three surfaces that had never been joined up:
a calendar that aggregates six different kinds of commitment instead of only
hand-authored events, the communications suite (discussions / journals /
blogs / wikis) with real permissions, and per-category per-channel notification
preferences with push.** Plus iCal/CalDAV export, and five MCP conversational
tools so the assistant can answer "what's on today?" and post a reply instead
of only reading the database. 216 new tests across 6 modules, all four surfaces
behind feature flags.

The headline finding is not in Sprint 19's own code. **A single wrong string in
[ai/tutor.py](../ai/tutor.py) had been silently disabling the AI tutor for every
student who had not yet finished the course — and 151 passing tests were
convinced it was correct.**

### The tutor bug: a status value that does not exist

`Enrollment.STATUS_CHOICES` is `active` / `dropped` / `completed` /
`incomplete` / `waitlisted`. The tutor's membership filter asked for:

```python
Enrollment.objects.filter(
    user=user, course_offering__in=offerings,
    status__in=["enrolled", "completed"],   # "enrolled" is not a choice
)
```

`enrolled` is not a member of that enumeration, so it matched nothing. The
filter reduced to "students who have already **completed** the course" —
which is to say the tutor only worked for people who had no reason to use it.
Everything else got a refusal.

**Why 151 Sprint 18 tests passed anyway:** the fixture wrote the same
impossible status. `Enrollment.objects.create(status="enrolled")` is not
validated at the database level, so the row was written, the filter found it,
and the assertion passed. The test was a transcription of the bug rather than a
statement of the requirement — the fixture should have asserted against
`Enrollment.STATUS_CHOICES` and would not have survived the mismatch.

Fixed to `["active", "completed"]`; the fixtures in
`tests/ai/test_ai_tutor.py` and `tests/ai/test_ai_operations_api.py` corrected;
and a vocabulary guard test added that asserts every status literal used in
the AI apps is a real `Enrollment.STATUS_CHOICES` member, so this cannot recur
silently. This is §6v's unscoped-assertion lesson one level down: a test whose
fixture is written from the same mistake as the code verifies nothing.

### Calendar architecture: adapters, isolation, and no unrestricted default

`collaboration/calendar_sources.py` holds a registry — `flight`, `classroom`,
`live`, `schedule`, `deadline`, `manual` — each an adapter producing
`UnifiedEvent`s. `calendar_aggregate.py` runs them and merges.

**Every adapter takes `offering_ids` as a required argument with no default.**
The first draft had `offering_ids=None` meaning "everything", which is exactly
the kind of default that silently turns a per-course filter into a tenant-wide
dump the first time a caller forgets to pass it. `None` is not a legal value, so
the signature has to be answered.

- **Each source runs isolated.** An adapter that raises lands in
  `sources_degraded` in the response rather than failing the request. One
  booking with a malformed timezone must not blank a student's entire day, and
  — more importantly — the degradation is *visible in the payload*, so a broken
  source is diagnosable instead of looking like a day with nothing on it.
- **`MEMBERSHIP_STATUSES = ("active", "completed")`**, matching the tutor fix.
  A dropped enrolment should vanish from the calendar, and a completed one
  should not (a pilot returning to a finished course still wants its timetable).
- **Recurrence expansion** uses `dateutil.rrule`, capped at `max_occurrences`.
  A weekly class over an unbounded window would otherwise generate events until
  the request timed out.
- **`parse_schedule_days` drops unparseable tokens** rather than raising — one
  malformed day token in a teaching assignment must not cost the student the
  rest of their timetable.
- **Bookings suppress overlapping synthetic timetable entries.** Otherwise the
  student sees the same 09:00 session twice: once from the timetable and once
  from the booking it produced.

### ICS and CalDAV: the ETag that could never match

`calendar_feed.py` renders the aggregate as RFC 5545. Two correctness details
that only show up against a real client:

- **Line folding at 75 octets** with full TEXT escaping (backslash first — the
  escaping order is not interchangeable, or the backslashes introduced by the
  later replacements get escaped again and the client renders a literal `\n`).
- **`DTSTAMP` derived from the latest event start, not `now()`.** This was a
  real bug: `DTSTAMP` fed the ETag, so a feed regenerated seconds later had a
  different hash, so `If-None-Match` never matched and the 304 path was
  unreachable. A client polling hourly re-downloaded the whole calendar forever.

`UID` is `source:pk`, so a rescheduled flight is an *update* in the subscribed
calendar rather than a delete-and-re-add appearing twice.

`caldav.py` implements the RFC 4791 subset: `OPTIONS` (advertising
`calendar-access`), `PROPFIND` at Depth 0/1, `REPORT` `calendar-query`, `GET`
on an object, and conditional GET. Scheduling verbs (POST/PUT/FREEBUSY) are
deliberately **not** implemented or advertised — `DAV_COMPLIANCE` lists only
what the server actually serves, because advertising more than you implement is
how a client ends up erroring on a method it was told was fine. There is no
`uid_from_href`: decoding a UID back out of an href is lossy (the reverse map
is not injective), so `href_for`/`is_object_href` are one-directional and the
object lookup re-runs the aggregate instead of parsing.

### Conversations: four distinct permissions, not one

`conversations.py` separates `can_read` / `can_post` / `can_moderate` /
`can_close`, because the four kinds genuinely differ:

- **A journal is private to its author plus the offering's teaching staff**, and
  staff *may post feedback* in it. A journal is never a course-wide read —
  that is the entire point of a journal.
- **The author may close (lock/archive) a journal but is not a moderator.**
  Owning your writing is not the same as administering a discussion.
- **A wiki restore appends a new revision** rather than editing history, and
  `WikiRevision.number` is gap-free per conversation so the history renders
  without holes.

The listing side had a real defect: `visible_conversations` special-cased
journals but treated **`participants`-visibility conversations as readable by
every course member**. A named-participants conversation was being handed to
the whole course. Now all four kinds go through `can_read`.

### Flags: raising, not returning

`collaboration/permissions.py` gates `calendar.unified`,
`communications.suite`, `notifications.push` and `agent.conversational_tools`.
`FlagEnabled` **raises** `FlagDisabled(PermissionDenied)` rather than returning
`False`.

Returning `False` from a DRF permission class reads as correct and is not: the
view body never runs, so nothing sets the status code or the body, and the
client receives a **403 with an empty body** it cannot act on. Raising lets
DRF's own handler render `detail` with the flag key, so the off-path is
actionable. `FlagEnabled` also fails closed on a view that declares no
`required_flag` — that is a programming error, and it should fail the request
rather than quietly open the door.

### Notifications: `requested` narrows, never widens

`notify.py` resolves preferences in the dispatcher rather than at each call site.
Seven categories × four channels (`in_app`, `email`, `push`, `sms`).
- **Quiet hours wrap past midnight**, and **`SECURITY` is never quiet** — a
  locked account or a failed login must not sit in a queue until morning.
- **`requested` is a narrowing, never a widening.** A caller may drop
  `push` from a category but cannot add a channel the user turned off; a
  request that asks for more than the preference allows is clamped, not obeyed.

`push.py` writes a durable `PushDelivery` row per active device, so delivery is
inspectable after the fact rather than a fire-and-forget call.

### MCP tools: dark by default, writes attributed to the user

`agent_tools.py` registers five `ToolSpec`s behind `agent.conversational_tools`:
`get_my_schedule`, `ask_course_tutor`, `list_course_announcements`,
`search_conversations`, `reply_to_conversation`. `reply_to_conversation`
writes, and the post is attributed to the **user**, not to the agent — the
assistant never posts as itself. A tutor turn stopped by the AI guardrails
returns `refused: True` rather than an error, so a refusal is a normal answer
the caller can render, not an exception to catch.

### Eleven defects fixed during the sprint

Beyond the tutor bug above:

1. **Push failed on every notification.** `queue_push` was imported inside
   `dispatch` instead of `_deliver_channel`, so the name did not exist where it
   was called; the `NameError` was swallowed as a per-channel failure and push
   silently delivered nothing, forever. The test that should have caught it
   asserted on the return value, which looked healthy.
2. **Wrong email entry point.** The notifier called
   `send_welcome_email(email=…, context=…)` — that is the *tenant onboarding*
   wrapper, not the general one. Now `EmailService().send(to_email,
   template_name, subject=, context=)`.
3. **Reversed `authorize` arguments.** The signature is
   `authorize(permission, context)` — permission first — and it was called
   `authorize(AuthContext(...), perm)`.
4. **`participants`-visibility conversations listed to the whole course** (§6y,
   above).
5. **Empty-body 403s on the flag-off path** (§6y, above).
6. **CalDAV collection ignored `If-None-Match`.**
7. **The ICS ETag could never match** (§6y, above).
8. **`build_single_event_ics` joined a generator of lists** → `TypeError`.
9. **Adapter referenced `LiveProvider.display_name`**; the field is `name`.
10. **`CalendarResult.__init__` argument order** was assumed rather than
    declared, so fields were silently transposed.
11. **Plain Django views read `request.query_params`**, which does not exist
    off DRF. `query_params` is `request.GET`; a `_params(request)` helper now
    serves both the ICS and CalDAV views.

### What browser and curl verification found — four more, two of them critical

Everything above was caught while writing the code and its tests. These four
were found only by driving the running application as a user and speaking the
protocol with `curl`. **The unit suite was green throughout all four.**

#### 1. The conversation index was narrower than the permission check (CRITICAL)

`conversations.py` answered "who is in this course?" in two places, two
different ways:

```python
# member_ids() — used by can_read
Enrollment.objects.filter(course_offering=offering, status__in=MEMBERSHIP_STATUSES)
...
# visible_conversations() — used by the LIST endpoint
Enrollment.objects.filter(student=user, status="active")          # ← narrower
```

`MEMBERSHIP_STATUSES` is `("active", "completed")`. The index said `active`.

The result is a permission model that disagrees with itself: **a student who
had completed a course passed `can_read` and was then never shown the
conversation in the index.** The detail endpoint would have served it; the list
never mentioned it.

Found in the browser in about ten seconds. `student1` is enrolled in offering
3522 with `status="completed"`, and all four seeded conversations are
`visibility="course"` in that offering — yet the page listed exactly **one**,
the journal he had authored (which he can see through `own_scope`, not through
membership). After the fix, all four render.

This is the **third** appearance of the tutor bug's shape in two sprints, and
it is worth naming as a pattern rather than a coincidence: every enrolment
fixture in `tests/collaboration/` writes `status="active"`, so no test could
have noticed. Fixed to `MEMBERSHIP_STATUSES`, with three tests added — including
one that walks **every** value in `Enrollment.STATUS_CHOICES` and asserts the
listing and `can_read` agree, which is the assertion that pins the two code
paths together instead of testing either alone.

#### 2. Any enrolled student could rewrite a course wiki (CRITICAL)

`can_moderate`'s own docstring lists its remit as *"Delete any post, manage
participants, **restore a revision**."* But `restore_revision` delegated to
`save_revision`, which gates on **`can_post`** — and for a course wiki,
`can_post` is "anyone who can read it and it isn't locked."

Proved live rather than argued: signed in as `student1` (a plain student), the
browser session POSTed `restore-revision {"number": 1}` against Bob
Instructor's wiki and got **201**, creating revision 4 authored by Charlie
Student. The instructor's notes were rolled back by a student.

The sibling test (`test_a_wiki_saves_revisions_and_restores_by_appending`)
authenticates as `instructor`, so it exercises the happy path and nothing else —
the happy path is the one path a moderator and a student share.

`restore_revision` now checks `can_moderate`. The API also had a smaller
mismatch: it was the only moderation action mapping `ValidationError` to **400
Bad Request**, where `_moderate()` and `participants()` both answer **403**. A
refusal told the client its request was malformed. Now 403 (a genuinely missing
revision stays 404). The frontend's Restore button is additionally gated on
`conversation.can_moderate`, which the serializer already exposed and the page
was ignoring.

#### 3. The CalDAV surface had never worked with any client (CRITICAL)

This is the headline deliverable of Sprint 19 task 1, and it was dead. Two
independent failures stacked, and the first one hid the second:

**`CsrfViewMiddleware` answered 403.** `PROPFIND` and `REPORT` are unsafe
methods to Django. No CalDAV client has a CSRF cookie — Apple Calendar,
Thunderbird and Outlook authenticate with HTTP Basic — so the collection
served `GET` and refused everything that actually synchronises.

**Underneath that, a one-letter typo.** Both CalDAV views declared:

```python
http_methods_names = ["options", "get", "propfind", "report", "head"]
```

Django reads **`http_method_names`** — singular "method". The misspelling is not
an error, it is simply an attribute Django never looks at, so the views fell
back to the default verb list, `dispatch` never routed `propfind`, and the
answer was **405 Method Not Allowed**. `_allowed_methods()` gave the game away
by advertising `Allow: GET, HEAD, OPTIONS`.

The two failures had to be peeled apart in order: fixing CSRF turned the 403
into a 405 and revealed the typo underneath. **A fix that only moves a status
code has not yet proved anything.**

Verified after the fix, by `curl` against the live server:

| verb | before | after |
|---|---|---|
| `OPTIONS` | 200, `DAV: 1, 3, calendar-access, extended-mkcol` | unchanged |
| `GET` collection | 200 VCALENDAR | unchanged |
| `PROPFIND` Depth 1 | 403 → **405** | **207**, 30 members + collection |
| `PROPFIND` Depth 0 | 403 → **405** | **207**, collection only, `resourcetype` = collection+calendar |
| `REPORT` calendar-query | 403 → **405** | **207**, 31 responses |
| object `GET` | 200 | 200, ETag matches the one PROPFIND advertised |
| object conditional `GET` | — | **304**, 0 bytes |

Why no test caught it: **`Client.generic()` 404s for every plain `/api/` view in
this project**, so these two views had no test coverage at all — the 26 tests in
`test_calendar_feed.py` covered `caldav.py`'s string builders and never the
views. Three tests now drive the views through `RequestFactory.generic()` (which
exists precisely because the factory has no `.propfind()`), including a guard
that fails if the attribute is ever misspelled again.

**The generalisable lesson:** a framework attribute that is silently ignored
produces no error anywhere. It cannot fail a test that does not exist, and it
cannot fail a linter. The only thing that catches it is asking the code a
question it has never been asked — which is what a `curl` against the running
server is.

#### 4. The calendar source opt-out is a dead end in the UI (minor)

`collaboration.ts` defines all four subscription methods —
`listSubscriptions`, `createSubscription`, `updateSubscription`,
`deleteSubscription` — and **not one of them is called anywhere in `src/`**.
The page renders "(off)" next to a disabled source and offers no control to
change it; the source filter is client-side only, so toggling the chip back on
cannot re-enable something the user opted out of. The API and the model are
correct; only the page is unwired. Left as-is for now and recorded rather than
silently expanded, because it is a UI decision, not a bug fix.

### Three things that looked like bugs and were not

Recorded because the instinct to report them was wrong, and the reason is worth
keeping:

- **A range button that "did nothing".** Clicking "30 days" left the page on
  7 days. The code was correct; the click had landed off-target in a small
  viewport. Re-clicking with a fresh handle at 1440×900 moved the range
  correctly. **A click that reports success is not proof it landed.**
- **Seeded titles showing a replacement glyph.** `Stalling and spin recovery �
  questions` looked like an encoding bug. The stored codepoint is `0x2014`, a
  correct em-dash — the terminal was cp1252. **Check codepoints, not glyphs.**
- **A screenshot showing the old conversation list.** `preview_screenshot`
  returned a frame from before the state change; the DOM at that instant held
  the thread and the API returned all four. **The DOM and the response are the
  evidence; the picture is a rendering of it, and can lag.**

### A test-infrastructure limit worth recording

**`Client.generic()` 404s for every plain `/api/` view in this project** —
verified against Sprint 1's `calendar-feed.ics` as well as this sprint's, so it
is not new code. The ICS and CalDAV views are plain Django `View`s (not DRF)
and route through `dispatch`; under the test client they 404 before the view
runs. Consequences:

- **PROPFIND and REPORT cannot be tested via the test client.** The CalDAV
  verbs are verified against the live server with `curl` instead.
- **`APIClient.force_authenticate` never reaches them.** Plain views need
  `django.test.Client(SERVER_NAME="test.localhost").force_login(user)`.
- **API tests need `APIClient(SERVER_NAME="test.localhost")`** — django-tenants
  resolves the host *before* any view, so an unmatched host is a 404 rather
  than a 403, and a test asserting "this is refused" passes for the wrong
  reason.

Recorded, not fixed: routing these through DRF would fix it, but it is a
change to how the whole project serves non-DRF views and belongs in its own
sprint.

### MCP/agent vocabulary note

`parse_iso_instant` in
[core_platform/queryparams.py](../core_platform/queryparams.py) repairs
space-decoded UTC offsets. This is the **second** time this bug class has been
hit (`?at=2026-10-04T10:00:00+01:00` arrived as `…T10:00:00 01:00` because a
query string decodes `+` as a space) — §6w's fix, now promoted to shared
helper code so the next surface inherits it rather than re-deriving it.

### API surface

```
/api/collaboration/calendar/unified/          GET   aggregate, ?from=&to=&sources=
/api/collaboration/calendar/sources/          GET   the registry (labels, colours)
/api/collaboration/calendar/subscriptions/     CRUD  per-user source opt-in
/api/collaboration/calendar/unified.ics        GET   iCal export, ETag + 304
/api/collaboration/caldav/                     OPTIONS / GET / PROPFIND / REPORT
/api/collaboration/caldav/<leaf>               GET   one object resource
/api/collaboration/conversations/              CRUD  discussions/journals/blogs/wikis
/api/collaboration/posts/                      CRUD  soft-deleted, parented replies
/api/collaboration/notification-preferences/   GET/PUT  category × channel matrix
/api/collaboration/push/devices/               CRUD  iOS/Android/web registrations
/api/collaboration/agent-tools/                GET (list) / POST (call)
```

### Seed

`_seed_collaboration()` plus `_upsert_conversation()` in
`seed_tenant_data.py`, wired into `handle()`, `_clean` and `_print_summary`.
**Idempotent across three consecutive runs** — `Collaboration: 4
conversations, 3 wiki revisions, 3 notification preferences, 1 push devices, 1
calendar subscriptions`.

### Migration

`collaboration/0001_initial` applied → reverted → re-applied;
`makemigrations --check` clean.

### Frontend gates

`tsc -b` clean, `oxlint` 0 warnings, `npm run build` ✓ 4.18s, i18n **274 keys ×
5 locales** (the Sprint 19 additions are `nav.schedule` and
`nav.conversations` in every locale).

One frontend defect caught by the build rather than by review: **`useToast()`
returns `(message: string, variant?) => void` — a plain string, not an object.**
Both new pages had been written against an object shape
(`toast.success({ message })`). Every call site corrected.

### Browser verification (2026-10-05, student session on the `test` tenant)

Signed in as `student1@aviato.test`. `runserver` serves the `test` schema, so
this pass is a **write** to the regression database — `TRUNCATE
test.audit_events RESTART IDENTITY CASCADE` plus a Redis flush ran before the
suite (§6v's lesson), and every row this pass created was removed afterwards
(a stray wiki revision, a test post, a test notification preference).

**`/schedule` — the acceptance criterion, met.** One page renders flight,
simulator, classroom, live session, deadline and hand-authored events together.
`2026-10-05` alone shows five class sessions, a live session *with its join
link* and a C172 flight at 15:00. Deadlines are absent from the 7-day default
and that is correct, not a bug: the seeded terms' deadlines are 19/26 Oct and
4 Nov, so a 30-day range is where they appear — all-day, under their own kind
badge. A cancelled live session renders struck through with "· cancelled"
rather than being dropped, which is the failure mode an aggregate has to avoid.
`Published timetable` shows "(off)" and is absent from `sources_queried`,
correctly reflecting the seeded opt-out.

**`/conversations` — the second critical defect.** Before the fix the list held
**one** conversation (his own journal); after, all four — Blog, Discussion,
Wiki and the Journal, each showing its kind badge, author and course code.
Opening the wiki shows the thread, the reply composer, and the revision history
as gap-free `r1 / r2 / r3`, with `r3` marked *current* and summarised
"Restored revision 1" — the append-not-rewrite rule, visible in the UI. Posting
a reply attributed it to Charlie Student with a server-rendered timestamp and
cleared the composer. After the moderator fix, the Restore buttons are **gone**
for a student rather than present and 403-ing on click.

**Preference matrix.** All 7 categories × 4 channels render, distinguishing
`default` from `set by you`, and a conversation row carries its quiet hours
("quiet 22:00–06:00 UTC"). Toggling Grading/Push persisted across a full page
reload — the one write path on this page that matters — and was reverted after.

**Protocol verification by `curl`** (the test client cannot reach these views —
see the infrastructure note above) is in the CalDAV table: OPTIONS, PROPFIND at
both depths, REPORT, object GET and conditional GET, all answered correctly
after the routing and CSRF fixes.

### Full regression

`pytest tests/operations tests/aviation tests/api tests/security tests/lti
tests/ai tests/collaboration` — **1591 passed, 0 failed** (29m19s).

Run twice across the verification pass: **1584 passed** before the four
verification defects were fixed (and 7 regression tests added), **1591
passed** after — exactly the 7 new tests, with no pre-existing test disturbed.
The baseline was `TRUNCATE test.audit_events RESTART IDENTITY CASCADE` plus a
Redis flush, both needed because the browser pass shares the `test` schema.

## 6z. Phase 4 Sprint 20 — content interoperability standards (Part VII)

**A new `standards` app: SCORM 1.2, SCORM 2004, cmi5, AICC and an xAPI LRS.**
121 tests across 5 modules — four conformance suites, one API/flag suite.

The sprint's own words are *"conformance test suites run for each standard"*,
and that turns out to be the whole job. Writing them is what found the defects;
reviewing the code did not.

### Why a new app rather than more of `academic`

`academic.SCORMPackage` and `academic.SCORMPackage`'s attempt row already exist
and are read by the gradebook rollup, the offering rollup and the admin UI. They
model `lesson_status`, `success_status` and a score — and nothing else. That is
enough to *record* a SCORM attempt and not enough to *run* one: there is no
`suspend_data`, no `lesson_location`, no interactions, and a unique constraint
of one row per (package, student) which forbids the retry the standard
explicitly allows.

So `standards` adds the runtime without moving those tables, and **Commit
writes through** to the existing attempt row. The runtime is the detail; the
old table is the summary; every existing consumer keeps working untouched. The
`academic` tables carry data and were shipped in an earlier sprint, so moving
them would have been a migration for no requirement this sprint actually had.

### The stored record is version-neutral; the vocabulary is not

The same concept has three names:

| concept | SCORM 1.2 | SCORM 2004 | cmi5 |
|---|---|---|---|
| completion | `cmi.core.lesson_status` | `cmi.completion_status` | `adlcp:completion_status` |
| location | `cmi.core.lesson_location` | `cmi.location` | `cmi.location` |
| session time | `cmi.core.total_time` | `cmi.total_time` | `cmi.total_time` |

The row stores `completion_status`, `success_status`, `location`,
`suspend_data`; `cmi.py` decides what to *call* each one when a given version
asks. Storing per-version keys would mean three columns per fact and a migration
for every version ever added.

The registry is keyed by **`(version, name)`**, and the first implementation got
that wrong in an instructive way. Keying by name alone means every name resolves
to its field in every version, so `adlcp:completion_status` — a cmi5-only
spelling — looks valid to 1.2 content, and a 1.2 package starts silently
receiving 2004 values. The version is not a filter on the answer; it is part of
the key.

### Three things an LMS usually gets wrong

**An unknown element must be 401, not "".** Returning an empty string is how an
LMS looks conformant while dropping the bookmark content depends on. Every
`GetValue` failure sets `last_error`, which persists until the *next* call
because `GetLastError` is read after the failing call, not instead of it.

**`completed` is not `passed`.** 1.2 collapses completion and success into one
field; 2004 splits them. A learner who finishes without passing is
`completed / unknown`. Conflating them is how a module that was merely completed
gets reported to the gradebook as a pass.

**`total_time` accumulates.** Content reports *session* time. A learner who
takes three sittings must end up with all three, or the completion-time
estimate an instructor reads is wrong by two thirds.

### Attempt history, and why the rollup reports the *best*

`ScormRuntime` is keyed by `(package, student, attempt_number)`, because the
standard allows a retry and one row per package would mean attempt two silently
overwriting attempt one. Commit then refreshes `academic.SCORMAttempt` from the
**best** attempt, not the latest: a pass must not be erased by one bad sitting.
Best is `(passed, normalised score, attempt_number)` — pass first, then score,
with recency **last** so it only ever breaks a genuine tie rather than quietly
outranking a better result.

Scores are normalised to 0–100 on the way through, because SCORM's
`score.min`/`score.max` are declared by the content: a module scoring 0–10 would
otherwise land in a 0–100 gradebook as 8% after a perfect run.

### AICC is a different model, not an older SCORM

`aicc.core.lesson_status` is a **letter string** whose components are all
optional and combinable (`CP`, `CL`, `CRL`), stored and returned byte-for-byte
because content compares the string it set. `aicc.core.student_data` is the
LMS-to-content channel and has no SCORM equivalent at all.

Two errors here were found only by writing the conformance suite:

- **The status vocabulary was wrong.** The first pass declared only
  `(C, L, S, R)` — omitting **P** and **F**, which is how *any* passing AICC
  module reports its result. Every scored module would have failed to set its
  status, and nothing would have said why.
- **`L` means resumable, not finished.** The lifecycle check treated "the status
  contains L" as "the attempt is over", which closes an attempt at exactly the
  moment suspend/resume becomes necessary. What closes an attempt is
  `exit_lesson`; `L` is what keeps it open.

### xAPI: the edges are the interesting part

- **A statement `id` is mandatory and is the idempotency key.** The 2nd edition
  makes de-duplication the receiver's job. A server-minted id cannot
  de-duplicate a retry the sender never knew it made, so a statement without one
  is refused.
- **Duplicates and conflicts are reported separately**, because they mean
  different things: a duplicate is a client retrying on a flaky link and is
  benign, while a conflict is a sender reusing an id for different content and
  is a data-integrity problem. Collapsing them hides the second behind the first.
- **An Agent's identity is its `account`/`mbox`, never its `name`.** `name` is a
  display label; accepting it as identity gives the same learner a fresh actor
  row on every statement they post. The identity lookup reads `account`, then
  `mbox`/`mbox_sha1sum`/`openid`, and only then an object's `id` — an Activity
  is identified by its IRI and usually has no `name` at all, so a name-only
  lookup rejects every well-formed activity statement.
- **Verbs dedupe on the IRI**, so "completed" and "Completed" stay one verb and
  joins keep working.

`statements_for_flight` renders a completed flight booking as statements. That
is the reason for adopting xAPI rather than extending the gradebook: a flight is
not a course event and never fit the assessment tables, but it belongs in the
same statement stream as the e-learning that preceded it.

### A recursion bug worth writing down

The xAPI LRS authenticates with HTTP Basic by delegating to
`collaboration.calendar_views._resolve_calendar_user`, so the credential check
exists in exactly one place. That helper begins by reading `request.user` — on
a **DRF** `Request` that is a property which *runs authentication*, so the
delegation re-entered the authenticator and blew the stack:

```
RecursionError: maximum recursion depth exceeded
  454  standards/api.py            line 279, in authenticate
  454  collaboration/calendar_views.py line 125, in _resolve_calendar_user
  454  rest_framework/request.py   line 232, in user
  454  rest_framework/request.py   line 389, in _authenticate
```

The CalDAV views that helper was written for are plain Django views, where
`request.user` is an inert lazy object — which is precisely why it was safe
there and not here. The fix is to unwrap to `request._request` before calling
it. **A helper written for one kind of view is not automatically safe on
another, and the difference is invisible until the stack dies.**

### A test that asserted the wrong thing, and passed

`assert XapiStatementsView.as_view().csrf_exempt is True` passes. So does
`assert RuntimeView.as_view().csrf_exempt is False` — **both are True for every
DRF view**, because DRF wraps them all in `csrf_exempt` and enforces CSRF itself
inside `SessionAuthentication`.

The first assertion is therefore vacuous, and the second would have been
actively wrong (it happens to pass here only by coincidence of the default). Both
were replaced with behavioural tests: the LRS accepts a CSRF-less Basic request,
and a session-authenticated POST to the runtime without a CSRF token is refused.
Sprint 19's CalDAV lesson in reverse — **assert the answer, not the
implementation.**

### API surface

```
/api/standards/scorm/runtime/        POST  Initialize/GetValue/SetValue/Commit/
                                          Terminate/GetLastError/GetErrorString/
                                          GetDiagnostic
/api/standards/aicc/runtime/         POST  the AICC call cycle
/api/standards/xapi/statements       POST/GET  the LRS (no trailing slash)
```

Four independent flags: `standards.scorm`, `standards.cmi5`, `standards.aicc`,
`standards.xapi`. Every one has a flag-off test asserting **403 carrying the
flag key** — the empty-403 defect from §6y, guarded against here.

A cmi5 package with only the SCORM flag on is refused rather than served through
the wrong vocabulary, and a learner outside the offering gets **404, not 403**:
whether a package exists is itself information they should not have. Membership
is `("active", "completed")` for the fourth time now — the same pair the tutor,
the calendar and the conversation index all had to agree on.

### Migration and seed

`standards/0001_initial` applied → reverted → reapplied;
`makemigrations --check` clean. `_seed_standards()` turns the four flags on,
seeds one package of each version, and seeds one **resumable** 2004 attempt with
a bookmark, so the resume path has something real to resume rather than only
being exercised in tests. **Idempotent across repeated runs**:
`Standards: 1 scorm runtimes, 0 interactions, 0 aicc attempts, 0 xapi
statements, 0 xapi actors, 0 xapi activities`.

### Full regression

`pytest tests/operations tests/aviation tests/api tests/security tests/lti
tests/ai tests/collaboration tests/standards` — **1712 passed, 0 failed**
(32m50s). Exactly 1591 from Sprint 19 plus the 121 new tests, so nothing
pre-existing moved.

### Not yet done in this sprint

Task 3's vendor adapters (Turnitin, Panopto, Google Drive, Microsoft 365) were
not implemented in this pass — see **§6aa** below, which does them along with
the frontend surfaces and the browser verification.

## 6aa. Phase 4 Sprint 20 task 3 — vendor connectors, frontend surfaces, browser pass

**Turnitin / Panopto / Google Drive / Microsoft 365 adapters, the player and
connector desk, and the browser verification that found four defects the tests
did not.**

42 new tests (37 adapter/connector, 4 seed-contract, plus the seed run) — 160 in
`tests/standards/` in total. Every one of them passed. **The browser pass found
four defects anyway**, which is the finding worth recording.

### The tests passed and the page was still broken

Three of the four were the same shape: a helper was tested, and the view that
calls it was not.

**1. The connector desk never sent a course.** `ToolProxyView` resolves
`offering` from the request body and answers **404** without one — correctly,
because vendor access is granted per course section. The desk's `open()` posted
`{}`. So *every* Browse button returned "not offered on this course", and the
four refusals the page was written to distinguish were all unreachable from the
only screen that offered them. The API tests passed because they posted a real
offering; the page's own call site was never exercised.

The fix is not to relax the proxy. It is to make the desk course-scoped, with a
section picker, the offering list narrowed to what the caller could actually
browse (`instructor_id` for instructors, as `Gradebook` already does). A picker
listing courses that answer 404 would reproduce the same misleading message more
politely.

**2. The player's state panel could never populate.** `call()` set state only when
`data.runtime !== undefined || data.attempt_number !== undefined`. The API
returned the runtime snapshot from exactly one branch — the fallback for a
non-ADL `GetState` call that the player never makes, because SCORM has no such
call. The eight calls are fixed. So `setState` never ran and every field read
`—` forever.

`RuntimeView._serialize` now returns the ADL triple **and** the snapshot on
every call. Additive: `result`/`last_error`/`error_string` keep exactly the
shape `LMSInitialize` returns to content, so the injected shim reads the same
string. Verified live — Initialize → Attempt 1 / Version 1.2; `SetValue`
completion + score; Commit → `completed` / `87.000`, and the existing
`academic_scormattempt` rollup row updated to `87.00` at the same second.

**3. `last_used_at` never appeared.** The proxy stamps it on every successful
call; the desk never invalidated `['tool-connectors']`, so the card kept reading
"never" until a manual reload. Now invalidates on success, and renders through
`formatWhen` rather than the raw ISO string.

**4. The frame probe was unreadable.** `window.parent.API = window.API` cannot
work: the frame is `sandbox="allow-scripts allow-forms"` with no
`allow-same-origin`, so it has an opaque origin and the assignment always threw
into a silent `catch`. The comment claimed packages that walk up to their host
would find the API; they cannot, and could not have.

Kept the sandbox — dropping `allow-same-origin` to make the comment true would
hand packaged content the LMS origin's cookies, which is a far worse trade. The
dead assignment is gone and the probe now reports over `postMessage`, the one
channel that crosses an opaque origin by design. The host renders it, so the
API surface is checkable:

```
window.API: true
window.API_1484_11: true
LMS endpoint: /api/standards/scorm/runtime/
```

### The refusals are the feature, so they must stay apart

Four different failures, four different statuses, verified by driving the real
API with the admin session:

| call | status | body |
|---|---|---|
| `panopto` (no grant), valid offering | **403** | `not_authorised`, names the vendor, `remediation.action: authorise_account` |
| `gdrive` `list_videos` | **400** | `capability_unsupported`, lists `["list_files", "share_link"]` |
| `gdrive`, no offering / other course | **404** | `Not found.` |
| `gdrive` `list_files`, its own course | **200** | three files |

An unauthorised connector returning an empty list would be indistinguishable
from a course with no files, and the instructor would conclude the wrong thing
about their own materials. A 502 means the tenant authorised a provider this
deployment has no adapter for — a platform bug, not a user one, and invisible
unless named.

**Turnitin is deliberately absent from the dispatcher.** Its capabilities are
`submit` and `poll`, both of which take an attempt the caller must not choose; a
generic `{capability}` endpoint handed `poll` plus an arbitrary id would read
another student's originality report. It is reached through
`academic.services.originality_service`, which owns the attempt.

`TurnitinOriginalityProvider` resolves the connector **per call** and **raises**
rather than falling back to the internal provider. `get_provider`'s internal
fallback is right for a typo and dangerous for Turnitin: the caller would get a
plausible similarity number computed by a different algorithm, with nothing
marking it as not-Turnitin.

### An authorisation record is not a token

`ToolConnector.is_authorised` records that an administrator completed an OAuth
grant out of band. It never stores a token. There is also no endpoint that
*mints* one — an endpoint that flipped `is_authorised` would let anyone grant
themselves a Turnitin account for the institution. The viewset is read-only for
that reason, not by habit.

### Pre-existing bug found on the way: `--clean` had never run

`seed_tenant_data --clean` has been raising `NameError: name 'PushDelivery' is
not defined`. Eleven Sprint 19/20 models were appended to the teardown list
with **no imports**, so the teardown path had never executed — not once, in any
sprint that added a model. The seed runs without `--clean` by default and no
test invoked it, so nothing noticed. Fixed with function-local imports;
`--clean` now works end to end for the first time, and `test_seed_contract.py`
now AST-guards `_clean` so the next appended model cannot repeat it.

This is the same lesson as §6y, one level down: a path nobody runs is not a path
that works.

### Seed

`_seed_tool_connectors()` configures four connectors and authorises **only**
gdrive, scoped to `offering_cs101`. Deliberate: the 403 path has to stay
reachable by hand, and the only authorised connector is also the only scoped
one, so the desk demonstrates success *and* the honest 404 on the same screen.
Idempotent: `Tool connectors: 4 configured, 1 authorised` across three runs.

### Gates

`tsc -b` clean · `npm run build` ✓1.94s · i18n **327 keys × 5 locales** all
covered · oxlint **15 warnings, 0 errors, none in the Sprint 20 files**
(`ToolConnectors.tsx` and `StandardsPlayer.tsx` are individually clean) ·
`makemigrations --check` clean.

Full regression: `./nightly-tests.sh` — **2075 passed, 1 skipped, 0 failed**
(32m26s, exit 0). See §6bb for why the gate is that script and not
`pytest tests/`, and for the two isolation defects the attempts to run it
uncovered.

### The pattern, again

Three of the four defects were a tested helper and an untested call site. A test
written from the same assumption as the code confirms the assumption; it does not
check the wiring. What found all of them was opening the page and clicking the
button — a question nobody had asked, asked for the first time.

## 6bb. The test suite and the dev tenant share one database

**A 16-test failure that existed only in the full regression, was caused by
state no test created, and could not be reproduced by any subset of the suite.**

Sprint 20's full regression came back `16 failed, 2057 passed, 1 skipped`
(31m53s). All sixteen were in `tests/standards/test_tool_adapters.py` — a file
whose 37 tests passed, together, one minute earlier, and passed in every
subset combination tried since. Nothing was wrong with any of them.

### What the failures actually were

Two shapes, and the second is the one worth reading twice:

- **14 × `IntegrityError: duplicate key value violates unique constraint
  "uniq_tool_connector_per_tenant"`** — `Key (provider_key)=(gdrive) already
  exists`. The `connector` fixture issued an `INSERT`, and four rows already
  existed.
- **1 × `test_unauthorised_is_403_naming_the_vendor`: `assert 404 == 403`.** No
  crash. The endpoint did something defensible and the assertion was simply
  wrong for the database it was running against.

That second one is the dangerous half. A test that raises is a test that
announces itself. A test that asserts 403, is handed 404 by correct behaviour,
and fails for a reason unrelated to the code path it was written to examine is a
test that will be "fixed" by someone loosening the assertion.

### Why four connectors existed that no test made

`tests/conftest.py` does not build a throwaway database. It detects a
pre-migrated `test` schema and reuses it — deliberate, documented, and correct
for a suite that seeds its own tenants. But that schema is not a test artefact.
It is **the development tenant's schema**: the same `full-lms` database, the
same `test` schema, reachable at `test.localhost`.

And Sprint 20 wrote into it. The browser-verification pass runs
`manage.py seed_tenant_data --schema=test`, and `_seed_tool_connectors()`
writes four connectors — turnitin, panopto, microsoft365, and **gdrive,
authorised and scoped to `offering_cs101`**.

So the sequence was: seed the tenant so a human can click through the page,
run the suite, and 16 tests meet their own seed data.

`provider_key` is unique per tenant — correctly, since it records *one* grant
per vendor. That constraint is doing its job. The defect is that the tests
treated an empty table as a precondition they never stated.

### The refusal test is the clearest evidence

`test_unauthorised_is_403_naming_the_vendor` never created a connector. It
called the proxy with no `offering` scope in play and asserted **403**, which is
what the endpoint returns when no authorised connector matches the offering.

Against the seeded tenant, a matching gdrive connector *does* exist: authorised,
and linked to `offering_cs101` rather than the test's own offering. The endpoint
returned **404** — the honest answer for "exists, authorised, but not available
to this course". Correct code, wrong assertion, green suite before the seed and
red suite after it.

Two further tests inherited the same unstated precondition:
`test_unauthorised_tenant_raises_rather_than_falling_back` expected
`NotAuthorised` from a tenant that, once seeded, was in fact authorised.

### Why four bisect steps found nothing

Every subset passed:

| Run | Result |
|---|---|
| `test_tool_adapters.py` alone | 37 passed |
| `test_seed_contract.py` + `test_tool_adapters.py` | 41 passed |
| `test_publication.py` + `test_tool_adapters.py` | 46 passed |
| `test_smoke` + `test_isolation` + `test_integration` + adapters | 187 passed |
| a live poll of the connector table during a run | 0 rows, the whole time |

The failure is a property of the whole run, not of any part of it, and no
amount of subsetting finds a property that only exists in the combination.
Worse, the schema had already been emptied by the time the bisect began, so the
state that caused the failures was gone and unrecoverable. The evidence was in
the log — `DETAIL: Key (provider_key)=(gdrive) already exists` — and the first
thing to ask of that line was *which* gdrive.

### What was fixed

1. **The `connector` fixture upserts and resets.** `get_or_create` on
   `provider_key`, then writes `kind`, `is_authorised` and scope on every call.
   A test now states the connector state it needs instead of inheriting
   whatever last touched the schema. Non-destructive: it reuses the seeded row
   rather than deleting it.
2. **Every refusal test states its precondition.** Both tests above now create
   the unauthorised connector they are asserting about.
3. **`ToolConnector.objects.get()` → `.get(pk=row.pk)`** in the write-contract
   test, which would raise `MultipleObjectsReturned` the moment the dev seed
   shares the schema.

### The guard, and proof that it bites

`TestAmbientSeedIsolation` plants the exact seeded state — an authorised,
other-offering-scoped gdrive — *inside* the test and then asserts the behaviour
that must hold anyway. It is written with `get_or_create` so it passes in both
the empty and the seeded case; a guard that only worked in the empty case would
have sailed through the failure it was written for.

Verified by mutation: reverting the fixture to `create()` makes **both** guards
fail; restoring it makes them pass.

```
mutated: fixture INSERTs again
2 failed, 2 warnings in 1.07s        # TestAmbientSeedIsolation
RESTORED
164 passed, 4 warnings in 134.92s    # tests/standards/ against the seeded schema
```

### The pattern, one level out

§6y and §6aa both recorded the same fault: *a tested helper and an untested
call site*. This is the same shape with the code removed entirely. The
assumption lived in neither the helper nor the caller — it lived in the
**environment**, and the environment was not reset between the person clicking
through the UI and the person running the suite.

An assumption about the database is an assumption about a shared resource. If
two things use it, it is shared until something proves otherwise, and "the tests
pass" is not that proof — it is what you observe when the other user happens to
be logged out.

### The converse, and a cache nobody looks at

Isolating the fix meant running the gate repeatedly, and three full runs came
back with **three disjoint failure sets**:

| Run | Schema | Failed | Where |
|---|---|---|---|
| 20b | seeded | 16 | `tests/standards/test_tool_adapters.py` only |
| 20c | re-seeded | 10 | `tests/assessment`, `tests/api` |
| 20d | emptied | 14 | `tests/aviation`, `tests/operations` |

Zero overlap. Nothing in the three files under test changed between runs. A
failure that moves between runs is not a code defect — it is state, and there
were two of it.

**The converse of the fixture defect.** Run 20d's failures all read `No
institution exists to register risks in.` `TestSafetyRiskRegister` and the
operations suites create a user and post a payload — and **no institution**.
`SafetyRiskEntry.perform_create` resolves one with `_default_institution()`.
They passed in 20b and in the 1712-green Sprint 20 core run for the same reason
the connector tests failed there: the dev seed was in the schema. So the
standards suite assumed the shared schema was **empty** and the aviation suite
assumes it is **populated**. No schema state satisfies both by luck; it has to
be a documented state.

**The cache.** 20c's failures were burst- and rate-limit counters reading one or
two requests high — `assert 101 == (50 * 2)`. Those counters live in `Redis`,
which outlives the test process, the dev server, and the run. `nightly-tests.sh`
flushes it in pre-flight and says why in its own header: *browser verification
writes into the `test` schema*. My three runs skipped that flush, so counters
from the browser session and from each other leaked in. None of the debugging
was looking at a cache, because the symptom looked like test isolation.

**The gate is therefore the script, not the command.** `pytest tests/` by itself
is not a regression run on this project: it needs `TRUNCATE test.audit_events`,
a Redis `flushdb`, the demo seed present, and the clock pinned
(`NIGHTLY_CLOCK=23:30`) — all four of which `nightly-tests.sh` does, and all
four of which this sprint's first three attempts omitted. Sprint 20 task 3's
gate was run with it.

Gate result:

```
$ ./nightly-tests.sh            # clock pinned to 23:30, audit_events truncated,
                                # redis flushed, demo seed present
2075 passed, 1 skipped, 158 warnings in 1946.20s (0:32:26)   exit code 0
```

2076 total. The script re-applies the demo seed afterwards, so the browser
session keeps its state.

#### Collection note

Sprint 20 core's 1712 was collected over a **subset** of `tests/` — operations,
aviation, api, security, lti, ai, collaboration, standards — so it is not
directly comparable to a full-suite total. Runs 20b, 20c, 20d and this gate all
collect the same suite and land within two tests of one another (2074–2076);
the two are the `TestAmbientSeedIsolation` guards added while fixing the
connector fixture, which is the only test-count change this task made.



### ✅ Shipped in Phase F (2026-09-30) — tests/api/test_phase_f.py (21 tests)
- Availability-rule + exception authoring UI (Authoring tab in
  CourseDetail: AvailabilityRulesEditor, ExceptionsPanel); SCORM manager
  UI; offering 'complete' read-only freeze enforcement (409 on
  PUT/PATCH/DELETE); notification channel preferences + digest endpoint
  + Profile card; per-item auto-linked chat channels (activity items);
  SCORM zip manifest parsing + runtime commit + rollup analytics;
  assessment page breaks (row #28 now ✅).

### Still open
- **Penetration test** (Phase 2 Sprint 12 task 5): an external engagement plus
  remediation — the one Sprint 12 item left open, and the Phase 2 close-out action
- Banner upload UI (field ships); group-set member move/remove buttons;
  peer-review inline grading view (payload API shipped); in-app SCORM
  player (runtime + rollup shipped); per-course locale override;
  automated accessibility (Ally-style) scores
- Chat: websocket delivery (Django Channels) — polling REST today; unread
  counts / read markers; per-channel member picker UI (API done)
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

## 6bc. Phase 4 Sprints 21–26 + the final full gate (2026-10-06)

### The gate result — the numbers a reviewer should stop at

`./nightly-tests.sh` (seed → truncate → Redis flush → run → re-seed, clock
pinned 23:30), log `logs/nightly/2026-10-06_1409_clock-2330.log`:

```
2166 passed, 1 skipped, 158 warnings in 1911.64s (0:31:51)
```

vs the previous gate's 2075 → **+91 = exactly this program's new tests**:
20 MCP (S21) + 15 connectors (S22) + 25 provider/key-vault (S23) +
31 audit-export/anchor/sync (S24). Zero failures on the first full run.

Other gates on the same commit:

| Gate | Result |
|---|---|
| `manage.py makemigrations --check` | No changes detected |
| `npx tsc -b` | exit 0, no output |
| `npx oxlint` | 0 errors (15 standing warnings) |
| `npm run build` | built in 2.18s (standing chunk/sourcemap warnings) |
| `scripts/check_i18n_keys.py` | All 5 locales cover 327 referenced keys |

### What the new suites caught before the gate did

**Sprint 23 — `BedrockBackend` was abstract.** The new backend overrode
`_call_api` but not `count_tokens`, so `create_backend("aws_bedrock", …)`
raised `TypeError: Can't instantiate abstract class` at *call* time, not
import time. Fixed by delegating to `OpenAIBackend.count_tokens` (same
wire it rides). Lesson re-learned: the factory-resolution test in
`tests/ai/test_sprint23_providers.py` parameterises every provider ×
expected class, which is what found it — a test that only checked
"openai works" would not.

**Sprint 23 — `health_snapshot` "latest" was nondeterministic.** Probes
written in one transaction share `checked_at` (identical microsecond not
guaranteed to differ); `checks.first()` under `-checked_at` ordering then
returns either row. Fixed with an explicit `-id` tiebreaker. Timestamp
ordering without a unique tiebreaker is a coin flip dressed as an order.

**Sprint 23 — a 429'd key is `active` but not serving.** `mark_exhausted`
deliberately keeps `status=active` (audit trail) and sets `priority=0`.
The health panel originally counted it as an available key; it now reports
`sitting_out` separately, so the panel can say "serving on fewer keys than
it owns". The first test run is what exposed the ambiguity — the model
was right, the panel's vocabulary was not.

**Sprint 23 — models never registered.** `ai/keys_models.py` defines
Django models but lives outside `models.py`; without the re-export at the
bottom of `ai/models.py` (the `ops_models`/`governance_models` pattern)
Django would not discover the tables and `makemigrations` would have
silently produced nothing. Caught before running, by checking for the
existing import pattern.

**Sprint 24 — `AuditLogger().log(actor=None)` crashes.** `audit.py:279`
does `actor.id` unconditionally → `AttributeError`, i.e. an anchor written
by the system would have been an orphaned 500. Fixed with the nullable-
actor path Sprint 22 established: build `AuditEvent` directly with
`actor_email="system@certificates"`. The pattern exists and is now used
in three apps; a fourth app rediscovered why it exists.

**Sprint 24 — instructors do not hold `schedule.manage`.** The offline
sync's "sync for another pilot" gate was written against the permission
enum; the actual RBAC table gives schedule.manage to coordinators, not
instructors — who are precisely the people logging entries for students.
Widened to `effective_system_roles ∩ {instructor, chief_flight_instructor}`
∨ `schedule.manage` ∧ staff. A permission written from memory instead of
from `ROLE_PERMISSIONS` is a bug waiting for its first user.

**Sprint 24 — the shared schema has 11 seeded flight-log entries.**
`FlightLogEntry.objects.get()` in a test returns them; own-row queries
must go through the response's `entry_id`. Same lesson as 6bb: the dev
seed is always in the room.

**Sprint 24 — slash conventions are not cosmetic.** The test constants
missed trailing slashes (301s from `APPEND_SLASH`, empty bodies) and the
public verify route has *no* trailing slash while everything else does.
Both are conventions a test now pins.

### Sprints 25–26 — documentation, and the honesty check in it

Seven documents: `docs/development/API-REFERENCE.md`,
`docs/development/EXTENSION-GUIDES.md`,
`docs/integrations/MONDAY-INTEGRATION.md`,
`docs/integrations/WEBHOOK-EVENT-CATALOG.md`,
`docs/training/ROLE-MANUALS-UPGRADE.md`,
`docs/operations/UAT-SCRIPT.md`, `docs/operations/CUTOVER-PLAN.md`.

One caught a claim that would not have survived contact with the code:
the webhook catalog read like events are dispatched, but only the
catalog (`OUTBOUND_EVENTS`) and the *inbound* ingest exist — no emitter,
no subscription, no dispatch. The document now states exactly that split
(live inbound / contract-only outbound) instead of a fiction.

### Still open, deliberately, and recorded where it will be read

- Monday.com mapping workshop entry criterion **not held**; live-credential
  transports are local fakes (`docs/integrations/MONDAY-INTEGRATION.md` §4).
- Outbound webhook **dispatch** is a contract, not a feature
  (`WEBHOOK-EVENT-CATALOG.md` status note).
- ISO 27001 certification + external pen test are **operator actions**
  with evidence plans on file (`docs/compliance/`).
- Sprint 24 pilot flags ship **dark**; enabling is a per-tenant decision.

## 6bd. Sprint 27 — Blackboard-instructor-workflow gap delivery (2026-10-06)

Section for the Blackboard Learn instructor-workflow upgrade (the "Mapping
Blackboard Learn Instructor Features" program's last working sprint —
flown against `docs/compare/blackboard-gap-analysis.md` §5 and the User's
Mapping doc §15 rows). The gate for this commit:

```
2290 passed, 1 skipped, 158 warnings in 7202.46s (2:00:02)
```

(`./nightly-tests.sh`, clock pinned 23:30, log
`logs/nightly/2026-10-06_2035_clock-2330.log`.) Previous gate 2166 →
**+124**, matching the 120 new test functions in §5.3 plus four
parametrised cases in the grading-modes suite. Zero failures. (The floor
was slow that night — the 19:30 reference run of the same tree finished
in ~35 min; this one took 2h under heavy machine contention. Same green
verdict.)

### What this sprint actually changed

**Auto-grading engine** (`assessment/services/auto_grader.py`).
`score_answer` scores what a computer can score (mcq/ordering/matching +
the three aviation types) and `grade_attempt` writes `AttemptAnswer.score`
+ `is_correct`, writes the previously-decorative `total_score`, and emits a
reconciliation report; `question_analysis` gives instructors
difficulty/discrimination without a statistician. Idempotent; only writes
totals when every answer is graded. `assessment_result_service` surfaces
the auto score when no manual mark exists, so a graded MCQ result is no
longer "unmarked".

**Regulatory certificate/regulatory content rules** (`academic`).
`Assessment.group_assignment` + shared group attempts + group-scoped
attempt cap + `apply-group-score` fan-out; `AssessmentAccommodation`
medical/currency types that must cite the credential; flight-hours,
simulator-usage and regulatory-compliance reports with CSV + audit events;
regulatory attendance return + CSV; `certificate`/`regulatory` content
rules (medical licence / type rating / proficiency check) evaluated from
the pilot currency ledger; three new notification types
(currency_expiry, certificate_status, regulatory_deadline), certificate
release/revoke holder notifications, and a nightly licence-expiry sweep
(Celery beat) so currency lapsing is *enforced and announced*, not just
recorded; aviation MCP tools.

### New tests this sprint

Total new: 120 new test functions (see the §5.3 table in
`docs/compare/blackboard-gap-analysis.md`; `tests/api/test_content_delivery.py`
grown 24 → 38). Gate delta +124 over the 2166 baseline (the four extra are
parametrised cases in `test_grading_modes_with_questions.py`).

Other gates on the same commit: `makemigrations --check` no changes;
`npx tsc -b` exit 0; `npx oxlint` 0 errors (15 standing warnings);
`npm run build` green.

### What the new suites caught

**Sprint 27 — the aviation report flags the student's own record by
default, everyone else needs a role.** The flight-hours report's default is
"my record", and reading *others* requires staff/exporter roles; a student
hitting another pilot's record is 403. The test that asserts the 403 is
what makes that a behavior, not a comment.

**Sprint 27 — `score_answer` is partial-credit functional, and the
automarked answer no longer hides behind a "pending" gate.** And the
`unmarked` count now excludes auto-graded answers, so the instructor's
"needs marking" queue stays honest once the engine scored the attempt.

**Sprint 27 — the simulator-usage report is an export role, not a
student's read.** The endpoint sits behind `SCHEDULE_MANAGE`/`AUDIT_EXPORT`,
and the test proves a student gets 403 while a coordinator exports CSV and
an audit event records the export. A report an instructor can run for
regulatory return of simulator hours is only a report if someone with the
right to see the fleet can run it, and only a *regulatory* report if it
cites an authority. The tests pin which.

**Sprint 27 — the medical/currency accommodation must cite the
credential.** `AssessmentAccommodation` now *requires* the medical
certificate / licence / type rating / proficiency check it is granting the
extension for, and the start flow honors it at sitting time — the 
accommodation only honors the aviation types that reference a real
credential, and a certificate-based sitting on an expired/revoked
credential fails closed.

### What the gate did not count

- The `respond`-and-audit of the moderation override path (`scoring_views`)
  is covered by `test_moderation_audit.py` (4 tests) — same suite the gate
  ran; the audit rows don't appear in the summary because they are written
  to the `test` schema and the nightly truncates `audit_events` in
  pre-flight, not post. The assertion is the event exists in the DB, not a
  log line.
- Roadmap items (#14, #25–26, #35–37) are intentionally not claimed in
  this section — they are documented in `blackboard-gap-analysis.md` §5.2
  and the Mapping doc §19.2 as remaining.
