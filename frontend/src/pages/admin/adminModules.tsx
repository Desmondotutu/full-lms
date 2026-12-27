/**
 * ADMIN-TAB-UI-SPEC — module catalog & landing page.
 *
 * §2  "Administrator Tools" is a grid of module cards with a cross-module
 *     search that filters ENTRIES as the admin types.
 * §1  Every module/entry is privilege-gated; entries without a backing
 *     capability are omitted — never a dead link ("omit, do not fake").
 * §4  Shared behavior lives in the panels themselves (Cancel/Save forms,
 *     toasts, audit-logged mutations, typed confirmations for destructive
 *     actions, write-only secrets).
 */
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/hooks/useAuth';
import { rolesOf } from '@/hooks/useRoles';
import { useDisabledPluginSlugs } from '@/hooks/usePlugins';
import apiClient from '@/api/client';
import { AdminDashboard, type AdminPanel } from './AdminDashboard';
import { SsoSettings } from './SsoSettings';
import { PrivacyRequestsPanel } from './PrivacyRequestsPanel';
import { RolesPanel } from './RolesPanel';
import { AuditTrailPanel } from './AuditTrailPanel';
import { LtiToolsPanel } from './LtiToolsPanel';
import { FeatureFlagsPanel } from './FeatureFlagsPanel';
import { AiProvidersPanel } from './AiProvidersPanel';
import { BrandingPanel } from './BrandingPanel';
import { QuotasPanel } from './QuotasPanel';
import { BatchOperationsPanel } from './BatchOperationsPanel';
import { HealthPanel } from './HealthPanel';
import { PasswordPolicyPanel } from './PasswordPolicyPanel';
import { SessionSettingsPanel } from './SessionSettingsPanel';
import { NotificationSettingsPanel } from './NotificationSettingsPanel';
import { AnnouncementsAdminPanel } from './AnnouncementsAdminPanel';
import { WorkflowAuthoringPanel } from './WorkflowAuthoringPanel';
import { AdminCourseMapPanel } from '@/components/AdminCourseMapPanel';
import { SystemSettings } from './SystemSettings';
import {
  AI_ADMIN_MODELS,
  INSTITUTION_ADMIN_MODELS,
  SUPER_ADMIN_MODELS,
  type ModelConfig,
} from './AdminConfig';

// ── §1 Privilege gating ───────────────────────────────────────────────

/**
 * Coarse per-module privileges, keyed to core_platform.rbac permissions.
 * The backend remains the source of truth (403 on direct API calls); this
 * only hides entries the role cannot use (spec §1.2).
 *
 * Slugs follow the Part VII hierarchy: `registrar` is now
 * `transcript_officer`, and the new Course Admin / User Admin / AI
 * Administrator roles get exactly the modules their permission set
 * supports (see core_platform.rbac.ROLE_PERMISSIONS).
 */
const MODULE_PRIVILEGES: Record<string, string[]> = {
  users: ['institution_admin', 'platform_admin', 'user_admin'],
  courses: ['institution_admin', 'platform_admin', 'course_admin', 'transcript_officer'],
  reference: ['institution_admin', 'platform_admin', 'course_admin', 'transcript_officer'],
  grading: ['institution_admin', 'platform_admin', 'transcript_officer'],
  integrations: ['institution_admin', 'platform_admin'],
  branding: ['institution_admin', 'platform_admin'],
  ai: ['institution_admin', 'platform_admin', 'ai_administrator'],
  tools: ['institution_admin', 'platform_admin', 'course_admin'],
  system: ['institution_admin', 'platform_admin'],
  platform: ['platform_admin'],
};

export function moduleAllowed(module: string, roles?: readonly string[]): boolean {
  if (!roles?.length) return false;
  const allowed = MODULE_PRIVILEGES[module];
  // Union Rule: any held role that permits the module unlocks it.
  return allowed ? roles.some((r) => allowed.includes(r)) : false;
}

