/**
 * AdminDashboard — renders a sidebar of model groups and a GenericAdminTable
 * for the selected model. Used for both super admin and tenant admin.
 */
import { useState, useMemo, type ReactNode } from 'react';
import { GenericAdminTable } from './GenericAdminTable';
import type { ModelConfig } from './AdminConfig';

/** Non-CRUD panels (e.g. SSO settings) shown alongside the model tables. */
export interface AdminPanel {
  key: string;
  label: string;
  group: string;
  render: () => ReactNode;
}

interface Props {
  models: ModelConfig[];
  title: string;
  subtitle?: string;
  panels?: AdminPanel[];
}

export function AdminDashboard({ models, title, subtitle, panels = [] }: Props) {
  const [selectedKey, setSelectedKey] = useState(models[0]?.key || panels[0]?.key || '');

  const selectedPanel = useMemo(
    () => panels.find((p) => p.key === selectedKey),
    [panels, selectedKey],
  );

  const selected = useMemo(
    () => models.find((m) => m.key === selectedKey) || models[0],
    [models, selectedKey],
  );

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
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">{title}</h1>
        {subtitle && <p className="text-sm text-neutral-500 mt-1">{subtitle}</p>}
      </div>

      <div className="flex gap-6">
        {/* Sidebar — model list */}
        <nav className="w-56 flex-shrink-0">
          <div className="bg-white border border-neutral-200 rounded-lg p-3">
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
          ) : selected && (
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
          )}
        </div>
      </div>
    </div>
  );
}
