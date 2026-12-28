/**
 * AiProvidersPanel — ADMIN-TAB-UI-SPEC §3.7 AI Provider Configuration.
 *
 * Full CRUD over /api/ai-providers/ (Sprint 1 provider registry): add a
 * provider (type, display name, endpoint override, default model, API key),
 * edit it, rotate the vaulted key, enable/disable, health-check, and delete.
 * §4.4 — API keys are write-only: the API never returns the secret, so the
 * UI offers a set/rotate-key field without ever rendering one back.
 */
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import { apiErrorMessage } from '@/lib/apiError';
import { unpackList } from '@/api/pagination';
import { Modal } from '@/components/Modal';
import { aiOperationsApi } from '@/api/aiOperations';

interface AiProvider {
  id: number;
  provider_type: string;
  display_name: string;
  base_url: string;
  default_model: string;
  enabled: boolean;
  key_configured: boolean;
  key_set_at?: string | null;
  last_checked_at?: string | null;
  last_check_ok?: boolean | null;
  last_check_message?: string;
}

const PROVIDER_TYPES: [string, string][] = [
  ['openai', 'OpenAI'],
  ['anthropic', 'Anthropic'],
  ['azure_openai', 'Azure OpenAI'],
  ['google', 'Google (Gemini)'],
  ['custom', 'Custom / self-hosted'],
];

const MODEL_PLACEHOLDERS: Record<string, string> = {
  openai: 'e.g. gpt-4o, gpt-4o-mini',
  anthropic: 'e.g. claude-sonnet-4-5',
  azure_openai: 'e.g. gpt-4o (your deployment name)',
  google: 'e.g. gemini-2.5-pro',
  custom: 'e.g. llama3.1:70b',
};

function apiErrorDetail(err: any, fallback: string): string {
  return apiErrorMessage(err, fallback);
}

