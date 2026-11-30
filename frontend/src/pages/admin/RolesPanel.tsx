/**
 * RolesPanel — Roles & Permissions (ADMIN-TAB-UI-SPEC panel).
 *
 * One admin surface for the RBAC stack:
 *  - System Roles: the code-defined catalogue (core_platform.rbac
 *    ROLE_PERMISSIONS) with the granular permissions each built-in role
 *    holds. Read-only — an institution cannot widen a built-in role.
 *  - Custom Roles: institution-defined roles (TG-6.4) backed by the granular
 *    permission catalogue, with full CRUD and user assignment.
 *
 * Backend: /api/admin/roles/ (CRUD, permissions, assign, members, catalogue).
 * Every mutation is audit-logged server-side.
 */
import { useMemo, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { unpackList } from '@/api/pagination';

const ROLES_URL = '/admin/roles/';

interface PermissionItem {
  value: string;
  label: string;
}
interface PermissionGroup {
  app: string;
  label: string;
  permissions: PermissionItem[];
}
interface SystemRole {
  slug: string;
  name: string;
  description: string;
  permissions: string[];
}
export interface CustomRole {
  id: number;
  name: string;
  description: string;
  base_role: string;
  is_active: boolean;
  permissions: string[];
  user_count: number;
  created_by_name?: string | null;
}
interface RoleMember {
  id: number;
  email: string;
  name: string;
  primary_role: string;
}

interface Catalogue {
  system_roles: SystemRole[];
  permissions: PermissionGroup[];
}

type Tab = 'system' | 'custom';

export function RolesPanel() {
  const [tab, setTab] = useState<Tab>('system');
  const [editing, setEditing] = useState<CustomRole | 'new' | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['rbac-catalogue'],
    queryFn: async () => (await apiClient.get(`${ROLES_URL}catalogue/`)).data as Catalogue,
  });

  const tabs: { key: Tab; label: string }[] = [
    { key: 'system', label: 'System Roles' },
    { key: 'custom', label: 'Custom Roles' },
  ];

  return (
    <div>
      <div className="flex gap-0 border-b border-neutral-200 mb-6" role="tablist" aria-label="Roles sections">
        {tabs.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => setTab(t.key)}
            className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ${
              tab === t.key
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-500 hover:text-neutral-800'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading roles…</p>
      ) : tab === 'system' ? (
        <SystemRolesTab catalogue={data} />
      ) : (
        <CustomRolesTab
          catalogue={data}
          editing={editing}
          setEditing={setEditing}
        />
      )}
    </div>
  );
}

// ── System Roles (read-only) ──────────────────────────────────────────