/**
 * Stricter-than-the-module privileges for individual entries (§1.2: "omit,
 * do not fake"). A module is unlocked by the coarse role set above, but a
 * few entries inside it need a permission the module as a whole does not —
 * audit export and privacy erasure are the sensitive ones, so a User Admin
 * (who holds no AUDIT_VIEW) must not see them just because they see Users.
 */
const ENTRY_PRIVILEGES: Record<string, string[]> = {
  // The Announcements panel is only built for the privileged panel set
  // (buildPanels), so a Course Admin — who is allowed the `tools` module but
  // not that panel — must not be offered the entry either. Without this the
  // landing card linked to nothing.
  announcements: ['institution_admin', 'platform_admin'],
  roles: ['institution_admin', 'platform_admin'],
  audit: ['institution_admin', 'platform_admin', 'compliance_officer'],
  privacy: ['institution_admin', 'platform_admin', 'compliance_officer'],
  enrollmentAudits: ['institution_admin', 'platform_admin', 'compliance_officer'],
  sso: ['institution_admin', 'platform_admin'],
  lti: ['institution_admin', 'platform_admin'],
  branding: ['institution_admin', 'platform_admin'],
  quotas: ['institution_admin', 'platform_admin'],
  batchOperations: ['institution_admin', 'platform_admin'],
  passwordPolicy: ['institution_admin', 'platform_admin'],
  sessionPolicy: ['institution_admin', 'platform_admin'],
  notifications: ['institution_admin', 'platform_admin'],
  groups: ['platform_admin'],
  // Workflow authoring is server-gated to platform_admin / institution_admin /
  // head_of_training / qm (services.DEFAULT_AUTHORING_ROLES). Of those, the two
  // admins hold this console; a course_admin must not be offered a card the API
  // would refuse. The institution console must resolve identically for both
  // admin roles — scripts/check_admin_catalog.py enforces that.
  workflows: ['institution_admin', 'platform_admin'],
  // Course Map Dashboard reads /course-map/admin/ (TENANT_MANAGE):
  // institution_admin and platform_admin only — a course_admin, allowed
  // the `tools` module, must not be offered a card the API would refuse.
  courseMap: ['institution_admin', 'platform_admin'],
};

export function entryAllowed(key: string, module: string, roles?: readonly string[]): boolean {
  if (!moduleAllowed(module, roles)) return false;
  const allowed = ENTRY_PRIVILEGES[key];
  return !allowed || roles!.some((r) => allowed.includes(r));
}

// ── §3 Module catalog — reconciled against the real codebase ─────────

/**
 * The two consoles this catalog serves. They do NOT carry the same models:
 * the platform console renders SUPER_ADMIN_MODELS (users, groups, the auth
 * permission catalogue), the institution console renders the academic
 * catalog. An entry naming a model the console does not carry can never
 * resolve there.
 */
export type AdminVariant = 'institution' | 'platform';

export interface AdminEntry {
  key: string;
  label: string;
  /** Short "what this manages" line shown on the landing card. */
  hint: string;
  /** Consoles that offer this entry. Omitted means both. */
  variants?: AdminVariant[];
}

export interface AdminModule {
  key: string;
  module: string;
  group: string;
  /** Consoles that offer this module. Omitted means both. */
  variants?: AdminVariant[];
  entries: AdminEntry[];
}

/** True when the variant is in scope, or the scope is unset (= every console). */
function inVariant(scope: AdminVariant[] | undefined, variant: AdminVariant): boolean {
  return !scope || scope.includes(variant);
}

/**
 * Build the catalog for ONE console: the modules and entries that console
 * offers to the roles the user holds. Only modules with ≥1 permitted entry
 * render.
 *
 * The variant is load-bearing, not cosmetic. It is the only thing that keeps
 * the landing page from offering a card whose model that console does not
 * have — previously done by filtering the built catalog against the
 * resolvable keys at render time, which worked but left the catalog itself
 * describing a console that does not exist. `scripts/check_admin_catalog.py`
 * fails if a tag and the console's real model set ever disagree, so the two
 * cannot drift apart silently.
 */
