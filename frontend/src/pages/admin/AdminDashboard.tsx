/**
 * AdminDashboard — ADMIN-TAB-UI-SPEC shell.
 *
 * §2  Landing page is a grid of module cards; a search field filters entries
 *     across all modules as the admin types. Selecting an entry opens the
 *     working management page (§4.1 — no dead ends).
 * §1  The shell is only reachable for privileged roles; each entry rendered
 *     here was already filtered by the privilege map in adminModules.
 */
import { useState, useMemo, type ReactNode } from 'react';
import { GenericAdminTable } from './GenericAdminTable';
import { AdminLanding } from './adminModules';
import type { ModelConfig } from './AdminConfig';
import type { AdminModule } from './adminModules';

/** Non-CRUD panels (e.g. SSO settings) shown alongside the model tables. */
export interface AdminPanel {
  key: string;
  label: string;
  group: string;
  /** Plugin that owns this panel (ADR-004); hidden when the plugin is off. */
  plugin?: string;
  render: () => ReactNode;
}

interface Props {
  models: ModelConfig[];
  panels?: AdminPanel[];
  /** Module catalog driving the landing page (ADMIN-TAB-UI-SPEC §2). */
  modules?: AdminModule[];
  /** Landing-page heading override (platform variant). */
  landingTitle?: string;
  orgName?: string;
  /** Entry preselected on mount (deep links, e.g. /admin/audit). */
  startKey?: string;
}

export function AdminDashboard({ models, panels = [], modules, landingTitle, orgName = 'your institution', startKey }: Props) {
  const [selectedKey, setSelectedKey] = useState<string | null>(startKey ?? null);

  const selectedPanel = useMemo(
    () => panels.find((p) => p.key === selectedKey),
    [panels, selectedKey],
  );

  const selected = useMemo(
    () => models.find((m) => m.key === selectedKey),
    [models, selectedKey],
  );

  const hasLanding = !!modules && modules.length > 0;

  // Group models by group label (custom panels appended to their group)
  const groups = useMemo(() => {
    const map = new Map<string, { key: string; label: string; readOnly?: boolean; panel?: AdminPanel }[]>();
    for (const m of models) {
      const arr = map.get(m.group) || [];
      arr.push({ key: m.key, label: m.labelPlural, readOnly: m.readOnly });
      map.set(m.group, arr);
    }
    for (const p of panels) {
      const arr = map.get(p.group) || [];
      arr.push({ key: p.key, label: p.label, panel: p });
      map.set(p.group, arr);
    }
    return Array.from(map.entries());
  }, [models, panels]);

  return (
    <div>
      {selectedKey === null && hasLanding ? (
        <AdminLanding
          modules={modules!}
          onOpen={setSelectedKey}
          orgName={orgName}
          title={landingTitle}
        />
      ) : (
        <div className="flex gap-6">
          {/* Sidebar — module list (a "Administrator Tools" button returns
              to the §2 landing page, so navigation is never a dead end). */}
          <nav className="w-56 flex-shrink-0" aria-label="Administrator modules">
            <div className="bg-white border border-neutral-200 rounded-lg p-3">
              {hasLanding && (
                <button
                  onClick={() => setSelectedKey(null)}
                  className={`w-full text-left px-3 py-2 mb-2 text-sm rounded-md transition-colors ${
                    selectedKey === null
                      ? 'bg-primary-50 text-primary-700 font-medium'
                      : 'text-neutral-700 hover:bg-neutral-50'
                  }`}
                >
                  ← Administrator Tools
                </button>
              )}
              {groups.map(([group, groupModels]) => (
                <div key={group} className="mb-3 last:mb-0">
                  <div className="px-2 py-1 text-xs font-semibold text-neutral-500 uppercase tracking-wider">
                    {group}
                  </div>
                  {groupModels.map((m) => (
                    <button
                      key={m.key}
                      onClick={() => setSelectedKey(m.key)}
                      className={`w-full text-left px-3 py-2 text-sm rounded-md transition-colors ${
                        selectedKey === m.key
                          ? 'bg-primary-50 text-primary-700 font-medium'
                          : 'text-neutral-700 hover:bg-neutral-50'
                      }`}
                    >
                      {m.label}
                      {m.readOnly && <span className="ml-1 text-xs text-neutral-500">👁</span>}
                    </button>
                  ))}
                </div>
              ))}
            </div>
          </nav>

          {/* Main content — table or custom panel */}
          <div className="flex-1 min-w-0">
            {selectedPanel ? (
              <div>
                <h2 className="text-lg font-semibold text-neutral-900 mb-4">{selectedPanel.label}</h2>
                {selectedPanel.render()}
              </div>
            ) : selected ? (
              <div>
                <h2 className="text-lg font-semibold text-neutral-900 mb-4">
                  {selected.labelPlural}
                  {selected.readOnly && (
                    <span className="ml-2 text-xs font-normal text-neutral-500 bg-neutral-100 px-2 py-0.5 rounded">
                      Read-only
                    </span>
                  )}
                </h2>
                <GenericAdminTable config={selected} />
              </div>
            ) : (
              <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
                <h1 className="text-lg font-semibold text-neutral-900 mb-1">
                  {landingTitle ?? 'Administrator Tools'}
                </h1>
                <p className="text-sm text-neutral-500">
                  Select a tool from the list to manage it.
                </p>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