function SystemRolesTab({ catalogue }: { catalogue?: Catalogue }) {
  const [openRole, setOpenRole] = useState<string | null>(null);

  if (!catalogue) return <p className="text-sm text-neutral-500">Loading roles…</p>;

  return (
    <div className="max-w-4xl">
      <p className="text-sm text-neutral-500 mb-4">
        Built-in roles are defined in code and cannot be edited. To grant extra
        permissions beyond a system role, create a custom role and assign it
        alongside — users holding several roles get the union of their privileges.
      </p>
      <ul className="bg-white border border-neutral-200 rounded-lg divide-y divide-neutral-100">
        {catalogue.system_roles.map((r) => {
          const open = openRole === r.slug;
          return (
            <li key={r.slug}>
              <button
                onClick={() => setOpenRole(open ? null : r.slug)}
                aria-expanded={open}
                className="w-full text-left px-4 py-3 hover:bg-neutral-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
              >
                <span className="flex items-center justify-between gap-4">
                  <span className="min-w-0">
                    <span className="text-sm font-medium text-neutral-900">{r.name}</span>
                    <span className="block text-xs text-neutral-500 mt-0.5">
                      {r.description || r.slug.replace(/_/g, ' ')}
                    </span>
                  </span>
                  <span className="shrink-0 text-xs text-neutral-400">
                    {r.permissions.length} permission{r.permissions.length === 1 ? '' : 's'} {open ? '▲' : '▼'}
                  </span>
                </span>
              </button>
              {open && (
                <div className="px-4 pb-4">
                  <PermissionChips values={r.permissions} catalogue={catalogue} />
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Renders dotted permission values as their friendly labels, grouped by app. */
export function PermissionChips({ values, catalogue }: { values: string[]; catalogue?: Catalogue }) {
  const labels = useMemo(() => {
    const map = new Map<string, { label: string; group: string }>();
    for (const g of catalogue?.permissions ?? []) {
      for (const p of g.permissions) map.set(p.value, { label: p.label, group: g.label });
    }
    return map;
  }, [catalogue]);

  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Permissions">
      {values.map((v) => (
        <li
          key={v}
          title={v}
          className="text-xs bg-neutral-100 border border-neutral-200 text-neutral-700 rounded px-2 py-0.5"
        >
          {labels.get(v)?.label ?? v}
        </li>
      ))}
    </ul>
  );
}

// ── Custom Roles (CRUD + assignment) ─────────────────────────────────

function CustomRolesTab({
  catalogue,
  editing,
  setEditing,
}: {
  catalogue?: Catalogue;
  editing: CustomRole | 'new' | null;
  setEditing: (v: CustomRole | 'new' | null) => void;
}) {
  const queryClient = useQueryClient();
  const [error, setError] = useState('');
  const [membersFor, setMembersFor] = useState<CustomRole | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['admin-custom-roles'],
    queryFn: async () => (await apiClient.get(ROLES_URL, { params: { page_size: 200 } })).data,
  });

  const remove = useMutation({
    mutationFn: (role: CustomRole) => apiClient.delete(`${ROLES_URL}${role.id}/`),
    onSuccess: () => {
      setError('');
      queryClient.invalidateQueries({ queryKey: ['admin-custom-roles'] });
    },
    onError: () => setError('The role could not be deleted. Refresh and try again.'),
  });

  const roles = unpackList<CustomRole>(data);

  return (
    <div className="max-w-4xl">
      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}

      <div className="flex items-center justify-between mb-4">
        <p className="text-sm text-neutral-500">
          Custom roles are defined by your institution and take effect immediately through the permission engine.
        </p>
        <button
          onClick={() => setEditing('new')}
          className="btn-primary shrink-0 ml-4"
        >
          + New Role
        </button>
      </div>

      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading custom roles…</p>
      ) : roles.length === 0 ? (
        <div className="p-6 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">No custom roles yet. Create one to grant a tailored permission set.</p>
        </div>
      ) : (
        <ul className="bg-white border border-neutral-200 rounded-lg divide-y divide-neutral-100">
          {roles.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-4 px-4 py-3">
              <div className="min-w-0">
                <p className="text-sm font-medium text-neutral-900">
                  {r.name}
                  {!r.is_active && (
                    <span className="ml-2 text-xs text-neutral-500 bg-neutral-100 px-1.5 py-0.5 rounded">Inactive</span>
                  )}
                  {r.base_role && (
                    <span className="ml-2 text-xs text-neutral-500">base: {r.base_role.replace(/_/g, ' ')}</span>
                  )}
                </p>
                <p className="text-xs text-neutral-500 mt-0.5">
                  {r.permissions.length} permission{r.permissions.length === 1 ? '' : 's'} · {r.user_count} user{r.user_count === 1 ? '' : 's'}
                  {r.description ? ` — ${r.description}` : ''}
                </p>
              </div>
              <div className="flex gap-2 shrink-0">
                <button onClick={() => setMembersFor(r)} className="btn-secondary text-sm">Members</button>
                <button onClick={() => setEditing(r)} className="btn-secondary text-sm">Edit</button>
                <button
                  onClick={() => {
                    if (window.confirm(`Delete role “${r.name}”? Users holding it lose its permissions immediately.`)) {
                      remove.mutate(r);
                    }
                  }}
                  className="btn-danger text-sm"
                >
                  Delete
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {editing && (
        <CustomRoleEditor
          catalogue={catalogue}
          role={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
        />
      )}

      {membersFor && <MembersDialog role={membersFor} onClose={() => setMembersFor(null)} />}
    </div>
  );
}

// ── Custom role editor (create / edit + permission picker) ───────────

function CustomRoleEditor({
  catalogue,
  role,
  onClose,
}: {
  catalogue?: Catalogue;
  role: CustomRole | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(role?.name ?? '');
  const [description, setDescription] = useState(role?.description ?? '');
  const [baseRole, setBaseRole] = useState(role?.base_role ?? '');
  const [selected, setSelected] = useState<Set<string>>(new Set(role?.permissions ?? []));
  const [error, setError] = useState('');

  const save = useMutation({
    mutationFn: async () => {
      const payload = { name, description, base_role: baseRole };
      const res = role
        ? await apiClient.patch(`${ROLES_URL}${role.id}/`, payload)
        : await apiClient.post(ROLES_URL, payload);
      const id = role?.id ?? res.data.id;
      // The permission set is replaced wholesale via its own endpoint.
      await apiClient.post(`${ROLES_URL}${id}/permissions/`, {
        permissions: Array.from(selected),
      });
      return id;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-custom-roles'] });
      onClose();
    },
    onError: (e) => {
      const resp = (e as { response?: { data?: Record<string, unknown> } }).response?.data;
      setError(detailFrom(resp) ?? 'The role could not be saved. Check the values and try again.');
    },
  });

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-start justify-center overflow-y-auto" role="dialog" aria-modal="true" aria-label={role ? `Edit role ${role.name}` : 'Create custom role'}>
      <div className="bg-white rounded-lg border border-neutral-200 shadow-lg w-full max-w-2xl my-10">
        <h3 className="text-lg font-semibold text-neutral-900 px-6 pt-5">
          {role ? `Edit role — ${role.name}` : 'Create custom role'}
        </h3>
        <div className="px-6 pb-6 max-h-[70vh] overflow-y-auto">
          {error && (
            <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
          )}
          <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="role-name">Name</label>
          <input id="role-name" className="input mb-4" value={name}
            onChange={(e) => setName(e.target.value)} placeholder="e.g. Registrar Assistant" />
          <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="role-desc">Description</label>
          <input id="role-desc" className="input mb-3" value={description}
            onChange={(e) => setDescription(e.target.value)} placeholder="What this role is for" />
          <label className="block text-sm font-medium text-neutral-700 mb-1" htmlFor="role-base">Base role (defaults)</label>
          <select id="role-base" className="input mb-4" value={baseRole}
            onChange={(e) => setBaseRole(e.target.value)}>
            <option value="">— none —</option>
            {(catalogue?.system_roles ?? []).map((r) => (
              <option key={r.slug} value={r.slug}>{r.name}</option>
            ))}
          </select>
          <p className="text-sm font-medium text-neutral-700 mb-2">Permissions</p>
          <PermissionPicker
            groups={catalogue?.permissions ?? []}
            selected={selected}
            onToggle={(value, on) => {
              const next = new Set(selected);
              if (on) next.add(value); else next.delete(value);
              setSelected(next);
            }}
          />
        </div>
        <div className="flex justify-end gap-2 px-6 py-4 border-t border-neutral-100">
          <button onClick={onClose} className="btn-secondary">Cancel</button>
          <button onClick={() => save.mutate()} disabled={save.isPending} className="btn-primary">
            {save.isPending ? 'Saving…' : 'Save Role'}
          </button>
        </div>
      </div>
    </div>
  );
}

function detailFrom(resp?: Record<string, unknown>): string | null {
  if (!resp) return null;
  if (typeof resp.detail === 'string') return resp.detail;
  for (const key of ['name', 'base_role', 'permissions']) {
    const v = resp[key];
    if (Array.isArray(v) && typeof v[0] === 'string') return v[0];
  }
  return null;
}

// ── Permission picker (granular, grouped by app) ──────────────────────

function PermissionPicker({
  groups,
  selected,
  onToggle,
}: {
  groups: PermissionGroup[];
  selected: Set<string>;
  onToggle: (value: string, on: boolean) => void;
}) {
  return (
    <div className="space-y-4">
      {groups.map((g) => (
        <fieldset key={g.app} className="border border-neutral-200 rounded-md p-3">
          <legend className="text-xs font-semibold uppercase tracking-wider text-neutral-500 px-1">{g.label}</legend>
          <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1.5">
            {g.permissions.map((p) => (
              <li key={p.value}>
                <label className="flex items-start gap-2 text-sm text-neutral-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selected.has(p.value)}
                    onChange={(e) => onToggle(p.value, e.target.checked)}
                    className="mt-0.5 accent-primary-600"
                  />
                  <span title={p.value}>{p.label}</span>
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
      ))}
    </div>
  );
}

// ── Role members: search, grant, revoke ───────────────────────────────

function MembersDialog({ role, onClose }: { role: CustomRole; onClose: () => void }) {
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<{ id: number; email: string; name: string; role: string }[]>([]);

  const members = useQuery({
    queryKey: ['role-members', role.id],
    queryFn: async () => (await apiClient.get(`${ROLES_URL}${role.id}/members/`)).data as { members: RoleMember[] },
  });

  const changeMembership = async (action: 'assign' | 'unassign', userIds: number[]) => {
    try {
      setError('');
      await apiClient.post(`${ROLES_URL}${role.id}/${action}/`, { user_ids: userIds });
      members.refetch();
    } catch {
      setError('The change could not be applied. Refresh and try again.');
    }
  };

  const search = async () => {
    if (!query.trim()) { setResults([]); return; }
    try {
      const res = await apiClient.get('/users/search/', { params: { q: query.trim() } });
      setResults(res.data ?? []);
    } catch {
      setResults([]);
    }
  };

  const membersList = members.data?.members ?? [];

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-start justify-center overflow-y-auto" role="dialog" aria-modal="true" aria-label={`Members of ${role.name}`}>
      <div className="bg-white rounded-lg border border-neutral-200 shadow-lg w-full max-w-lg my-10">
        <h3 className="text-lg font-semibold text-neutral-900 px-6 pt-5">Members — {role.name}</h3>
        <div className="px-6 pb-4 max-h-[60vh] overflow-y-auto">
          {error && <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>}

          <div className="flex gap-2 mb-4">
            <input
              type="search"
              className="input"
              placeholder="Search users by name or email…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); search(); } }}
              aria-label="Search users to assign"
            />
            <button onClick={search} className="btn-secondary shrink-0">Search</button>
          </div>

          {results.length > 0 && (
            <ul className="mb-4 border border-neutral-200 rounded-md divide-y divide-neutral-100">
              {results.map((u) => (
                <li key={u.id} className="flex items-center justify-between px-3 py-2 gap-3">
                  <span className="min-w-0 text-sm truncate">
                    {u.name || u.email} <span className="text-xs text-neutral-400">({u.role})</span>
                  </span>
                  <button
                    className="btn-primary text-xs shrink-0"
                    onClick={() => changeMembership('assign', [u.id])}
                  >
                    Assign
                  </button>
                </li>
              ))}
            </ul>
          )}

          <p className="text-xs font-semibold uppercase tracking-wider text-neutral-400 mb-2">
            Members ({membersList.length})
          </p>
          {members.isLoading ? (
            <p className="text-sm text-neutral-500">Loading members…</p>
          ) : membersList.length === 0 ? (
            <p className="text-sm text-neutral-500">No users hold this role yet.</p>
          ) : (
            <ul className="bg-white border border-neutral-200 rounded-md divide-y divide-neutral-100">
              {membersList.map((m) => (
                <li key={m.id} className="flex items-center justify-between gap-4 px-3 py-2">
                  <div className="min-w-0">
                    <p className="text-sm text-neutral-900 truncate">{m.name}</p>
                    <p className="text-xs text-neutral-500 truncate">{m.email} · primary: {m.primary_role}</p>
                  </div>
                  <button
                    className="btn-danger text-sm shrink-0"
                    onClick={() => changeMembership('unassign', [m.id])}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="flex justify-end px-6 py-4 border-t border-neutral-100">
          <button onClick={onClose} className="btn-secondary">Close</button>
        </div>
      </div>
    </div>
  );
}