export function buildModules(
  roles: readonly string[] | undefined,
  variant: AdminVariant,
): AdminModule[] {
  const all: AdminModule[] = [
    {
      key: 'users',
      module: 'users',
      group: 'Users & Access',
      entries: [
        { key: 'users', label: 'Users', hint: 'Create, edit, deactivate, and invite people' },
        { key: 'roles', label: 'Roles & Permissions', hint: 'System roles, custom roles, granular permissions, user assignment' },
        { key: 'privacy', label: 'Privacy Requests', hint: 'Review erasure and legal-hold requests' },
        { key: 'audit', label: 'Audit Logs', hint: 'Immutable event trail with verify and export' },
      ],
    },
    {
      key: 'courses',
      module: 'courses',
      group: 'Courses & Terms',
      // The course/term/reference/grading catalog is the institution console's:
      // the platform console carries SUPER_ADMIN_MODELS, which holds none of
      // these models.
      variants: ['institution'],
      entries: [
        { key: 'courses', label: 'Courses', hint: 'Course catalog definitions and metadata' },
        { key: 'offerings', label: 'Course Offerings', hint: 'Sections, terms, instructors, schedules' },
        { key: 'terms', label: 'Terms', hint: 'Academic terms and registration windows' },
        { key: 'modules', label: 'Course Modules', hint: 'Module structure across courses' },
      ],
    },
    {
      key: 'reference',
      module: 'reference',
      group: 'Institution & Structure',
      variants: ['institution'],
      entries: [
        { key: 'institutions', label: 'Institutions', hint: 'Institution records and settings' },
        { key: 'departments', label: 'Departments', hint: 'Departments within institutions' },
        { key: 'programs', label: 'Programs', hint: 'Programs of study and credit rules' },
        { key: 'sessions', label: 'Academic Sessions', hint: 'Sessions that group terms' },
      ],
    },
    {
      key: 'grading',
      module: 'grading',
      group: 'Grading',
      variants: ['institution'],
      entries: [
        { key: 'gradingScales', label: 'Grading Scales', hint: 'Letter, percentage, pass/fail and competence scales' },
        { key: 'gradePoints', label: 'Grade Points', hint: 'Point bands inside each scale' },
        { key: 'enrollments', label: 'Enrollments', hint: 'Membership and status records' },
        { key: 'gradeRecords', label: 'Grade Records', hint: 'Published grades and corrections' },
      ],
    },
    {
      key: 'integrations',
      module: 'integrations',
      group: 'Integrations',
      entries: [
        { key: 'sso', label: 'Authentication (SSO)', hint: 'SAML/OIDC provider configuration' },
        { key: 'lti', label: 'LTI Tool Providers', hint: 'LTI 1.3 tool registration and keys' },
      ],
    },
    {
      key: 'branding',
      module: 'branding',
      group: 'Branding',
      entries: [
        { key: 'branding', label: 'Branding', hint: 'Platform name, logo, theme color and login text' },
      ],
    },
    {
      key: 'ai',
      module: 'ai',
      group: 'AI Services',
      entries: [
        { key: 'aiProviders', label: 'AI Providers', hint: 'Vaulted provider keys and health checks' },
        { key: 'featureFlags', label: 'Feature Flags', hint: 'Capability flags with safe toggles' },
        // The ai app's Django-admin models (ai/admin.py). They are the
        // registry/ledger tables the default admin site serves, and every one
        // of them is reachable over /api/ai/* — so each entry resolves to a
        // real table rather than a dead end.
        { key: 'aiModels', label: 'AI Models', hint: 'Model registry: versions, deployment status, cost, latency' },
        { key: 'aiPrompts', label: 'Prompt Templates', hint: 'Versioned prompt registry with variable lists' },
        { key: 'aiEvaluations', label: 'AI Evaluations', hint: 'Every AI score with traceability metadata and overrides' },
        { key: 'aiFeatureFlags', label: 'AI Capability Flags', hint: 'Per-tenant / course / assessment capability gating' },
        { key: 'aiUsage', label: 'AI Usage & Cost', hint: 'Append-only token, latency, and spend ledger' },
        { key: 'aiModelCards', label: 'Model Cards', hint: 'Published cards: purpose, limitations, bias analysis, reviews' },
      ],
    },
    {
      key: 'tools',
      module: 'tools',
      group: 'Tools & Utilities',
      entries: [
        { key: 'announcements', label: 'Announcements', hint: 'Institution-wide announcements' },
        { key: 'batchOperations', label: 'Batch Operations', hint: 'Batch course creation, user deletion and enrolment' },
        {
          key: 'workflows',
          label: 'Workflows',
          hint: 'Versioned automations over platform events, with rules and run history',
        },
        {
          key: 'courseMap',
          label: 'Course Map Dashboard',
          hint: 'Module coverage across courses, per programme',
        },
        {
          key: 'enrollmentAudits',
          label: 'Enrollment Audits',
          hint: 'Historical enrollment changes',
          // EnrollmentAudit is an institution-console model; the platform
          // console has no table for it.
          variants: ['institution'],
        },
      ],
    },
    {
      key: 'system',
      module: 'system',
      group: 'System',
      entries: [
        { key: 'version', label: 'Version & Health', hint: 'Current release and service checks' },
        { key: 'passwordPolicy', label: 'Password & Lock Settings', hint: 'Complexity rules and lockout policy' },
        { key: 'sessionPolicy', label: 'Session Settings', hint: 'Timeout and concurrent-session policy' },
        { key: 'notifications', label: 'Notification Settings', hint: 'Global stream/email/push defaults' },
        { key: 'quotas', label: 'Upload & Storage Quotas', hint: 'Max upload size and per-course storage quota with usage' },
      ],
    },
  ];
  // Platform-console entries: Django groups and the auth permission catalogue
  // live on the platform console — without this module they had no landing
  // entry at all and the CRUD screens were unreachable. Scoped by the variant
  // TAG and by nothing else: no role test decides which tables exist, which is
  // what keeps a card and its table from disagreeing (see CONSOLE_MODELS).
  all.push({
    key: 'platform',
    module: 'platform',
    group: 'Platform',
    variants: ['platform'],
    entries: [
      { key: 'groups', label: 'Groups', hint: 'Role groups with granular permission assignment' },
      { key: 'permissions', label: 'Permissions', hint: 'Django auth permission catalogue (read-only)' },
    ],
  });
  return all
    .filter((m) => inVariant(m.variants, variant))
    .map((m) => ({
      ...m,
      entries: m.entries.filter(
        (e) => inVariant(e.variants, variant) && entryAllowed(e.key, m.module, roles),
      ),
    }))
    .filter((m) => m.entries.length > 0);
}

