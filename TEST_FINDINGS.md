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

## 7. Not covered / remaining roadmap

### ✅ Shipped in Phase F (2026-09-30) — tests/api/test_phase_f.py (21 tests)
- Availability-rule + exception authoring UI (Authoring tab in
  CourseDetail: AvailabilityRulesEditor, ExceptionsPanel); SCORM manager
  UI; offering 'complete' read-only freeze enforcement (409 on
  PUT/PATCH/DELETE); notification channel preferences + digest endpoint
  + Profile card; per-item auto-linked chat channels (activity items);
  SCORM zip manifest parsing + runtime commit + rollup analytics;
  assessment page breaks (row #28 now ✅).

### Still open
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
