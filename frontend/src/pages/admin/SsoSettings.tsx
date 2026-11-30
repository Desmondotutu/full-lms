/**
 * SsoSettings — institution admin panel for configuring the institution's
 * OIDC identity provider. The client secret is write-only: the form shows
 * whether one is stored, and saving an empty secret keeps the existing one.
 */
import { useEffect, useState, type FormEvent } from 'react';
import apiClient from '@/api/client';

interface SsoConfigResponse {
  enabled: boolean;
  configured: boolean;
  label?: string;
  issuer?: string;
  client_id?: string;
  has_client_secret?: boolean;
  scopes?: string;
  default_role?: string;
  allow_jit_provisioning?: boolean;
  restrict_email_domain?: string;
  authorization_endpoint?: string;
  token_endpoint?: string;
  userinfo_endpoint?: string;
  jwks_uri?: string;
  updated_at?: string;
}

// Must stay in sync with accounts.api.sso_views.ROLE_VALUES: the roles an
// externally-asserted identity may be JIT-provisioned into. Deliberately
// narrower than the full role list — an IdP assertion should not be able
// to mint every privileged role. `registrar`/`observer` retired into
// `transcript_officer`/`guest` (docs/role_extract_for_reference.txt VII).
const ROLE_OPTIONS: [string, string][] = [
  ['student', 'Student'],
  ['instructor', 'Instructor'],
  ['transcript_officer', 'Transcript Officer'],
  ['guest', 'Guest'],
  ['institution_admin', 'Institution Admin'],
];

const inputClass =
  'w-full px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent';