// ── Panels wired to real capabilities ─────────────────────────────────

export function buildPanels(
  roles: readonly string[] | undefined,
  disabledPlugins?: ReadonlySet<string>,
): AdminPanel[] {
  const panels: AdminPanel[] = [
    { key: 'privacy', label: 'Privacy Requests', group: 'Users & Access', render: () => <PrivacyRequestsPanel /> },
    { key: 'roles', label: 'Roles & Permissions', group: 'Users & Access', render: () => <RolesPanel /> },
    { key: 'audit', label: 'Audit Logs', group: 'Users & Access', render: () => <AuditTrailPanel /> },
    { key: 'sso', label: 'Authentication (SSO)', group: 'Integrations', render: () => <SsoSettings /> },
    { key: 'lti', label: 'LTI Tool Providers', group: 'Integrations', plugin: 'lti', render: () => <LtiToolsPanel /> },
    { key: 'branding', label: 'Branding', group: 'Branding', render: () => <BrandingPanel /> },
    { key: 'quotas', label: 'Upload & Storage Quotas', group: 'System', render: () => <QuotasPanel /> },
    { key: 'batchOperations', label: 'Batch Operations', group: 'Tools & Utilities', render: () => <BatchOperationsPanel /> },
    { key: 'featureFlags', label: 'Feature Flags', group: 'AI Services', render: () => <FeatureFlagsPanel /> },
    { key: 'aiProviders', label: 'AI Providers', group: 'AI Services', plugin: 'ai', render: () => <AiProvidersPanel /> },
    { key: 'systemSettings', label: 'System Settings (D3/D5)', group: 'System', render: () => <SystemSettings /> },
    { key: 'version', label: 'Version & Health', group: 'System', render: () => <HealthPanel /> },
    { key: 'passwordPolicy', label: 'Password & Lock Settings', group: 'System', render: () => <PasswordPolicyPanel /> },
    { key: 'sessionPolicy', label: 'Session Settings', group: 'System', render: () => <SessionSettingsPanel /> },
    { key: 'notifications', label: 'Notification Settings', group: 'System', render: () => <NotificationSettingsPanel /> },
    { key: 'announcements', label: 'Announcements', group: 'Tools & Utilities', render: () => <AnnouncementsAdminPanel /> },
    { key: 'workflows', label: 'Workflows', group: 'Tools & Utilities', plugin: 'workflow_engine', render: () => <WorkflowAuthoringPanel /> },
    { key: 'courseMap', label: 'Course Map Dashboard', group: 'Tools & Utilities', render: () => <AdminCourseMapPanel /> },
  ];
  const holds = (r: string) => (roles ?? []).includes(r);
  // An administrator in any of the Part VII senses gets every panel; the
  // narrower roles are filtered down to what their permission set supports.
  // `transcript_officer` replaces the retired `registrar`.
  const privileged = holds('platform_admin') || holds('institution_admin');
  const allowed = privileged
    ? panels
    : (() => {
        const limited = ['version'];
        if (holds('compliance_officer')) limited.push('audit');
        if (holds('ai_administrator')) limited.push('aiProviders', 'featureFlags');
        return panels.filter((p) => limited.includes(p.key));
      })();
  // A disabled plugin hides the panels it owns (ADR-004).
  return disabledPlugins?.size
    ? allowed.filter((p) => !p.plugin || !disabledPlugins.has(p.plugin))
    : allowed;
}

