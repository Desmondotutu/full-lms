/**
 * FeatureFlagsPanel — ADMIN-TAB-UI-SPEC §3.9 Logs & Feature Flags (core).
 *
 * Full CRUD over /api/feature-flags/ (Sprint 1 dark-deploy engine): create
 * scoped capability flags, edit rollout/roles/scope, toggle, and delete.
 * Every mutation is audit-logged by the backend viewset.
 */
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { apiErrorMessage } from '@/lib/apiError';
import { unpackList } from '@/api/pagination';
import { Modal } from '@/components/Modal';

interface FeatureFlag {
  id: number;
  key: string;
  scope: string;
  scope_id: number | null;
  enabled: boolean;
  rollout_percentage: number;
  roles: string[];
  description?: string;
  updated_at?: string;
}

const SCOPE_OPTIONS: [string, string][] = [
  ['global', 'Global (all institutions)'],
  ['tenant', 'Institution'],
  ['institution', 'Institution'],
];

// Mirrors CustomUser.ROLE_CHOICES (see AdminConfig ROLE_OPTIONS).
const ROLE_OPTIONS: [string, string][] = [
  ['platform_admin', 'System Administrator'],
  ['institution_admin', 'Institution Administrator'],
  ['compliance_officer', 'Compliance Officer'],
  ['ai_administrator', 'AI Administrator'],
  ['transcript_officer', 'Transcript Officer'],
  ['training_coordinator', 'Training Coordinator'],
  ['course_admin', 'Course Admin'],
  ['user_admin', 'User Admin'],
  ['chief_flight_instructor', 'Chief Flight Instructor'],
  ['examiner', 'Examiner'],
  ['instructor', 'Instructor'],
  ['student', 'Student'],
  ['guest', 'Guest'],
];

const KEY_PATTERN = /^[a-z0-9]+([._-][a-z0-9]+)*$/;

function apiErrorDetail(err: any, fallback: string): string {
  return apiErrorMessage(err, fallback);
}

