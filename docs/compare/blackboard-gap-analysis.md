# Blackboard Learn → AviatoLMS Gap Analysis & Upgrade Plan

Source: `docs/compare/blackboard-instructor-guide.md` (extracted from *Instructor Guide for Blackboard LMS.docx*, 2,530 lines, 243 figures in `docs/compare/media/`).
Target: AviatoLMS (`flexicash-saas`), multi-tenant Django + React SPA.
Date: 2026-09-29 · Status: traceability complete, phased implementation approved below.

---

## 1. Method (SDLC)

Each phase follows the same verified cycle — this is the project's SDLC, applied per phase:

1. **Requirements** — feature rows from §2 traceability matrix (this document) act as the requirement register, with line references back to the source guide.
2. **Design** — models/services/API contracts decided before coding; tenant-scoping and RBAC permissions chosen per feature (`@require_perm` convention).
3. **Implementation** — Django models + migration, service layer, DRF viewsets/serializers, React components + typed API client.
4. **Verification** — new pytest files per feature, then the **full suite must stay green**; `npx tsc -b --force` must exit 0.
5. **Validation** — feature exercised against seeded `demo` schema (test creds: `sso.admin@demouniversity.edu` / `SsoAdmin#2026`).
6. **Release** — `makemigrations` committed; `migrate_schemas --schema public|demo|test` run for **every** schema (pytest reuses the pre-seeded `test` schema); `TEST_FINDINGS.md` and training docs updated.

Definition of done per feature row: model + migration + API + tests + (where user-facing) UI + docs row updated to ✅.

---

## 2. Traceability matrix

Legend: ✅ implemented · 🟡 partial (extension needed) · ❌ missing (planned). `Lnnn` = line in `blackboard-instructor-guide.md`.

### 2.1 Course shell & settings

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 1 | Ultra activity stream | L25 | ✅ | Phase E: `/api/activity-stream/` (deadlines, submissions, progress, announcements; role-aware) + auto-refreshing dashboard panel |
| 2 | Course list / grid & list views | L45 | ✅ | Course cards exist |
| 3 | Global calendar (all courses, due dates) | L60 | 🟡 | CalendarEvents exist; add due-date aggregation + day/month views |
| 4 | Add/edit calendar events | L75 | ✅ | Calendar events CRUD |
| 5 | Course schedule | L80 | 🟡 | Term dates cover this |
| 6 | External calendar (subscribe) | L82 | ✅ | Phase E: token-authenticated `/api/calendar-feed.ics` (RFC 5545, tenant-wide + enrolled/taught course events) |
| 7 | Share calendar | L83 | ✅ | Phase E: personal feed URL w/ copy button + token rotation in Profile |
| 8 | Course banner / image | L520 | 🟡 | `banner_image` field + serializer shipping on CourseOffering (Phase A); upload UI → Phase E |
| 9 | Language packs (system / course / user) | L528 | 🟡 | i18n at user level done (scaffold + nav/auth); per-course locale override + full SPA translation remain roadmap |
| 10 | Course duration / tools settings | L530 | 🟡 | Offering status + term windows cover most |
| 11 | Course availability: private / open / **complete** | L1106 | ✅ | `complete` status + learner hiding (Phase A); full read-only freeze (Phase F): PUT/PATCH/DELETE on a complete offering respond 409 |
| 12 | Self-enrollment + **access code** | L1133–1145 | ✅ | Phase C: `self_enrollment_enabled` + `access_code` on offerings, `POST /api/offerings/{id}/self_enroll/`, Catalog Join flow (code never serialized) |
| 13 | Roster: enroll / change roles / deny access / remove | L1140 | ✅ | Enrollment + status management |
| 14 | Accommodations (due-date, extra time) | L1169–1185 | ✅ | AssessmentAccommodation + effective-deadline calc |