/**
 * The table set each console carries — the ONE place that decision lives.
 *
 * DECISION (recorded in docs/training/platform-administrator-guide.md
 * § "Which console owns which tables"): **the console owns the table set, the
 * role only filters within it.** `/admin` is the institution console and
 * carries the institution catalog; `/super-admin` is the platform console and
 * carries SUPER_ADMIN_MODELS. A `platform_admin` who opens `/admin` therefore
 * sees the institution catalog, and reaches Groups and Permissions on
 * `/super-admin`.
 *
 * Why the console and not the role:
 *  - A landing card names a model, so the thing that owns the table must be the
 *    thing that decides whether the card exists. Letting the role choose the
 *    model set is what produced the 13 platform orphans: the catalog offered
 *    institution cards on a console that carried no institution table.
 *  - `platform_admin` is the widest role in MODULE_PRIVILEGES/ENTRY_PRIVILEGES,
 *    so it is a legitimate viewer of the institution catalog — it is a superset
 *    of an institution admin's authority, not an alternative to it.
 *  - Under the Union Rule a person can hold `platform_admin` AND
 *    `institution_admin`. A role-keyed model set would hand them one console's
 *    tables and silently drop the other's, and both are surfaces they may use.
 *
 * scripts/check_admin_catalog.py asserts this: on the institution console a
 * `platform_admin` must resolve to exactly what an `institution_admin` resolves
 * to, and the two consoles must not carry each other's tables.
 */
export const CONSOLE_MODELS: Record<AdminVariant, ModelConfig[]> = {
  institution: INSTITUTION_ADMIN_MODELS,
  platform: SUPER_ADMIN_MODELS,
};

