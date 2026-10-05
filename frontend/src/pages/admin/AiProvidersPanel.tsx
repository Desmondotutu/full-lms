/**
 * AiProvidersPanel — ADMIN-TAB-UI-SPEC §3.7 AI Provider Configuration.
 *
 * Wraps the Sprint 1 provider registry (/api/ai-providers/): vaulted
 * credentials, masked health, per-tenant enablement. §4.4 — API keys are
 * write-only: the API never returns the secret, so the UI offers a set-new-key
 * field without ever rendering one back. This module gates the AI-gated
 * entries in the instructor Create menu.
 */
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { unpackList } from '@/api/pagination';

interface AiProvider {
  id: number;
  name: string;
  provider_type: string;
  is_enabled: boolean;
  has_credentials: boolean;
  last_check_status?: string;
  last_checked_at?: string | null;
}

const STATUS_STYLES: Record<string, string> = {
  healthy: 'bg-green-50 text-green-700',
  degraded: 'bg-amber-50 text-amber-700',
  unhealthy: 'bg-red-50 text-red-700',
  unreachable: 'bg-red-50 text-red-700',
};

export function AiProvidersPanel() {
  const queryClient = useQueryClient();
  const [keyDrafts, setKeyDrafts] = useState<Record<number, string>>({});
  const [error, setError] = useState('');

  const { data, isLoading } = useQuery({
    queryKey: ['admin-ai-providers'],
    queryFn: async () => {
      const res = await apiClient.get('/ai-providers/', { params: { page_size: 100 } });
      return res.data;
    },
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['admin-ai-providers'] });

  const toggleEnabled = useMutation({
    mutationFn: (p: AiProvider) =>
      apiClient.patch(`/ai-providers/${p.id}/`, { is_enabled: !p.is_enabled }),
    onSuccess: () => { setError(''); invalidate(); },
    onError: () => setError('The provider could not be updated.'),
  });

  const saveKey = useMutation({
    mutationFn: ({ p, secret }: { p: AiProvider; secret: string }) =>
      apiClient.post(`/ai-providers/${p.id}/set-secret/`, { secret }),
    onSuccess: () => {
      setError('');
      setKeyDrafts({});
      invalidate();
    },
    onError: () => setError('The key was not accepted. Check the value and try again — nothing was stored.'),
  });

  const check = useMutation({
    mutationFn: (p: AiProvider) => apiClient.post(`/ai-providers/${p.id}/check/`),
    onSuccess: () => { setError(''); invalidate(); },
    onError: () => setError('The health check failed — see the status shown for the provider.'),
  });

  const providers = unpackList<AiProvider>(data) ?? [];

  return (
    <div className="max-w-3xl">
      <p className="text-sm text-neutral-500 mb-4">
        Provider credentials are stored in the secret vault and are never displayed
        back. Configuring a provider here enables AI-gated features (e.g.
        Auto-Generate in the course content menu) for the institution.
      </p>

      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}

      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading providers…</p>
      ) : providers.length === 0 ? (
        <div className="p-6 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">No AI providers are configured. AI features stay hidden until one is added.</p>
        </div>
      ) : (
        <ul className="space-y-3">
          {providers.map((p) => (
            <li key={p.id} className="bg-white border border-neutral-200 rounded-lg p-4">
              <div className="flex items-center justify-between gap-4 flex-wrap">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-neutral-900">
                    {p.name} <span className="ml-2 text-xs text-neutral-400 uppercase">{p.provider_type}</span>
                  </p>
                  <div className="flex items-center gap-2 mt-1 flex-wrap">
                    <span className={`text-xs px-2 py-0.5 rounded-full ${p.is_enabled ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
                      {p.is_enabled ? 'Enabled' : 'Disabled'}
                    </span>
                    <span className="text-xs text-neutral-500">
                      {p.has_credentials ? 'Key stored in vault' : 'No key stored'}
                    </span>
                    {p.last_check_status && (
                      <span className={`text-xs px-2 py-0.5 rounded-full ${STATUS_STYLES[p.last_check_status] ?? 'bg-neutral-100 text-neutral-600'}`}>
                        Check: {p.last_check_status}
                      </span>
                    )}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => check.mutate(p)}
                    disabled={check.isPending}
                    className="text-xs px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors"
                  >
                    {check.isPending ? 'Checking…' : 'Test connection'}
                  </button>
                  <button
                    onClick={() => toggleEnabled.mutate(p)}
                    disabled={toggleEnabled.isPending}
                    className={`text-xs px-3 py-1.5 rounded-md font-medium transition-colors ${
                      p.is_enabled
                        ? 'border border-neutral-300 text-neutral-700 hover:bg-neutral-50'
                        : 'bg-primary-600 text-white hover:bg-primary-700'
                    }`}
                  >
                    {p.is_enabled ? 'Disable' : 'Enable'}
                  </button>
                </div>
              </div>

              <div className="mt-3 flex items-center gap-2 border-t border-neutral-100 pt-3">
                <label htmlFor={`key-${p.id}`} className="text-xs text-neutral-600 shrink-0">
                  {p.has_credentials ? 'Replace key' : 'Set API key'} (write-only):
                </label>
                <input
                  id={`key-${p.id}`}
                  type="password"
                  value={keyDrafts[p.id] ?? ''}
                  onChange={(e) => setKeyDrafts((d) => ({ ...d, [p.id]: e.target.value }))}
                  placeholder="Paste key — it is never shown again"
                  autoComplete="off"
                  className="input h-8 text-xs flex-1 min-w-[200px]"
                />
                <button
                  onClick={() => {
                    const secret = (keyDrafts[p.id] ?? '').trim();
                    if (secret) saveKey.mutate({ p, secret });
                  }}
                  disabled={!keyDrafts[p.id]?.trim() || saveKey.isPending}
                  className="text-xs px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 disabled:opacity-50 transition-colors"
                >
                  {saveKey.isPending ? 'Storing…' : 'Save key'}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
