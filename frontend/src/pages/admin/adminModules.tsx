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
import apiClient from '@/api/client';
import { AdminDashboard, type AdminPanel } from './AdminDashboard';
import { SsoSettings } from './SsoSettings';
import { PrivacyRequestsPanel } from './PrivacyRequestsPanel';
import { AuditTrailPanel } from './AuditTrailPanel';
import { LtiToolsPanel } from './LtiToolsPanel';
import { FeatureFlagsPanel } from './FeatureFlagsPanel';
import { AiProvidersPanel } from './AiProvidersPanel';
import { BrandingPanel } from './BrandingPanel';
import { HealthPanel } from './HealthPanel';
import { PasswordPolicyPanel } from './PasswordPolicyPanel';
import { SessionSettingsPanel } from './SessionSettingsPanel';
import { NotificationSettingsPanel } from './NotificationSettingsPanel';
import { AnnouncementsAdminPanel } from './AnnouncementsAdminPanel';
import { TENANT_ADMIN_MODELS, SUPER_ADMIN_MODELS, type ModelConfig } from './AdminConfig';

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
  users: ['tenant_admin', 'platform_admin', 'user_admin'],
  courses: ['tenant_admin', 'platform_admin', 'course_admin', 'transcript_officer'],
  reference: ['tenant_admin', 'platform_admin', 'course_admin', 'transcript_officer'],
  grading: ['tenant_admin', 'platform_admin', 'transcript_officer'],
  integrations: ['tenant_admin', 'platform_admin'],
  branding: ['tenant_admin', 'platform_admin'],
  ai: ['tenant_admin', 'platform_admin', 'ai_administrator'],
  tools: ['tenant_admin', 'platform_admin', 'course_admin'],
  system: ['tenant_admin', 'platform_admin'],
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
  audit: ['tenant_admin', 'platform_admin', 'compliance_officer'],
  privacy: ['tenant_admin', 'platform_admin', 'compliance_officer'],
  enrollmentAudits: ['tenant_admin', 'platform_admin', 'compliance_officer'],
  sso: ['tenant_admin', 'platform_admin'],
  lti: ['tenant_admin', 'platform_admin'],
  branding: ['tenant_admin', 'platform_admin'],
  passwordPolicy: ['tenant_admin', 'platform_admin'],
  sessions: ['tenant_admin', 'platform_admin'],
  notifications: ['tenant_admin', 'platform_admin'],
};

export function entryAllowed(key: string, module: string, roles?: readonly string[]): boolean {
  if (!moduleAllowed(module, roles)) return false;
  const allowed = ENTRY_PRIVILEGES[key];
  return !allowed || roles!.some((r) => allowed.includes(r));
}

// ── §3 Module catalog — reconciled against the real codebase ─────────

export interface AdminEntry {
  key: string;
  label: string;
  /** Short "what this manages" line shown on the landing card. */
  hint: string;
}

export interface AdminModule {
  key: string;
  module: string;
  group: string;
  entries: AdminEntry[];
}

/**
 * Build the catalog for every role the user holds: only modules with ≥1
 * permitted entry render.
 */