/**
 * Model configs shown for each role, filtered to the modules that role may
 * use ON THIS CONSOLE.
 */
export function buildModels(
  roles: readonly string[] | undefined,
  variant: AdminVariant,
): ModelConfig[] {
  // The console picks the model set, not the role (see CONSOLE_MODELS). The AI
  // registry/ledger models are appended for BOTH variants — they sit on the
  // default Django admin site rather than either console's own app — and
  // `buildModules` then decides which of them a role may see here.
  const base = [...CONSOLE_MODELS[variant], ...AI_ADMIN_MODELS];
  const byKey = new Map(base.map((m) => [m.key, m]));
  const modules = buildModules(roles, variant);
  const modelKeys = new Set<string>();
  for (const m of modules) {
    for (const e of m.entries) {
      if (byKey.has(e.key)) modelKeys.add(e.key);
    }
  }
  return base.filter((m) => modelKeys.has(m.key));
}

// ── §3.3 Contrast gate (UI_Design_Spec §4.5) ─────────────────────────

/** WCAG relative luminance for #rrggbb. */
function luminance(hex: string): number {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return 0;
  const n = parseInt(m[1], 16);
  const channels = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

/** Contrast ratio between two colors (1–21). */
export function contrastRatio(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  const lighter = Math.max(la, lb);
  const darker = Math.min(la, lb);
  return (lighter + 0.05) / (darker + 0.05);
}

export const CONTRAST_MINIMUM = 4.5;

/**
 * §3.3 — a brand color that fails the contrast gate against white text
 * cannot be saved; the failure names the failing pair (§4.6).
 */
export function contrastViolation(brandColor: string): string | null {
  const ratio = contrastRatio(brandColor || '#000000', '#ffffff');
  if (ratio < CONTRAST_MINIMUM) {
    return `Contrast gate failed: white text on ${brandColor || 'the chosen color'} is ${ratio.toFixed(2)}:1 (minimum ${CONTRAST_MINIMUM}:1). Choose a darker color or use a lighter text color.`;
  }
  return null;
}

// ── §2 Landing page — Administrator Tools ────────────────────────────

/**
 * Does this role have ANYTHING to use on this console?
 *
 * The shell asks this to decide between rendering and explaining itself
 * (§1 "omit, do not fake"), and scripts/check_admin_catalog.py asserts it for
 * every role that can reach the console. It counts all three surfaces the
 * shell can show — the catalog, the model tables and the custom panels —
 * because a role may hold one without the others: a `compliance_officer` is in
 * no MODULE_PRIVILEGES list, so the catalog is empty for them, while
 * `buildPanels` grants them Audit Logs and Version & Health. Testing the
 * catalog alone told them their role had no administrator privileges while
 * holding both panels, and hid the `/admin/audit` deep link with them (it
 * resolves to the Audit panel, not to a catalog entry).
 */
export function hasAdminSurface({
  modules,
  models,
  panels,
}: {
  modules: AdminModule[];
  models: ModelConfig[];
  panels: AdminPanel[];
}): boolean {
  return modules.length > 0 || models.length > 0 || panels.length > 0;
}

export function AdminLanding({
  modules,
  onOpen,
  orgName,
  title,
}: {
  modules: AdminModule[];
  onOpen: (key: string) => void;
  orgName: string;
  title?: string;
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return modules;
    return modules
      .map((m) => ({
        ...m,
        entries: m.entries.filter(
          (e) =>
            e.label.toLowerCase().includes(q) ||
            e.hint.toLowerCase().includes(q) ||
            m.group.toLowerCase().includes(q),
        ),
      }))
      .filter((m) => m.entries.length > 0);
  }, [modules, search]);

  const totalEntries = filtered.reduce((n, m) => n + m.entries.length, 0);

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">{title ?? t('admin.landingTitle', { defaultValue: 'Administrator Tools' })}</h1>
        <p className="text-sm text-neutral-500 mt-1">
          {t('admin.landingSubtitle', { defaultValue: 'Manage {{org}} — every action here is recorded in the audit log.', org: orgName })}
        </p>
      </div>

      <div className="mb-6 max-w-md">
        <label htmlFor="admin-tools-search" className="sr-only">
          {t('admin.searchLabel', { defaultValue: 'Search administrator tools' })}
        </label>
        <input
          id="admin-tools-search"
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={t('admin.searchPlaceholder', { defaultValue: 'Search tools (e.g. “password”, “flags”)…' })}
          className="input"
        />
      </div>

      {totalEntries === 0 ? (
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">
            {t('admin.noMatches', { defaultValue: 'No tools match “{{query}}”.', query: search })}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {filtered.map((m) => (
            <section
              key={m.key}
              className="bg-white border border-neutral-200 rounded-lg p-4"
              aria-labelledby={`admin-module-${m.key}`}
            >
              <h2 id={`admin-module-${m.key}`} className="text-xs font-semibold uppercase tracking-wider text-neutral-400 mb-2">
                {m.group}
              </h2>
              <ul className="divide-y divide-neutral-100">
                {m.entries.map((e) => (
                  <li key={e.key}>
                    <button
                      onClick={() => onOpen(e.key)}
                      className="w-full text-left py-2.5 group focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 rounded"
                    >
                      <span className="text-sm font-medium text-primary-700 group-hover:text-primary-800 group-hover:underline">
                        {e.label}
                      </span>
                      <span className="block text-xs text-neutral-500 mt-0.5">{e.hint}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Shell shared by InstitutionAdminPage and SuperAdminPage ─────────

export function AdminToolsPage({ variant, startKey }: { variant: 'institution' | 'platform'; startKey?: string }) {
  const { user } = useAuth();
  // On the platform console the caller is acting as platform_admin; in a
  // institution, every role they hold counts (Union Rule).
  const roles = useMemo(
    () =>
      variant === 'platform'
        ? ['platform_admin']
        : rolesOf(user),
    [variant, user],
  );
  // §1 "omit, do not fake": every entry here already resolves to a model
  // table or a panel on THIS console — the catalog is built per variant, so
  // there is no second pass to drop dead cards. A platform admin opening the
  // institution console therefore gets the institution catalog, and the
  // platform tables on the platform console; the console decides the model
  // set, the role decides which entries within it are permitted.
  const disabledPlugins = useDisabledPluginSlugs();
  const models = useMemo(() => buildModels(roles, variant), [roles, variant]);
  const panels = useMemo(() => buildPanels(roles, disabledPlugins), [roles, disabledPlugins]);
  const modules = useMemo(() => buildModules(roles, variant), [roles, variant]);
  const validStart = useMemo(
    () =>
      !!startKey &&
      (models.some((m) => m.key === startKey) || panels.some((p) => p.key === startKey))
        ? startKey!
        : undefined,
    [startKey, models, panels],
  );

  const [orgName, setOrgName] = useState('your institution');
  useQuery({
    queryKey: ['platform-info'],
    queryFn: async () => {
      const res = await apiClient.get('/platform-info/');
      setOrgName(res.data?.organization_name || 'your institution');
      return res.data;
    },
    staleTime: 5 * 60_000,
  });

  // §1 "omit, do not fake": a role with nothing at all to use on this console
  // gets the explanation instead of an empty shell — see hasAdminSurface for
  // why every one of the three surfaces counts, not just the catalog.
  if (!hasAdminSurface({ modules, models, panels })) {
    return (
      <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
        <h1 className="text-lg font-semibold text-neutral-900 mb-1">Administrator Tools</h1>
        <p className="text-sm text-neutral-500">
          Your role does not include administrator privileges.
        </p>
      </div>
    );
  }

  return (
    <AdminDashboard
      modules={modules}
      models={models}
      panels={panels}
      orgName={orgName}
      startKey={validStart}
      landingTitle={variant === 'platform' ? 'Platform Administration' : 'Administrator Tools'}
    />
  );
}