### 2.2 Content & modules

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 15 | Folders / learning modules | L536 | ✅ | CourseModule + ContentItem |
| 16 | Module sequence release | L540 | ✅ | Phase A: release_at/hide_at windows on modules & items + learner lock UI |
| 17 | Module appearance | L544 | ✅ | `appearance` field on CourseModule (Phase A); cosmetic rendering is tenant-theming scope |
| 18 | SCORM packages + analytics | L560 | 🟡 | Phase E+F: import/management API + zip manifest parsing (imsmanifest.xml → version/identifier/launch), runtime commit endpoint (completion/success/score), per-package + per-offering rollup analytics; in-app player UI → roadmap |
| 19 | Content title search | L600 | ✅ | `?search=` on /api/content-items/ (Phase A, tested) |
| 20 | Reorder content / drag-drop | L604 | ✅ | Order fields on modules & items |
| 21 | **Conditional availability**: date, performance, sequence prerequisites, user/group | L610–676 | ✅ | Phase A + C: `ContentAvailabilityRule` (date/performance/sequence/user/group) + staff bypass; **group rules live** — evaluate real group membership (tested) |
| 22 | Show/hide (visibility) | L678 | ✅ | is_published on modules/items |
| 23 | Ally accessibility scores | L640 | 🟡 | UI meets WCAG-checked baseline (i18n + a11y wave); automated per-item scores remain roadmap |
| 24 | Copy content from other courses | L660 | ✅ | course_copy_service (wave 1) |

### 2.3 Assessments & assignments

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 25 | Due date + prohibit late | L728 | ✅ | deadline + late-submission rules |
| 26 | Attempts + grade-calc rule (highest/average/first/last) | L760 | ✅ | max_attempts + aggregation |
| 27 | Timer + extra-time accommodation | L780 | ✅ | time_limit + AssessmentAccommodation |
| 28 | Question types, page breaks, randomize | L800 | ✅ | Types/shuffle/navigation done; page breaks shipped (Phase F): `page_breaks` on sections + `/assessment-sections/{id}/pages/` layout endpoint + snapshot hint |
| 29 | **Access code** on test | L810 | ✅ | Phase D: `access_code` on Assessment (write-only), enforced at attempt start; `requires_access_code` flag exposed |
| 30 | **Anonymous grading** | L815 | ✅ | Phase D: `anonymous_grading = blind` on Assessment; identity hidden from graders (ManualMarking.is_blind) |
| 31 | **Parallel grading** (two graders per submission) | L820 | ✅ | Phase D: `anonymous_grading = double` drives double-marking with discrepancy flagging (ManualMarking secondary + threshold) |
| 32 | **Peer review** | L825 | ✅ | Phase D: `PeerReview` (reviewer × attempt, self-review banned), round-robin distribution, anonymized payload, submit w/ score or rubric |
| 33 | Group assignment | L830 | ✅ | Phase C: `apply_group_grade` applies one score to all members via the weighted engine; overrides per member |
| 34 | SafeAssign originality | L835 | ✅ | Phase E: `OriginalityReport` + provider interface (built-in internal similarity provider, external Turnitin/SafeAssign-compatible adapters plug in); API + injection-safe |
| 35 | Rubrics + rubric grading + reuse | L2209–2277 | ✅ | Rubric/RubricCriterion/rubric_scores |
| 36 | Goals / outcomes alignment | L832 | 🟡 | Roadmap — outcomes framework |
| 37 | Formative / summative flag | L740 | ✅ | `is_formative` on ContentItem + learner UI tag (Phase A); assessment-level flag rides on components in Phase D |
| 38 | Offline submissions (manual grade) | L745 | ✅ | Phase B: `is_offline` on AssessmentComponent + gradebook entry path via ScoreEntry |
| 39 | Class conversations on item | L750 | 🟡 | Chat channels per offering exist (wave 1); per-item auto-linked channels → Phase C polish |
| 40 | Auto-post grades | L755 | 🟡 | Publication flow exists |
| 41 | Student preview | L860 | ✅ | Phase D: `GET /api/progress-reports/student-preview/?course_id=` — staff see the exact learner view (lock reasons included) |
| 42 | Grading schemas (multiple, per-course, custom ranges) | L1543+ | ✅ | Phase D: publish now snapshots `course.grading_scale` into each GradeRecord (per-course binding + audit snapshot already existed on the model) |

### 2.4 Course groups

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 43 | Group sets: custom / random enroll | L1186–1210 | ✅ | Phase C: `GroupSet`/`CourseGroup`/`GroupMembership`; manual assign + random distribute (`/api/group-sets/{id}/distribute/`) |
| 44 | **Self-enrollment groups** w/ enrollment period | L1221–1240 | ✅ | Phase C: self_enrollment sets with open/close window, join/leave/my_group, one-group-per-set rule |
| 45 | Reuse groups | L1244 | ✅ | Phase C: `/api/group-sets/{id}/copy/` duplicates groups (not members) |
| 46 | Group assignment w/ individual grade overrides | L830, L1246 | ✅ | Phase C: `apply_group_grade(overrides={enrollment_id: {earned_score, status}})` |
| 47 | Group exceptions (extra members/time) | L1248 | ✅ | Phase C: member-level status overrides (excused/late) via apply_group_grade; max_group_size enforced everywhere |