export function AiProvidersPanel() {
  const queryClient = useQueryClient();
  const [error, setError] = useState('');
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<AiProvider | null>(null);
  const [deleting, setDeleting] = useState<AiProvider | null>(null);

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
      apiClient.patch(`/ai-providers/${p.id}/`, { enabled: !p.enabled }),
    onSuccess: () => { setError(''); invalidate(); },
    onError: (err) => setError(apiErrorDetail(err, 'The provider could not be updated.')),
  });

  const check = useMutation({
    mutationFn: (p: AiProvider) => apiClient.post(`/ai-providers/${p.id}/check/`),
    onSuccess: () => { setError(''); invalidate(); },
    onError: () => setError('The health check request failed — see the status shown for the provider.'),
  });

  const remove = useMutation({
    mutationFn: (p: AiProvider) => apiClient.delete(`/ai-providers/${p.id}/`),
    onSuccess: () => { setError(''); setDeleting(null); invalidate(); },
    onError: (err) => setError(apiErrorDetail(err, 'The provider could not be removed.')),
  });

  const providers = unpackList<AiProvider>(data) ?? [];

  // Credential rows are only one configuration path: a provider can also be
  // configured via environment + configure_ai_provider, in which case no
  // credential row exists but production models serve generation. The empty
  // state must not claim nothing is configured in that case (28 Dec 2026).
  const { data: routesData } = useQuery({
    queryKey: ['admin-ai-feature-routes'],
    queryFn: async () => (await aiOperationsApi.featureRoutes()).data,
    enabled: !isLoading && providers.length === 0,
  });
  const servingRoutes = (routesData ?? []).filter(
    (r) => r.is_active && r.deployment_status === 'production',
  );
  const servingModels = [...new Set(servingRoutes.map((r) => r.model_display))];

  return (
    <div className="max-w-3xl">
      <div className="flex items-start justify-between gap-3 mb-4 flex-wrap">
        <p className="text-sm text-neutral-500 max-w-xl">
          Provider credentials are stored in the secret vault and are never displayed
          back. Each provider carries its own endpoint override and default model —
          configuring one here enables AI-gated features (e.g. course design in
          AI Operations) for the institution.
        </p>
        <button
          onClick={() => setCreating(true)}
          className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors shrink-0"
        >
          + Add Provider
        </button>
      </div>

      {error && (
        <p className="mb-3 text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2" role="alert">{error}</p>
      )}

      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading providers…</p>
      ) : providers.length === 0 ? (
        <div className="p-6 text-center bg-white rounded-lg border border-neutral-200">
          {servingModels.length > 0 ? (
            <p className="text-sm text-neutral-500">
              No provider credentials are stored in the vault, but AI is configured
              via the server environment: {servingModels.join(', ')} currently
              serve{servingModels.length === 1 ? 's' : ''} generation
              ({servingRoutes.length} feature route{servingRoutes.length === 1 ? '' : 's'}).
              See AI Models / AI Operations for the routed features, or use
              “Add Provider” to register a vaulted credential instead.
            </p>
          ) : (
            <p className="text-sm text-neutral-500">
              No AI providers are configured yet. Use “Add Provider” to register one with
              its API key, endpoint, and default model — AI features stay hidden until a
              provider is enabled.
            </p>
          )}
        </div>
      ) : (
        <ul className="space-y-3">
          {providers.map((p) => (
            <li key={p.id} className="bg-white border border-neutral-200 rounded-lg p-4">
              <div className="flex items-start justify-between gap-4 flex-wrap">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-neutral-900">
                    {p.display_name || p.provider_type}{' '}
                    <span className="ml-2 text-xs text-neutral-400 uppercase">{p.provider_type}</span>
                  </p>
                  <div className="flex items-center gap-2 mt-1 flex-wrap">
                    <span className={`text-xs px-2 py-0.5 rounded-full ${p.enabled ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
                      {p.enabled ? 'Enabled' : 'Disabled'}
                    </span>
                    <span className="text-xs text-neutral-500">
                      {p.key_configured ? 'Key stored in vault' : 'No key stored'}
                    </span>
                    {p.last_check_ok !== null && p.last_check_ok !== undefined && (
                      <span className={`text-xs px-2 py-0.5 rounded-full ${p.last_check_ok ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'}`}>
                        Check: {p.last_check_ok ? 'healthy' : 'unhealthy'}
                      </span>
                    )}
                  </div>
                  <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs text-neutral-600">
                    <dt className="text-neutral-400">Endpoint</dt>
                    <dd className="truncate">{p.base_url || 'provider default'}</dd>
                    <dt className="text-neutral-400">Model</dt>
                    <dd className="truncate">{p.default_model || '—'}</dd>
                  </dl>
                  {p.last_check_ok === false && p.last_check_message && (
                    <p className="mt-1 text-xs text-red-600">{p.last_check_message}</p>
                  )}
                </div>
                <div className="flex items-center gap-2 shrink-0">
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
                      p.enabled
                        ? 'border border-neutral-300 text-neutral-700 hover:bg-neutral-50'
                        : 'bg-primary-600 text-white hover:bg-primary-700'
                    }`}
                  >
                    {p.enabled ? 'Disable' : 'Enable'}
                  </button>
                  <button
                    onClick={() => setEditing(p)}
                    className="text-xs px-3 py-1.5 border border-neutral-300 rounded-md text-primary-700 hover:bg-neutral-50 transition-colors"
                  >
                    Edit
                  </button>
                  <button
                    onClick={() => setDeleting(p)}
                    className="text-xs px-3 py-1.5 border border-red-200 rounded-md text-red-600 hover:bg-red-50 transition-colors"
                  >
                    Delete
                  </button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      {(creating || editing) && (
        <ProviderFormModal
          provider={editing ?? undefined}
          onClose={() => { setCreating(false); setEditing(null); }}
          onSaved={() => { setCreating(false); setEditing(null); invalidate(); }}
          onError={(err) => setError(apiErrorDetail(err, 'The provider could not be saved.'))}
        />
      )}

      {deleting && (
        <DeleteProviderModal
          provider={deleting}
          busy={remove.isPending}
          onClose={() => setDeleting(null)}
          onConfirm={() => remove.mutate(deleting)}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Create / Edit modal — provider type, display name, endpoint, model, key
// ---------------------------------------------------------------------------

function ProviderFormModal({
  provider,
  onClose,
  onSaved,
  onError,
}: {
  provider?: AiProvider;
  onClose: () => void;
  onSaved: () => void;
  onError: (err: any) => void;
}) {
  const isEdit = !!provider;
  const [providerType, setProviderType] = useState(provider?.provider_type ?? 'openai');
  const [displayName, setDisplayName] = useState(provider?.display_name ?? '');
  const [baseUrl, setBaseUrl] = useState(provider?.base_url ?? '');
  const [defaultModel, setDefaultModel] = useState(provider?.default_model ?? '');
  const [apiKey, setApiKey] = useState('');
  const [enabled, setEnabled] = useState(provider?.enabled ?? true);
  const [validationError, setValidationError] = useState('');

  const save = useMutation({
    mutationFn: () => {
      // Blank strings are omitted so optional fields keep their defaults.
      const payload: Record<string, any> = {
        display_name: displayName.trim(),
        enabled,
      };
      if (!isEdit) payload.provider_type = providerType;
      if (baseUrl.trim()) payload.base_url = baseUrl.trim();
      if (defaultModel.trim()) payload.default_model = defaultModel.trim();
      if (apiKey.trim()) payload.api_key = apiKey.trim();
      return isEdit
        ? apiClient.patch(`/ai-providers/${provider!.id}/`, payload)
        : apiClient.post('/ai-providers/', payload);
    },
    onSuccess: onSaved,
    onError: onError,
  });

  const submit = () => {
    if (!displayName.trim()) {
      setValidationError('Display name is required.');
      return;
    }
    if ((providerType === 'custom' || providerType === 'azure_openai') && !baseUrl.trim()) {
      setValidationError('An endpoint URL (base URL) is required for custom and Azure OpenAI providers.');
      return;
    }
    if (baseUrl.trim() && !/^https?:\/\//i.test(baseUrl.trim())) {
      setValidationError('The endpoint must be a full http(s) URL.');
      return;
    }
    setValidationError('');
    save.mutate();
  };

  return (
    <Modal open onClose={onClose} title={`${isEdit ? 'Edit' : 'Add'} AI provider`}>
      <div className="space-y-4">
        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">
            Provider type {isEdit ? '' : '*'}
          </label>
          <select
            value={providerType}
            disabled={isEdit}
            onChange={(e) => setProviderType(e.target.value)}
            className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500 disabled:bg-neutral-50"
          >
            {PROVIDER_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          {isEdit && (
            <p className="mt-1 text-xs text-neutral-400">
              The provider type is fixed after creation — add a new provider instead.
            </p>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">Display name *</label>
          <input
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="e.g. OpenAI (prod)"
            className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
        </div>

        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">
            Endpoint URL {providerType === 'custom' || providerType === 'azure_openai' ? '*' : '(optional)'}
          </label>
          <input
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder={
              providerType === 'azure_openai'
                ? 'https://your-resource.openai.azure.com'
                : 'https://api.your-provider.com/v1 — leave blank for the provider default'
            }
            className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
          <p className="mt-1 text-xs text-neutral-400">
            Override the provider's default endpoint (Azure deployments, proxies, self-hosted gateways).
          </p>
        </div>

        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">Default model</label>
          <input
            value={defaultModel}
            onChange={(e) => setDefaultModel(e.target.value)}
            placeholder={MODEL_PLACEHOLDERS[providerType] ?? 'e.g. gpt-4o'}
            className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
          <p className="mt-1 text-xs text-neutral-400">
            The model used for AI features unless a feature selects another one.
          </p>
        </div>

        <div>
          <label className="block text-sm font-medium text-neutral-700 mb-1">
            API key {isEdit ? '(rotate — leave blank to keep the stored key)' : '(optional)'}
          </label>
          <input
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder={isEdit ? 'Paste a new key — it is never shown again' : 'Paste key — it is never shown again'}
            autoComplete="off"
            className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
          <p className="mt-1 text-xs text-neutral-400">
            Stored in the secret vault, encrypted at rest, write-only.
          </p>
        </div>

        <label className="flex items-center gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
            className="w-4 h-4 text-primary-600 border-neutral-300 rounded"
          />
          <span className="text-sm text-neutral-600">Enabled — AI features may use this provider</span>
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
            {save.isPending ? 'Saving…' : isEdit ? 'Save Changes' : 'Add Provider'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Delete modal — typed confirmation (ADMIN-TAB-UI-SPEC §4 destructive)
// ---------------------------------------------------------------------------

function DeleteProviderModal({
  provider,
  busy,
  onClose,
  onConfirm,
}: {
  provider: AiProvider;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const [typed, setTyped] = useState('');
  const expected = provider.provider_type;
  return (
    <Modal open onClose={onClose} title="Remove AI provider">
      <div className="space-y-4">
        <p className="text-sm text-neutral-600">
          Removing <strong>{provider.display_name || provider.provider_type}</strong> deletes
          its vaulted key and disables every AI feature that depends on it. Type{' '}
          <code className="px-1 py-0.5 bg-neutral-100 rounded text-xs">{expected}</code> to confirm.
        </p>
        <input
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          placeholder={expected}
          autoComplete="off"
          className="w-full px-3 py-2 text-sm border border-neutral-300 rounded-md focus:outline-none focus:ring-2 focus:ring-primary-500"
        />
        <div className="flex justify-end gap-3 pt-2 border-t border-neutral-200">
          <button onClick={onClose} className="px-4 py-2 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50">
            Cancel
          </button>
          <button
            onClick={onConfirm}
            disabled={typed.trim() !== expected || busy}
            className="px-4 py-2 text-sm font-medium text-white bg-red-600 hover:bg-red-700 rounded-md disabled:opacity-50"
          >
            {busy ? 'Removing…' : 'Remove Provider'}
          </button>
        </div>
      </div>
    </Modal>
  );
}