export function buildModules(roles?: readonly string[]): AdminModule[] {
  const all: AdminModule[] = [
    {
      key: 'users',
      module: 'users',
      group: 'Users & Access',
      entries: [
        { key: 'users', label: 'Users', hint: 'Create, edit, deactivate, and invite people' },
        { key: 'privacy', label: 'Privacy Requests', hint: 'Review erasure and legal-hold requests' },
        { key: 'audit', label: 'Audit Logs', hint: 'Immutable event trail with verify and export' },
      ],
    },
    {
      key: 'courses',
      module: 'courses',
      group: 'Courses & Terms',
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
      entries: [
        { key: 'gradingScales', label: 'Grading Scales', hint: 'Letter, numeric, and pass/fail scales' },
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
      group: 'Tenants & Branding',
      entries: [
        { key: 'branding', label: 'Brands', hint: 'Theme colors with the WCAG contrast gate' },
      ],
    },
    {
      key: 'ai',
      module: 'ai',
      group: 'AI Services',
      entries: [
        { key: 'aiProviders', label: 'AI Providers', hint: 'Vaulted provider keys and health checks' },
        { key: 'featureFlags', label: 'Feature Flags', hint: 'Capability flags with safe toggles' },
      ],
    },
    {
      key: 'tools',
      module: 'tools',
      group: 'Tools & Utilities',
      entries: [
        { key: 'announcements', label: 'Announcements', hint: 'Institution-wide announcements' },
        { key: 'enrollmentAudits', label: 'Enrollment Audits', hint: 'Historical enrollment changes' },
      ],
    },
    {
      key: 'system',
      module: 'system',
      group: 'System',
      entries: [
        { key: 'version', label: 'Version & Health', hint: 'Current release and service checks' },
        { key: 'passwordPolicy', label: 'Password & Lock Settings', hint: 'Complexity rules and lockout policy' },
        { key: 'sessions', label: 'Session Settings', hint: 'Timeout and concurrent-session policy' },
        { key: 'notifications', label: 'Notification Settings', hint: 'Global stream/email/push defaults' },
      ],
    },
  ];
  return all
    .map((m) => ({ ...m, entries: m.entries.filter((e) => entryAllowed(e.key, m.module, roles)) }))
    .filter((m) => m.entries.length > 0);
}

// ── Panels wired to real capabilities ─────────────────────────────────

export function buildPanels(roles: readonly string[] | undefined): AdminPanel[] {
  const panels: AdminPanel[] = [
    { key: 'privacy', label: 'Privacy Requests', group: 'Users & Access', render: () => <PrivacyRequestsPanel /> },
    { key: 'audit', label: 'Audit Logs', group: 'Users & Access', render: () => <AuditTrailPanel /> },
    { key: 'sso', label: 'Authentication (SSO)', group: 'Integrations', render: () => <SsoSettings /> },
    { key: 'lti', label: 'LTI Tool Providers', group: 'Integrations', render: () => <LtiToolsPanel /> },
    { key: 'branding', label: 'Brands', group: 'Tenants & Branding', render: () => <BrandingPanel /> },
    { key: 'featureFlags', label: 'Feature Flags', group: 'AI Services', render: () => <FeatureFlagsPanel /> },
    { key: 'aiProviders', label: 'AI Providers', group: 'AI Services', render: () => <AiProvidersPanel /> },
    { key: 'version', label: 'Version & Health', group: 'System', render: () => <HealthPanel /> },
    { key: 'passwordPolicy', label: 'Password & Lock Settings', group: 'System', render: () => <PasswordPolicyPanel /> },
    { key: 'sessions', label: 'Session Settings', group: 'System', render: () => <SessionSettingsPanel /> },
    { key: 'notifications', label: 'Notification Settings', group: 'System', render: () => <NotificationSettingsPanel /> },
    { key: 'announcements', label: 'Announcements', group: 'Tools & Utilities', render: () => <AnnouncementsAdminPanel /> },
  ];
  const holds = (r: string) => (roles ?? []).includes(r);
  // An administrator in any of the Part VII senses gets every panel; the
  // narrower roles are filtered down to what their permission set supports.
  // `transcript_officer` replaces the retired `registrar`.
  const privileged = holds('platform_admin') || holds('tenant_admin');
  if (privileged) return panels;
  const limited = ['version'];
  if (holds('compliance_officer')) limited.push('audit');
  if (holds('ai_administrator')) limited.push('aiProviders', 'featureFlags');
  return panels.filter((p) => limited.includes(p.key));
}

/** Model configs shown for each role, filtered to permitted modules. */
export function buildModels(roles: readonly string[] | undefined): ModelConfig[] {
  // Platform admin wins if held alongside a tenant role — the union again.
  const base = (roles ?? []).includes('platform_admin')
    ? SUPER_ADMIN_MODELS
    : TENANT_ADMIN_MODELS;
  const byKey = new Map(base.map((m) => [m.key, m]));
  const modules = buildModules(roles);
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

export function AdminLanding({
  modules,
  onOpen,
  tenantName,
  title,
}: {
  modules: AdminModule[];
  onOpen: (key: string) => void;
  tenantName: string;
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
          {t('admin.landingSubtitle', { defaultValue: 'Manage {{tenant}} — every action here is recorded in the audit log.', tenant: tenantName })}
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

// ── Shell shared by TenantAdminPage and SuperAdminPage ───────────────

export function AdminToolsPage({ variant, startKey }: { variant: 'tenant' | 'platform'; startKey?: string }) {
  const { user } = useAuth();
  // On the platform console the caller is acting as platform_admin; in a
  // tenant, every role they hold counts (Union Rule).
  const roles = useMemo(
    () =>
      variant === 'platform'
        ? ['platform_admin']
        : rolesOf(user),
    [variant, user],
  );
  const models = useMemo(() => buildModels(roles), [roles]);
  const panels = useMemo(() => buildPanels(roles), [roles]);
  const modules = useMemo(() => buildModules(roles), [roles]);
  const validStart = useMemo(
    () =>
      !!startKey &&
      (models.some((m) => m.key === startKey) || panels.some((p) => p.key === startKey))
        ? startKey!
        : undefined,
    [startKey, models, panels],
  );

  const [tenantName, setTenantName] = useState('your institution');
  useQuery({
    queryKey: ['tenant-info'],
    queryFn: async () => {
      const res = await apiClient.get('/tenant-info/');
      setTenantName(res.data?.organization_name || 'your institution');
      return res.data;
    },
    staleTime: 5 * 60_000,
  });

  if (!modules.length) {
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
      tenantName={tenantName}
      startKey={validStart}
      landingTitle={variant === 'platform' ? 'Platform Administration' : 'Administrator Tools'}
    />
  );
}