export function SsoSettings() {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [discovering, setDiscovering] = useState(false);
  const [message, setMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const [form, setForm] = useState({
    enabled: false,
    label: '',
    issuer: '',
    client_id: '',
    client_secret: '',
    scopes: 'openid profile email',
    default_role: 'student',
    allow_jit_provisioning: true,
    restrict_email_domain: '',
    authorization_endpoint: '',
    token_endpoint: '',
    userinfo_endpoint: '',
    jwks_uri: '',
  });
  const [hasSecret, setHasSecret] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);

  useEffect(() => {
    apiClient.get<SsoConfigResponse>('/auth/sso/config/')
      .then((res) => {
        const d = res.data;
        if (d.configured) {
          setForm((f) => ({
            ...f,
            enabled: d.enabled ?? false,
            label: d.label ?? '',
            issuer: d.issuer ?? '',
            client_id: d.client_id ?? '',
            scopes: d.scopes ?? f.scopes,
            default_role: d.default_role ?? 'student',
            allow_jit_provisioning: d.allow_jit_provisioning ?? true,
            restrict_email_domain: d.restrict_email_domain ?? '',
            authorization_endpoint: d.authorization_endpoint ?? '',
            token_endpoint: d.token_endpoint ?? '',
            userinfo_endpoint: d.userinfo_endpoint ?? '',
            jwks_uri: d.jwks_uri ?? '',
          }));
          setHasSecret(!!d.has_client_secret);
          setShowAdvanced(!!d.authorization_endpoint);
        }
      })
      .catch(() => setMessage({ kind: 'err', text: 'Could not load SSO settings.' }))
      .finally(() => setLoading(false));
  }, []);

  const set = (key: keyof typeof form, value: string | boolean) =>
    setForm((f) => ({ ...f, [key]: value }));

  const handleDiscover = async () => {
    if (!form.issuer) {
      setMessage({ kind: 'err', text: 'Enter the issuer URL first.' });
      return;
    }
    setDiscovering(true);
    setMessage(null);
    try {
      const res = await apiClient.post('/auth/sso/discover/', { issuer: form.issuer });
      const d = res.data;
      setForm((f) => ({
        ...f,
        issuer: d.issuer || f.issuer,
        authorization_endpoint: d.authorization_endpoint || '',
        token_endpoint: d.token_endpoint || '',
        userinfo_endpoint: d.userinfo_endpoint || '',
        jwks_uri: d.jwks_uri || '',
      }));
      setShowAdvanced(true);
      setMessage({ kind: 'ok', text: 'Discovery succeeded — endpoints filled in.' });
    } catch (err: any) {
      setMessage({ kind: 'err', text: err?.response?.data?.detail || 'Discovery failed.' });
    } finally {
      setDiscovering(false);
    }
  };

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMessage(null);
    try {
      const payload: Record<string, unknown> = { ...form };
      if (!payload.client_secret) delete payload.client_secret; // empty = keep stored
      const res = await apiClient.put<SsoConfigResponse>('/auth/sso/config/', payload);
      setHasSecret(!!res.data.has_client_secret);
      setForm((f) => ({ ...f, client_secret: '' }));
      setMessage({
        kind: 'ok',
        text: res.data.enabled
          ? 'SSO saved and enabled. The sign-in button is now live.'
          : 'SSO settings saved (disabled).',
      });
    } catch (err: any) {
      const data = err?.response?.data;
      const detail = typeof data === 'string' ? data : data?.detail || Object.values(data ?? {})[0];
      setMessage({ kind: 'err', text: String(detail || 'Save failed.') });
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return <div className="text-neutral-500 text-sm animate-pulse p-6">Loading SSO settings…</div>;
  }

  return (
    <form onSubmit={handleSave} className="max-w-2xl space-y-6">
      <div className="bg-white border border-neutral-200 rounded-lg p-6">
        <div className="flex items-center justify-between mb-1">
          <h3 className="text-base font-semibold text-neutral-900">Single Sign-On (OIDC)</h3>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => set('enabled', e.target.checked)}
              className="h-4 w-4 rounded border-neutral-300 text-primary-600 focus:ring-primary-500"
            />
            Enabled
          </label>
        </div>
        <p className="text-sm text-neutral-500 mb-5">
          Let users sign in through your institution's identity provider
          (Okta, Entra ID, Google Workspace, Shibboleth w/ OIDC, Keycloak…).
        </p>

        <div className="grid grid-cols-1 gap-4">
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">Button label</label>
            <input className={inputClass} value={form.label} placeholder="Sign in with University SSO"
                   onChange={(e) => set('label', e.target.value)} />
          </div>
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">Issuer URL *</label>
            <div className="flex gap-2">
              <input className={inputClass} value={form.issuer} required
                     placeholder="https://idp.university.edu"
                     onChange={(e) => set('issuer', e.target.value)} />
              <button type="button" onClick={handleDiscover} disabled={discovering}
                      className="whitespace-nowrap px-3 py-2 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50 disabled:opacity-50">
                {discovering ? 'Checking…' : 'Discover'}
              </button>
            </div>
            <p className="text-xs text-neutral-500 mt-1">
              Discovery reads <code>{'{issuer}'}/.well-known/openid-configuration</code> and fills the endpoints below.
            </p>
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">Client ID *</label>
              <input className={inputClass} value={form.client_id} required
                     onChange={(e) => set('client_id', e.target.value)} />
            </div>
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">
                Client Secret {hasSecret && <span className="text-green-600 text-xs">(stored)</span>}
              </label>
              <input type="password" className={inputClass} value={form.client_secret}
                     placeholder={hasSecret ? '•••••••• (unchanged)' : 'Required to enable'}
                     onChange={(e) => set('client_secret', e.target.value)} />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">Scopes</label>
              <input className={inputClass} value={form.scopes}
                     onChange={(e) => set('scopes', e.target.value)} />
            </div>
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">Default role for new users</label>
              <select className={inputClass} value={form.default_role}
                      onChange={(e) => set('default_role', e.target.value)}>
                {ROLE_OPTIONS.map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </div>
          </div>
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">
              Restrict to email domain (optional)
            </label>
            <input className={inputClass} value={form.restrict_email_domain}
                   placeholder="e.g. university.edu"
                   onChange={(e) => set('restrict_email_domain', e.target.value)} />
          </div>
          <label className="flex items-center gap-2 text-sm text-neutral-700">
            <input type="checkbox" checked={form.allow_jit_provisioning}
                   onChange={(e) => set('allow_jit_provisioning', e.target.checked)}
                   className="h-4 w-4 rounded border-neutral-300 text-primary-600 focus:ring-primary-500" />
            Automatically create accounts on first sign-in (JIT provisioning)
          </label>
        </div>

        <button type="button" onClick={() => setShowAdvanced((v) => !v)}
                className="mt-5 text-sm text-primary-600 hover:text-primary-700 font-medium">
          {showAdvanced ? 'Hide' : 'Show'} endpoints (auto-discovered)
        </button>
        {showAdvanced && (
          <div className="grid grid-cols-1 gap-3 mt-3">
            {(['authorization_endpoint', 'token_endpoint', 'userinfo_endpoint', 'jwks_uri'] as const).map((key) => (
              <div key={key}>
                <label className="block text-xs font-medium text-neutral-500 mb-1">{key}</label>
                <input className={inputClass} value={form[key]}
                       onChange={(e) => set(key, e.target.value)} />
              </div>
            ))}
          </div>
        )}

        {message && (
          <div className={`mt-5 p-3 rounded-md text-sm border ${
            message.kind === 'ok'
              ? 'bg-green-50 border-green-200 text-green-700'
              : 'bg-red-50 border-red-200 text-red-700'
          }`}>
            {message.text}
          </div>
        )}

        <div className="mt-6">
          <button type="submit" disabled={saving}
                  className="px-4 py-2 bg-primary-600 text-white rounded-md text-sm font-medium hover:bg-primary-700 disabled:opacity-50">
            {saving ? 'Saving…' : 'Save SSO settings'}
          </button>
        </div>
      </div>
    </form>
  );
}
