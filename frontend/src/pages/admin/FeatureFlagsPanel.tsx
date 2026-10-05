/**
 * FeatureFlagsPanel — ADMIN-TAB-UI-SPEC §3.9 Logs & Feature Flags (core).
 *
 * Lists the platform-wide FeatureFlag rows behind /api/feature-flags/
 * (Sprint 1 dark-deploy engine) with safe toggles. Every mutation is
 * audit-logged by the backend viewset.
 */
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { unpackList } from '@/api/pagination';

interface FeatureFlag {
  id: number;
  key: string;
  scope: string;
  enabled: boolean;
  note?: string;
  updated_at?: string;
}

export function FeatureFlagsPanel() {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const [error, setError] = useState('');

  const { data, isLoading } = useQuery({
    queryKey: ['admin-feature-flags'],
    queryFn: async () => {
      const res = await apiClient.get('/feature-flags/', { params: { page_size: 100 } });
      return res.data;
    },
  });

  const toggle = useMutation({
    mutationFn: (flag: FeatureFlag) =>
      apiClient.patch(`/feature-flags/${flag.id}/`, { enabled: !flag.enabled }),
    onSuccess: () => {
      setError('');
      queryClient.invalidateQueries({ queryKey: ['admin-feature-flags'] });
    },
    onError: () => setError('The flag could not be changed. Refresh and try again.'),
  });

  const flags = (unpackList<FeatureFlag>(data) ?? []).filter((f) =>
    !search.trim() ? true : f.key.toLowerCase().includes(search.trim().toLowerCase()),
  );

  return (
    <div className="max-w-3xl">
      <div className="flex items-center gap-3 mb-4">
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
      </div>

      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}

      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading flags…</p>
      ) : flags.length === 0 ? (
        <div className="p-6 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">No feature flags configured. Flags are created by the platform during dark deploys.</p>
        </div>
      ) : (
        <ul className="bg-white border border-neutral-200 rounded-lg divide-y divide-neutral-100">
          {flags.map((f) => (
            <li key={f.id} className="flex items-center justify-between px-4 py-3 gap-4">
              <div className="min-w-0">
                <p className="text-sm font-mono font-medium text-neutral-900 truncate">{f.key}</p>
                {f.note && <p className="text-xs text-neutral-500 truncate">{f.note}</p>}
              </div>
              <div className="flex items-center gap-3 shrink-0">
                <span className="text-xs text-neutral-400 uppercase">{f.scope}</span>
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
    </div>
  );
}
