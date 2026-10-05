/**
 * AdminEntryPage — opens one ADMIN-TAB-UI-SPEC entry directly (deep link).
 *
 * Renders the full admin shell preselected on the entry. Unknown keys show a
 * friendly error above the landing page (§4.1 — never a raw exception).
 */
import { useParams } from 'react-router-dom';
import { AdminToolsPage } from './adminModules';

const VALID_KEYS = new Set([
  'users', 'privacy', 'audit', 'courses', 'offerings', 'terms', 'modules',
  'institutions', 'departments', 'programs', 'sessions', 'gradingScales',
  'gradePoints', 'enrollments', 'gradeRecords', 'sso', 'lti', 'branding',
  'featureFlags', 'aiProviders', 'announcements', 'enrollmentAudits',
  'version', 'passwordPolicy', 'sessions', 'notifications',
]);

export function AdminEntryPage({ variant }: { variant: 'tenant' | 'platform' }) {
  const { entry } = useParams<{ entry: string }>();
  const key = entry ?? '';
  if (!VALID_KEYS.has(key)) {
    return (
      <div>
        <p className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2 mb-4" role="alert">
          Unknown administrator tool: “{key}”.
        </p>
        <AdminToolsPage variant={variant} />
      </div>
    );
  }
  return <AdminToolsPage variant={variant} startKey={key} />;
}
