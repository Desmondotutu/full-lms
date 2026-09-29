/**
 * LtiToolsPanel — admin management of external LTI 1.3 tools: register a
 * tool (OIDC initiation / launch / deep-linking URLs + JWKS), toggle AGS /
 * NRPS services, and deploy tools into course offerings.
 */
import { useCallback, useEffect, useState } from 'react';
import apiClient from '@/api/client';
import { Modal } from '@/components/Modal';
import { unpackList } from '@/api/pagination';

interface LtiTool {
  id: number;
  name: string;
  client_id: string;
  oidc_initiation_url: string;
  launch_url: string;
  deep_linking_url: string | null;
  jwks_url: string | null;
  allow_ags: boolean;
  allow_nrps: boolean;
  is_active: boolean;
}

interface Deployment {
  id: number;
  deployment_id: string;
  tool: number;
  tool_name: string;
  course_offering: number;
}

interface Offering {
  id: number;
  course_code?: string;
  section: string;
  term_name?: string;
}

const inputClass =
  'w-full px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent';

export function LtiToolsPanel() {
  const [tools, setTools] = useState<LtiTool[]>([]);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [deployFor, setDeployFor] = useState<LtiTool | null>(null);

  const load = useCallback(() => {
    apiClient.get<LtiTool[]>('/lti/tools/')
      .then((res) => setTools(res.data))
      .catch(() => setMessage({ kind: 'err', text: 'Could not load tools.' }))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  const toggleActive = async (tool: LtiTool) => {
    try {
      await apiClient.put(`/lti/tools/${tool.id}/`, { is_active: !tool.is_active });
      load();
    } catch {
      setMessage({ kind: 'err', text: 'Update failed.' });
    }
  };

  const deleteTool = async (tool: LtiTool) => {
    if (!window.confirm(`Delete tool "${tool.name}" and all its deployments?`)) return;
    try {
      await apiClient.delete(`/lti/tools/${tool.id}/`);
      setMessage({ kind: 'ok', text: 'Tool deleted.' });
      load();
    } catch {
      setMessage({ kind: 'err', text: 'Delete failed.' });
    }
  };

  if (loading) {
    return <div className="text-neutral-500 text-sm animate-pulse p-6">Loading tools…</div>;
  }

  return (
    <div className="max-w-3xl space-y-4">
      <div className="bg-white border border-neutral-200 rounded-lg p-6">
        <div className="flex items-center justify-between mb-1">
          <h3 className="text-base font-semibold text-neutral-900">LTI 1.3 external tools</h3>
          <button type="button" onClick={() => setShowForm(true)}
                  className="px-3 py-1.5 text-sm font-medium text-white bg-primary-600 rounded-md hover:bg-primary-700">
            + Register tool
          </button>
        </div>
        <p className="text-sm text-neutral-500 mb-4">
          Register publisher/lab tools and deploy them into course offerings.
          Instructors and students launch them from the course page.
        </p>

        {message && (
          <div className={`mb-4 p-3 rounded-md text-sm border ${
            message.kind === 'ok'
              ? 'bg-green-50 border-green-200 text-green-700'
              : 'bg-red-50 border-red-200 text-red-700'
          }`}>{message.text}</div>
        )}

        {tools.length === 0 ? (
          <p className="text-sm text-neutral-500">No tools registered yet.</p>
        ) : (
          <ul className="divide-y divide-neutral-100">
            {tools.map((tool) => (
              <li key={tool.id} className="py-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-neutral-900">
                      {tool.name}
                      {!tool.is_active && (
                        <span className="ml-2 text-xs px-2 py-0.5 rounded-full bg-neutral-100 text-neutral-500">disabled</span>
                      )}
                    </p>
                    <p className="text-xs text-neutral-500 font-mono truncate">client_id: {tool.client_id}</p>
                    <p className="text-xs text-neutral-500 truncate">{tool.launch_url}</p>
                    <div className="flex gap-2 mt-1">
                      {tool.allow_ags && <span className="text-xs px-1.5 py-0.5 rounded bg-blue-50 text-blue-700">grades</span>}
                      {tool.allow_nrps && <span className="text-xs px-1.5 py-0.5 rounded bg-purple-50 text-purple-700">roster</span>}
                      {tool.deep_linking_url && <span className="text-xs px-1.5 py-0.5 rounded bg-green-50 text-green-700">deep linking</span>}
                    </div>
                  </div>
                  <div className="flex flex-col items-end gap-2 flex-shrink-0">
                    <div className="flex gap-2">
                      <button type="button" onClick={() => setDeployFor(tool)}
                              className="px-3 py-1.5 text-xs font-medium border border-neutral-300 rounded-md hover:bg-neutral-50">
                        Deploy…
                      </button>
                      <button type="button" onClick={() => toggleActive(tool)}
                              className="px-3 py-1.5 text-xs font-medium border border-neutral-300 rounded-md hover:bg-neutral-50">
                        {tool.is_active ? 'Disable' : 'Enable'}
                      </button>
                      <button type="button" onClick={() => deleteTool(tool)}
                              className="px-3 py-1.5 text-xs font-medium text-red-600 border border-red-200 rounded-md hover:bg-red-50">
                        Delete
                      </button>
                    </div>
                  </div>
                </div>
                <DeploymentsList toolId={tool.id} />
              </li>
            ))}
          </ul>
        )}
      </div>

      <RegisterToolModal open={showForm} onClose={() => setShowForm(false)} onSaved={() => { setShowForm(false); load(); }} />
      <DeployModal tool={deployFor} onClose={() => setDeployFor(null)} onSaved={() => { setDeployFor(null); load(); }} />
    </div>
  );
}

function DeploymentsList({ toolId }: { toolId: number }) {
  const [deployments, setDeployments] = useState<Deployment[]>([]);

  useEffect(() => {
    apiClient.get('/lti/deployments/')
      .then((res) => setDeployments(res.data.filter((d: Deployment) => d.tool === toolId)))
      .catch(() => {});
  }, [toolId]);

  if (deployments.length === 0) return null;
  return (
    <p className="text-xs text-neutral-500 mt-2">
      Deployed in offering #{deployments.map((d) => d.course_offering).join(', #')}
    </p>
  );
}

function RegisterToolModal({ open, onClose, onSaved }: {
  open: boolean; onClose: () => void; onSaved: () => void;
}) {
  const [form, setForm] = useState({
    name: '', oidc_initiation_url: '', launch_url: '', deep_linking_url: '',
    jwks_url: '', public_key: '', allow_ags: true, allow_nrps: true,
  });
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const set = (key: keyof typeof form, value: string | boolean) =>
    setForm((f) => ({ ...f, [key]: value }));

  const save = async () => {
    setSaving(true); setError('');
    try {
      const payload: Record<string, unknown> = { ...form };
      if (!payload.jwks_url) delete payload.jwks_url;
      if (!payload.public_key) delete payload.public_key;
      if (!payload.deep_linking_url) delete payload.deep_linking_url;
      await apiClient.post('/lti/tools/', payload);
      onSaved();
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Registration failed.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="Register LTI 1.3 tool">
      <div className="space-y-4">
        <Field label="Name *">
          <input className={inputClass} value={form.name} placeholder="e.g. Publisher Cartridge"
                 onChange={(e) => set('name', e.target.value)} />
        </Field>
        <Field label="OIDC login initiation URL *">
          <input className={inputClass} value={form.oidc_initiation_url} placeholder="https://tool.example.com/oidc/login"
                 onChange={(e) => set('oidc_initiation_url', e.target.value)} />
        </Field>
        <Field label="Launch URL *">
          <input className={inputClass} value={form.launch_url} placeholder="https://tool.example.com/launch"
                 onChange={(e) => set('launch_url', e.target.value)} />
        </Field>
        <Field label="Deep Linking URL (optional — enables content selection)">
          <input className={inputClass} value={form.deep_linking_url} placeholder="https://tool.example.com/deep-linking"
                 onChange={(e) => set('deep_linking_url', e.target.value)} />
        </Field>
        <Field label="Tool JWKS URL (or paste a public key below)">
          <input className={inputClass} value={form.jwks_url} placeholder="https://tool.example.com/jwks.json"
                 onChange={(e) => set('jwks_url', e.target.value)} />
        </Field>
        <Field label="Tool public key (PEM, if no JWKS)">
          <textarea className={inputClass} rows={3} value={form.public_key}
                    placeholder={'-----BEGIN PUBLIC KEY-----…'}
                    onChange={(e) => set('public_key', e.target.value)} />
        </Field>
        <div className="flex gap-6">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={form.allow_ags} onChange={(e) => set('allow_ags', e.target.checked)}
                   className="h-4 w-4 rounded border-neutral-300 text-primary-600 focus:ring-primary-500" />
            Grade passback (AGS)
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={form.allow_nrps} onChange={(e) => set('allow_nrps', e.target.checked)}
                   className="h-4 w-4 rounded border-neutral-300 text-primary-600 focus:ring-primary-500" />
            Roster (NRPS)
          </label>
        </div>
        {error && <ErrorBanner message={error} />}
        <div className="flex justify-end gap-3 pt-3 border-t border-neutral-200">
          <button type="button" onClick={onClose}
                  className="px-4 py-2 text-sm text-neutral-600 hover:bg-neutral-100 rounded-md">Cancel</button>
          <button type="button" disabled={saving || !form.name || !form.launch_url || !form.oidc_initiation_url}
                  onClick={save}
                  className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50">
            {saving ? 'Registering…' : 'Register tool'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function DeployModal({ tool, onClose, onSaved }: {
  tool: LtiTool | null; onClose: () => void; onSaved: () => void;
}) {
  const [offerings, setOfferings] = useState<Offering[]>([]);
  const [offeringId, setOfferingId] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (tool) {
      apiClient.get('/offerings/')
        .then((res) => setOfferings(unpackList<Offering>(res.data)))
        .catch(() => setError('Could not load offerings.'));
      setOfferingId(''); setError('');
    }
  }, [tool]);

  const deploy = async () => {
    setSaving(true); setError('');
    try {
      await apiClient.post('/lti/deployments/create/', {
        tool_id: tool?.id, course_offering: Number(offeringId),
      });
      onSaved();
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Deployment failed.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal open={!!tool} onClose={onClose} title={`Deploy "${tool?.name ?? ''}"`}>
      <div className="space-y-4">
        <Field label="Course offering *">
          <select className={inputClass} value={offeringId} onChange={(e) => setOfferingId(e.target.value)}>
            <option value="">— Select offering —</option>
            {offerings.map((o) => (
              <option key={o.id} value={o.id}>
                {o.course_code ? `${o.course_code} — ` : ''}{o.section}{o.term_name ? ` (${o.term_name})` : ''}
              </option>
            ))}
          </select>
        </Field>
        {error && <ErrorBanner message={error} />}
        <div className="flex justify-end gap-3 pt-3 border-t border-neutral-200">
          <button type="button" onClick={onClose}
                  className="px-4 py-2 text-sm text-neutral-600 hover:bg-neutral-100 rounded-md">Cancel</button>
          <button type="button" disabled={!offeringId || saving} onClick={deploy}
                  className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50">
            {saving ? 'Deploying…' : 'Deploy'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function ErrorBanner({ message }: { message: string }) {
  return <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">{message}</div>;
}
