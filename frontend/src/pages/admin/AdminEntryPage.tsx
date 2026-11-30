/**
 * AdminEntryPage — opens one ADMIN-TAB-UI-SPEC entry directly (deep link).
 *
 * Renders the full admin shell preselected on the entry. Unknown keys show a
 * friendly error above the landing page (§4.1 — never a raw exception).
 */
import { useParams } from 'react-router-dom';
import { ADMIN_ROLES } from '@/hooks/useRoles';
import { buildModules, AdminToolsPage } from './adminModules';

/**
 * Every entry this console can deep-link to: the institution catalog as seen
 * by the widest admin role set. Derived rather than hand-listed — the previous
 * hand-list drifted twice (it never gained the AI section, and it kept
 * platform-only keys such as `groups` that this console has no table for,
 * so those URLs landed on a shell with nothing selected).
 */
const VALID_KEYS = new Set(
  buildModules(ADMIN_ROLES, 'institution').flatMap((m) => m.entries.map((e) => e.key)),
);

export function AdminEntryPage({ variant }: { variant: 'institution' | 'platform' }) {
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