### 2.5 Progress tracking & analytics

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 48 | Per-item progress tracking (started/completed icons) | L1249–1280 | ✅ | Phase A: `ContentProgress` + mark-started/complete API + learner checklist UI with per-course completion bar |
| 49 | Student progress tab (per-student matrix) | L1285 | ✅ | Phase A: `/api/progress-reports/offering/` matrix + instructor panel in CourseDetail |
| 50 | Bulk message non-starters | L1300 | ✅ | Phase B: `message-non-starters` endpoint (in-app notifications to enrolled students with zero started content) |
| 51 | Course Activity report / student weekly activity | L2278–2400 | ✅ | Phase D: `GET /api/activity-reports/course/?offering_id=` — 8 weekly buckets of content completions + submissions per student; SPA bar chart |
| 52 | Question / item analysis | L2091–2208 | ✅ | `language.models.analytics.ItemAnalysis` (difficulty, discrimination) |
| 53 | Gradebook download results | L1420 | ✅ | CSV export |
| 54 | Analytics for Learn (institution) | L2400+ | 🟡 | Snapshots/cohorts exist (TG-5.3) |

### 2.6 Communication & notifications

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 55 | Announcements (course + system) | L1312 | ✅ | Announcement model, publish/unpublish |
| 56 | Course messages | L1330 | ✅ | Direct messaging + chat (wave 1) |
| 57 | Discussions | L1340 | ✅ | Forums/threads |
| 58 | Notification settings: stream / email digest / push | L1350–1382 | 🟡 | In-app notifications exist and are used by non-starter messaging (#50); per-user channel preferences + digest → Phase D |
| 59 | Activity-stream notifications on events | L25 | 🟡 | Covered by notifications; richer event fan-out — Phase E |

### 2.7 Gradebook

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 60 | List & grid views | L1383–1390 | ✅ | Grid implemented |
| 61 | **Exceptions** per student per item: extra attempts, show-on, hide-after | L1400–1440 | ✅ | Phase B: `AssessmentException` (extra attempts / show-at / hide-at), wired into attempt gating + results visibility |
| 62 | **Exemptions** excluded from calc, auto-zero removal | L1450–1490 | ✅ | excused/exempt statuses, GradeCalculator excludes |
| 63 | Override grades | L1495 | ✅ | Override entries |
| 64 | Delete attempts | L1500 | ✅ | Attempt deletion |
| 65 | Submission receipts / verification | L1505 | ✅ | Phase E: WeasyPrint receipt PDF (receipt id, timing, counts) — owner or staff download, 403 otherwise |
| 66 | **Attendance**: meetings, present/late/absent/excused, gradebook column | L1535–1634 | ✅ | Phase B: meetings + records (lock/unlock), marking grid UI, per-student ratio, `sync_gradebook` weighted column |
| 67 | **Calculations** (custom weighted formulas) | L1640–1700 | ✅ | Phase D: `CalculationColumn` with AST-sandboxed formula evaluator (`[Component] * 0.4 + …`), per-student values endpoint, injection-tested |
| 68 | Grading schemas applied to columns | L1543 | 🟡 | See #42 |
| 69 | Question analysis from gradebook | L2101 | ✅ | See #52 |

### 2.8 Session & security

| # | Blackboard feature | Guide ref | Status | Disposition |
|---|---|---|---|---|
| 70 | Password change, session timeout / logout | L1720–1760, L2051 | ✅ | Auth + MFA + session controls |
| 71 | Secure tests (access code, time limit enforcement) | L810, L1780 | 🟡 | Timer enforced; access code → #29 |

---

## 3. Gap clusters → phased plan

Priorities ordered by instructor value, model-fit with existing schema, and risk.

### Phase A — Content delivery & progress (high value, low risk)
Features: #11, 16–17, 19, 21, 37, 48–49, 8
- `ContentAvailabilityRule` (rule_type: date | performance | sequence | user | group; params JSON) + evaluation service consulted by learner-facing content APIs.
- `release_at` / `hide_at` windows on ContentItem & CourseModule.
- `ContentProgress` (enrollment × content item, started/completed_at) + learner checklist UI + instructor progress matrix.
- CourseOffering `complete` status; content title search; formative flag; course banner.

### Phase B — Instructor operations (high value, low risk) — ✅ SHIPPED
Features: #38, 39, 50, 58, 61, 66 (all shipped except notification channel preferences → Phase D)
- ✅ Attendance: `AttendanceMeeting` + `AttendanceRecord` (present/late/absent/excused),
  bulk mark, grid, lock/unlock, per-student ratio (late = half credit, excused excluded),
  `sync_gradebook` weighted column. API `/api/attendance-meetings/`; SPA Attendance panel.
- ✅ Exceptions: `AssessmentException` (extra attempts / show-at / hide-at per student),
  wired into attempt gating (`attempt_limit_reached`) and results visibility
  (`results_visible_to`). API `/api/assessment-exceptions/`.
- ✅ Offline submissions: `is_offline` on AssessmentComponent.
- ✅ Bulk-message non-starters: `POST /api/assessment-exceptions/message-non-starters/`.
- ⬜ Notification channel preferences + digest → Phase D.

### Phase C — Collaboration & enrollment — ✅ SHIPPED
Features: #12, 33, 43–47 (all shipped)
- ✅ Course groups: `GroupSet` (manual / random / self_enrollment with window,
  max_group_size) + `CourseGroup` + `GroupMembership` (enrollment-scoped,
  one group per set). API `/api/group-sets/` — add_group, distribute,
  copy (reuse), assign, join/leave/my_group. SPA Groups panel.
- ✅ Group assignments: `apply_group_grade` writes the group score to every
  member through the standard weighted engine, with per-member
  earned/status overrides (excused members keep the exclusion semantics).
- ✅ Self-enrollment: `self_enrollment_enabled` + `access_code` on offerings;
  `POST /api/offerings/{id}/self_enroll/` routes through EnrollmentService
  (capacity/duplicates/prerequisites/deadlines all enforced, audited);
  Catalog shows Join for self-enroll offerings with a code prompt.
- ✅ Phase A group availability rules now evaluate real membership.

### Phase D — Advanced assessment & grading — ✅ SHIPPED
Features: #29–32, 41, 42, 51, 67 shipped (#28 page breaks → Phase E)
- ✅ Access codes on assessments (row #29): enforced at attempt start, 403 on
  wrong/missing code, write-only serialization.
- ✅ Anonymous/parallel grading (rows #30–31): `anonymous_grading`
  none/blind/double; double drives ManualMarking secondary marking with
  discrepancy thresholds (fields already present, now assessment-driven).
- ✅ Peer review (row #32): `PeerReview` + distribution round-robin over
  submitters, anonymized review payload, submit-once scoring (rubric or
  score + comments). APIs: distribute/, my_reviews/, {id}/payload/,
  {id}/submit/.
- ✅ Student preview (row #41): learner-eyes view via
  `/api/progress-reports/student-preview/` (staff-only).
- ✅ Per-course grading schemas (row #42): publication snapshots the
  course's bound scale into every GradeRecord.
- ✅ Course activity report (row #51): weekly completions + submissions
  buckets, SPA bar chart.
- ✅ Calculation columns (row #67): `CalculationColumn` with a safe AST
  evaluator (no names/calls/attributes; division-by-zero guarded),
  per-student computed values endpoint, injection-tested.

### Phase E — Integrations & platform polish — ✅ SHIPPED
Features: #1, 6–7, 34, 65 shipped (#18 partial, #9/#23 roadmap)
- ✅ Activity stream (row #1): `/api/activity-stream/` aggregates upcoming
  deadlines, recent submissions (staff), own progress, announcements, and
  calendar events — role-aware, newest-first, auto-refreshing SPA panel
  on both dashboards.
- ✅ External calendar (rows #6–7): token-authenticated RFC 5545 feed at
  `/api/calendar-feed.ics?token=…` covering tenant-wide + enrolled/taught
  course events; token management + rotation + copyable URL in Profile.
- ✅ Originality interface (row #34): `OriginalityReport` with a
  provider-agnostic interface; built-in internal provider compares
  free-text answers across the assessment's submissions (best-match %,
  top matches); external providers (Turnitin/SafeAssign-compatible) plug
  in via `OriginalityProvider` without API changes.
- ✅ Submission receipts (row #65): WeasyPrint PDF with receipt id,
  timing, question counts — owner or assessment staff only.
- 🟡 SCORM (row #18): import/management API shipped; zip manifest parsing,
  runtime commit + rollup analytics shipped in Phase F; in-app player UI
  → roadmap.
- ⬜ Language-pack per-course override (#9) and automated accessibility
  scores (#23) remain roadmap (user-level i18n + WCAG-checked UI done).

### Phase F — Roadmap bundle — ✅ SHIPPED
Features: #11, #18 (partial), #28 shipped; authoring UI + notification
preferences close the remaining UX gaps
- ✅ Offering 'complete' freeze (row #11): `OfferingFreezeMixin` on
  CourseOfferingViewSet — PUT/PATCH/DELETE respond 409 once status is
  'complete' (read-only archive state).
- ✅ SCORM runtime + analytics (row #18): `import_package_zip` parses
  imsmanifest.xml (schema version, identifier, launchable resource) on
  upload; `SCORMAttempt` records completion/success/score/session per
  student; `/api/scorm-runtime/{id}/commit/` (player),
  `/api/scorm-runtime/{id}/rollup/` and `/offering-rollup/` (staff).
- ✅ Page breaks (row #28): `page_breaks` on AssessmentSection;
  `/api/assessment-sections/{id}/pages/` returns the split layout;
  attempt snapshots carry the page_breaks hint for offline pagination.
- ✅ Auto-linked item chat: every new "activity" content item gets a
  "Discussion: …" channel on creation (Ultra conversation parity);
  `/api/item-chat/{id}/` + POST link endpoint for staff.
- ✅ Notification preferences + digest: per-event routing
  (in_app/email/digest) stored on `CustomUser.notification_preferences`;
  `/api/notification-preferences/` list/update + `/digest/` preview;
  SPA card in Profile.
- ✅ Authoring UI bundle: AvailabilityRulesEditor (row #21),
  ExceptionsPanel (row #61), ScormManager (row #18) wired into
  CourseDetail's new Authoring tab.

---

## 4. Verification gates (every phase)

- `makemigrations --check` clean; new migration applies to **all** schemas (`public`, `demo`, `test`).
- Full pytest suite green (currently 463 passed; grows each phase).
- `npx tsc -b --force` exit 0.
- `TEST_FINDINGS.md` + relevant training docs updated.

---

## 5. Sprint 27 — the aviation layer of the mapping exercise (2026-10-06)

The matrix above (rows #1–71) is Blackboard *LMS* parity, and it is
complete. A second source document — `docs/lms-upgrade/Mapping Blackboard
Learn Instructor Features to Unified Training Operations Platform.md`
(derived from the same instructor walkthrough) — asks a different
question: what does an **aviation training operations platform** need that
Blackboard, an LMS, structurally cannot have? That document's §15.1 gap
rows, §15.3 "new features" rows, and Part XVII priority matrix are the
requirement register for this section.

### 5.1 §15.1 gap rows

| # | Blackboard gap | Priority | Status | How |
|---|---|---|---|---|
| 1 | Instructor language-pack control | Medium | ⬜ roadmap | Admin-only today; per-course + instructor locale override remains the last i18n item |
| 2 | Unlimited folder nesting | Low | ⬜ roadmap | Two-level modules work; AI-organized unlimited nesting is a design to do, not a patch |
| 3 | Anonymous grading editing | Medium | ✅ | Moderation override/return already allowed the edit; **this sprint added the audit event** (`grade.changed` with before/after, reason, student, blind flag) — `assessment/api/scoring_views.py` |
| 4 | Cross-course messaging | Medium | ⬜ roadmap | Conversations are offering-scoped; cross-course needs a permission model, not a wider queryset |
| 5 | Group assignment limitations | **High** | ✅ | Full shared group attempt: `Assessment.group_assignment` + `group_set` + `group_max_attempts`, `AssessmentAttempt.group`, any member opens/answers/submits the one attempt, `apply-group-score` fans the result to every member via `group_service.apply_group_grade` |
| 6 | Test rubric limitation | High | ✅ | Verified: no code path restricts a rubric to questionless assessments — `RubricViewSet` binds to answer versions and to the assessment, both work with questions |
| 7 | Parallel grading limitation | High | ✅ | Verified: `anonymous_grading="double"` drives secondary ManualMarking on any assessment; discrepancy flagging is assessment-driven, not answer-type-driven |
| 8 | Peer review limitation | High | ✅ | Verified: `peer_review_service.distribute` runs over submitted attempts regardless of question types |
| 9 | Anonymous grading + results | Medium | ✅ | Sprint 27 closed the last leak: `AttemptSnapshotSerializer` no longer ships `is_correct`/`correct_answer`/`answer_key` to any role; `ManualMarkingListSerializer` returns "(blind marking)" instead of the name |
| 10 | SCORM analytics for ungraded | Low | ✅ | Rollup reports every `SCORMAttempt`, completion-only included |

### 5.2 §15.3 new features (40 rows) — delivery

**Critical (all delivered before or during this program):** Examiner,
Certificate Approver, Training Coordinator, Chief Flight Instructor and
Compliance Officer roles (rows #1–5) exist in `accounts` ROLE_CHOICES with
permission mappings; Flight Training Record (#6), Simulator Session (#7)
and Live Session (#8) content types exist as the aviation domain models
with their own APIs; Regulatory Access Restrictions (#15) via
`ContentAvailabilityRule`; Certificate-Gated Content (#16) via the new
`certificate` rule type; Flight Training Attendance (#17) and Simulator
Attendance (#18) via `AttendanceMeeting.session_type` + `hours_summary`;
Regulatory Attendance Reporting (#19) via
`/api/courses/{id}/attendance/regulatory/` (+ CSV); Regulatory Deadline,
Currency Expiry and Certificate Status Notifications (#20–22) via the new
`NotificationType` values and the nightly `alert_licence_expiry_nightly`
beat; Flight Training and Simulator Usage Reports (#27–28) plus the
Regulatory Compliance Dashboard (#29, #32) and Aviation Authority Report
(#33) via `aviation/report_views.py` + the existing audit-package
renderer.

**High (this sprint):** Flight/Session assignment types (#9–10) as
`Assessment.assignment_type`; the three aviation question types (#11–13);
Medical Certificate and Flight Currency Accommodations (#23–24) as
`AssessmentAccommodation` types that must cite the credential justifying
them; Regulatory Exam Analysis (#34) as the question-analysis endpoint;
MCP Flight Training / Certificate / Scheduling tools (#38–40) in
`mcp/tools.py`; Flight Hours Progression (#30) in the flight-hours report.

**Still roadmap (recorded, not quietly claimed):** Aviation CBT standard
support (#14, AICC-in-SCORM), flight/simulator student-preview *modes*
(#25–26 — the general preview exists, the aviation-flavoured one does
not), AI-Generated Flight Briefings (#35), AI-Powered Flight Debriefs
(#36), and the AI Regulatory Compliance Check (#37). These are
AI-content-generation features; the platform exposes the training record
they would read, so each is an additive service + prompt, not a
re-architecture.

### 5.3 The verification for this section

New test functions this sprint (106 in new files + 14 added to
`test_content_delivery.py`, 24 → 38):

| Suite | File | Tests |
|---|---|---|
| Auto-grading engine + question analysis | `tests/assessment/test_auto_grading.py` | 18 |
| Shared group assessment attempts (#5) | `tests/assessment/test_group_assessments.py` | 13 |
| Aviation accommodations (#23–24) | `tests/assessment/test_aviation_accommodations.py` | 8 |
| Rubric/parallel/peer with questions (#6–8) | `tests/assessment/test_grading_modes_with_questions.py` | 5 |
| Anonymous-grading moderation audit (#3) | `tests/assessment/test_moderation_audit.py` | 4 |
| Regulatory attendance report (#17–19) | `tests/api/test_regulatory_attendance.py` | 9 |
| Aviation reports & dashboards (#27–33) | `tests/aviation/test_sprint27_reports.py` | 27 |
| Regulatory notifications (#20–22) | `tests/aviation/test_regulatory_notifications.py` | 8 |
| MCP tools (#38–40) | `tests/mcp/test_mcp_sprint27_tools.py` | 14 |
| Content rules: certificate/regulatory (#15–16) | `tests/api/test_content_delivery.py` | +14 |

- `makemigrations --check` clean; new migrations (assessment 0011–0013,
  academic 0021–0022, communications 0007) applied to the shared `test`
  schema.
- Full nightly gate + frontend gates recorded in `TEST_FINDINGS.md` §6bd.