export function FeatureFlagsPanel() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [error, setError] = useState('');
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<FeatureFlag | null>(null);
  const [deleting, setDeleting] = useState<FeatureFlag | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['admin-feature-flags'],
    queryFn: async () => {
      const res = await apiClient.get('/feature-flags/', { params: { page_size: 100 } });
      return res.data;
    },
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['admin-feature-flags'] });

  const toggle = useMutation({
    mutationFn: (flag: FeatureFlag) =>
      apiClient.patch(`/feature-flags/${flag.id}/`, { enabled: !flag.enabled }),
    onSuccess: () => { setError(''); invalidate(); },
    onError: () => setError('The flag could not be changed. Refresh and try again.'),
  });

  const remove = useMutation({
    mutationFn: (flag: FeatureFlag) => apiClient.delete(`/feature-flags/${flag.id}/`),
    onSuccess: () => { setError(''); setDeleting(null); invalidate(); },
    onError: (err) => setError(apiErrorDetail(err, 'The flag could not be removed.')),
  });

  const flags = (unpackList<FeatureFlag>(data) ?? []).filter((f) =>
    !search.trim() ? true : f.key.toLowerCase().includes(search.trim().toLowerCase()),
  );

  return (
    <div className="max-w-3xl">
      <div className="flex items-center gap-3 mb-4 flex-wrap">
        <label htmlFor="flag-search" className="sr-only">Search flags</label>
        <input
          id="flag-search"
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search by flag key…"
          className="input max-w-xs"
        />
        <span className="text-xs text-neutral-400">{flags.length} flag{flags.length === 1 ? '' : 's'}</span>
        <button
          onClick={() => setCreating(true)}
          className="ml-auto px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors"
        >
          + New Flag
        </button>
      </div>

      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}

      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading flags…</p>
      ) : flags.length === 0 ? (
        <div className="p-6 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">
            No feature flags configured. Use “New Flag” to dark-deploy a capability
            behind a toggle, or create one scoped to roles, an institution, or a rollout percentage.
          </p>
        </div>
      ) : (
        <ul className="bg-white border border-neutral-200 rounded-lg divide-y divide-neutral-100">
          {flags.map((f) => (
            <li key={f.id} className="flex items-center justify-between px-4 py-3 gap-4">
              <div className="min-w-0">
                <p className="text-sm font-mono font-medium text-neutral-900 truncate">{f.key}</p>
                {f.description && <p className="text-xs text-neutral-500 truncate">{f.description}</p>}
                <p className="text-xs text-neutral-400 truncate">
                  {f.scope}
                  {f.scope_id ? ` · id ${f.scope_id}` : ''}
                  {' · '}rollout {f.rollout_percentage}%
                  {f.roles?.length ? ` · roles: ${f.roles.join(', ')}` : ''}
                </p>
              </div>
              <div className="flex items-center gap-3 shrink-0">
                <button
                  onClick={() => setEditing(f)}
                  className="text-xs text-primary-600 hover:text-primary-800"
                >
                  Edit
                </button>
                <button
                  onClick={() => setDeleting(f)}
                  className="text-xs text-red-600 hover:text-red-800"
                >
                  Delete
                </button>
                <button
                  role="switch"
                  aria-checked={f.enabled}
                  aria-label={`${f.enabled ? 'Disable' : 'Enable'} flag ${f.key}`}
                  disabled={toggle.isPending}
                  onClick={() => toggle.mutate(f)}
                  className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ${f.enabled ? 'bg-primary-600' : 'bg-neutral-300'}`}
                >
                  <span
                    aria-hidden="true"
                    className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${f.enabled ? 'translate-x-6' : 'translate-x-1'}`}
                  />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {(creating || editing) && (
        <FlagFormModal
          flag={editing ?? undefined}
          onClose={() => { setCreating(false); setEditing(null); }}
          onSaved={() => { setCreating(false); setEditing(null); invalidate(); }}
          onError={(err) => setError(apiErrorDetail(err, 'The flag could not be saved.'))}
        />
      )}

      {deleting && (
        <DeleteFlagModal
          flag={deleting}
          busy={remove.isPending}
          onClose={() => setDeleting(null)}
          onConfirm={() => remove.mutate(deleting)}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Create / Edit modal
// ---------------------------------------------------------------------------

function FlagFormModal({
  flag,
  onClose,
  onSaved,
  onError,
}: {
  flag?: FeatureFlag;
  onClose: () => void;
  onSaved: () => void;
  onError: (err: any) => void;
}) {
  const isEdit = !!flag;
  const [flagKey, setFlagKey] = useState(flag?.key ?? '');
  const [description, setDescription] = useState(flag?.description ?? '');
  const [scope, setScope] = useState(flag?.scope ?? 'global');
  const [scopeId, setScopeId] = useState(flag?.scope_id?.toString() ?? '');
  const [rollout, setRollout] = useState(flag?.rollout_percentage ?? 100);
  const [roles, setRoles] = useState<string[]>(flag?.roles ?? []);
  const [enabled, setEnabled] = useState(flag?.enabled ?? false);
  const [validationError, setValidationError] = useState('');

  const save = useMutation({
    mutationFn: () => {
      const payload: Record<string, any> = {
        key: flagKey.trim(),
        description: description.trim(),
        scope,
        enabled,
        rollout_percentage: Number(rollout),
        roles,
      };
      payload.scope_id = scope === 'global' || !scopeId.trim() ? null : Number(scopeId);
      return isEdit
        ? apiClient.patch(`/feature-flags/${flag!.id}/`, payload)
        : apiClient.post('/feature-flags/', payload);
    },
    onSuccess: onSaved,
    onError: onError,
  });

  const toggleRole = (slug: string) =>
    setRoles((prev) => (prev.includes(slug) ? prev.filter((r) => r !== slug) : [...prev, slug]));

  const submit = () => {
    if (!KEY_PATTERN.test(flagKey.trim())) {
      setValidationError("Key must be lowercase letters/digits separated by dots, underscores, or hyphens — e.g. 'certificates.lifecycle'.");
      return;
    }
    const pct = Number(rollout);
    if (!Number.isInteger(pct) || pct < 0 || pct > 100) {
      setValidationError('Rollout percentage must be a whole number between 0 and 100.');
      return;
    }
    if (scope !== 'global' && !scopeId.trim()) {
      setValidationError('A scope ID (institution PK) is required for non-global scopes.');
      return;
    }
    setValidationError('');
    save.mutate();
  };

  return (
    <Modal open onClose={onClose} title={`${isEdit ? 'Edit' : 'New'} feature flag`}>
      <div className="space-y-4">
        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">Key *</label>
          <input
            value={flagKey}
            onChange={(e) => setFlagKey(e.target.value)}
            placeholder="e.g. certificates.lifecycle"
            autoComplete="off"
            className="w-full px-3 py-2 text-sm font-mono border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
        </div>

        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">Description</label>
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What capability does this flag gate?"
            className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">Scope</label>
            <select
              value={scope}
              onChange={(e) => setScope(e.target.value)}
              className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
            >
              {SCOPE_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </div>
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">
              Scope ID {scope !== 'global' && <span className="text-red-500">*</span>}
            </label>
            <input
              type="number"
              value={scopeId}
              disabled={scope === 'global'}
              onChange={(e) => setScopeId(e.target.value)}
              placeholder={scope === 'global' ? 'n/a' : 'Institution PK'}
              className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500 disabled:bg-neutral-50"
            />
          </div>
        </div>

        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">
            Rollout percentage — <span className="font-normal text-neutral-500">{Number(rollout)}%</span>
          </label>
          <input
            type="range"
            min={0}
            max={100}
            step={5}
            value={rollout}
            onChange={(e) => setRollout(Number(e.target.value))}
            className="w-full"
          />
        </div>

        <div>
          <span className="block text-sm font-medium text-neutral-700 mb-1">
            Restrict to roles <span className="font-normal text-neutral-400">(none selected = all roles)</span>
          </span>
          <div className="grid grid-cols-2 gap-x-4 gap-y-1 max-h-40 overflow-y-auto border border-neutral-200 rounded-md p-3">
            {ROLE_OPTIONS.map(([slug, label]) => (
              <label key={slug} className="flex items-center gap-2 cursor-pointer text-sm text-neutral-700">
                <input
                  type="checkbox"
                  checked={roles.includes(slug)}
                  onChange={() => toggleRole(slug)}
                  className="w-3.5 h-3.5 text-primary-600 border-neutral-300 rounded"
                />
                {label}
              </label>
            ))}
          </div>
        </div>

        <label className="flex items-center gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
            className="w-4 h-4 text-primary-600 border-neutral-300 rounded"
          />
          <span className="text-sm text-neutral-600">Enabled</span>
        </label>

        {validationError && (
          <div className="p-3 bg-amber-50 border border-amber-200 rounded-md text-sm text-amber-800">
            {validationError}
          </div>
        )}

        <div className="flex justify-end gap-3 pt-2 border-t border-neutral-200">
          <button onClick={onClose} className="px-4 py-2 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50">
            Cancel
          </button>
          <button
            onClick={submit}
            disabled={save.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
          >
            {save.isPending ? 'Saving…' : isEdit ? 'Save Changes' : 'Create Flag'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Delete modal — typed confirmation on the flag key
// ---------------------------------------------------------------------------

function DeleteFlagModal({
  flag,
  busy,
  onClose,
  onConfirm,
}: {
  flag: FeatureFlag;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const [typed, setTyped] = useState('');
  return (
    <Modal open onClose={onClose} title="Delete feature flag">
      <div className="space-y-4">
        <p className="text-sm text-neutral-600">
          Deleting this flag removes the toggle for every institution it covers. Type{' '}
          <code className="px-1 py-0.5 bg-neutral-100 rounded text-xs">{flag.key}</code> to confirm.
        </p>
        <input
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          placeholder={flag.key}
          autoComplete="off"
          className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
        />
        <div className="flex justify-end gap-3 pt-2 border-t border-neutral-200">
          <button onClick={onClose} className="px-4 py-2 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50">
            Cancel
          </button>
          <button
            onClick={onConfirm}
            disabled={typed.trim() !== flag.key || busy}
            className="px-4 py-2 text-sm font-medium text-white bg-red-600 hover:bg-red-700 rounded-md disabled:opacity-50"
          >
            {busy ? 'Deleting…' : 'Delete Flag'}
          </button>
        </div>
      </div>
    </Modal>
  );
}
