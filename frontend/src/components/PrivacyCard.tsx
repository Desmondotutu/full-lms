/**
 * PrivacyCard — user-facing GDPR/FERPA controls: consent preferences and
 * data subject requests (export / erasure) with status tracking.
 */
import { useCallback, useEffect, useState } from 'react';
import apiClient from '@/api/client';

interface PrivacyRequestRow {
  id: number;
  request_type: string;
  status: string;
  reason: string;
  created_at: string;
  reviewed_at: string | null;
  review_note: string;
  completed_at: string | null;
}

interface Overview {
  purposes: { purpose: string; label: string; granted: boolean }[];
  requests: PrivacyRequestRow[];
}

const inputClass =
  'w-full px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent';

export function PrivacyCard() {
  const [data, setData] = useState<Overview | null>(null);
  const [reason, setReason] = useState('');
  const [message, setMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    apiClient.get<Overview>('/privacy/overview/')
      .then((res) => setData(res.data))
      .catch(() => setMessage({ kind: 'err', text: 'Could not load privacy settings.' }));
  }, []);

  useEffect(() => { load(); }, [load]);

  const setConsent = async (purpose: string, granted: boolean) => {
    setBusy(true);
    try {
      await apiClient.post('/privacy/consents/', { purpose, granted });
      setMessage({ kind: 'ok', text: 'Preference saved.' });
      load();
    } catch {
      setMessage({ kind: 'err', text: 'Could not save preference.' });
    } finally {
      setBusy(false);
    }
  };

  const fileRequest = async (request_type: 'export' | 'erasure') => {
    if (request_type === 'erasure' &&
        !window.confirm('Erasure permanently removes your personal data from this platform. An administrator must approve it. Continue?')) {
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      await apiClient.post('/privacy/requests/', { request_type, reason });
      setMessage({
        kind: 'ok',
        text: request_type === 'export'
          ? 'Export request filed — an administrator will review it.'
          : 'Erasure request filed — an administrator will review it.',
      });
      setReason('');
      load();
    } catch (err: any) {
      setMessage({ kind: 'err', text: err?.response?.data?.detail || 'Could not file the request.' });
    } finally {
      setBusy(false);
    }
  };

  const cancelRequest = async (id: number) => {
    setBusy(true);
    try {
      await apiClient.post(`/privacy/requests/${id}/cancel/`);
      load();
    } finally {
      setBusy(false);
    }
  };

  if (!data) {
    return <div className="bg-white border border-neutral-200 rounded-lg p-6 text-sm text-neutral-500 animate-pulse">Loading privacy settings…</div>;
  }

  const statusBadge = (s: string) => {
    const cls: Record<string, string> = {
      pending: 'bg-yellow-50 text-yellow-700',
      in_progress: 'bg-blue-50 text-blue-700',
      completed: 'bg-green-50 text-green-700',
      rejected: 'bg-red-50 text-red-700',
      cancelled: 'bg-neutral-100 text-neutral-600',
    };
    return <span className={`px-2 py-0.5 rounded-full text-xs ${cls[s] ?? 'bg-neutral-100'}`}>{s.replace('_', ' ')}</span>;
  };

  return (
    <div className="bg-white border border-neutral-200 rounded-lg p-6 space-y-6">
      <div>
        <h3 className="text-base font-semibold text-neutral-900">Privacy &amp; your data</h3>
        <p className="text-sm text-neutral-500">
          Manage consent preferences and exercise your data rights (GDPR / FERPA).
        </p>
      </div>

      {/* Consent preferences */}
      <div className="space-y-2">
        <h4 className="text-sm font-medium text-neutral-700">Consent preferences</h4>
        {data.purposes.map((p) => (
          <label key={p.purpose} className="flex items-center justify-between gap-4 py-1.5">
            <span className="text-sm text-neutral-700">{p.label}</span>
            <input
              type="checkbox"
              checked={p.granted}
              disabled={busy}
              onChange={(e) => setConsent(p.purpose, e.target.checked)}
              className="h-4 w-4 rounded border-neutral-300 text-primary-600 focus:ring-primary-500"
            />
          </label>
        ))}
      </div>

      {/* DSAR requests */}
      <div className="space-y-3">
        <h4 className="text-sm font-medium text-neutral-700">Data requests</h4>
        {data.requests.length > 0 && (
          <ul className="divide-y divide-neutral-100 border border-neutral-100 rounded-md">
            {data.requests.map((r) => (
              <li key={r.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                <span className="capitalize text-neutral-700">
                  {r.request_type}
                  <span className="text-neutral-400 ml-2">{new Date(r.created_at).toLocaleDateString()}</span>
                </span>
                <span className="flex items-center gap-2">
                  {statusBadge(r.status)}
                  {(r.status === 'pending' || r.status === 'in_progress') && (
                    <button type="button" onClick={() => cancelRequest(r.id)}
                            className="text-xs text-neutral-500 hover:text-red-600">
                      Cancel
                    </button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}

        <textarea
          className={inputClass}
          rows={2}
          placeholder="Reason (optional) — helps the administrator fulfill your request"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
        <div className="flex flex-wrap gap-2">
          <button type="button" disabled={busy}
                  onClick={() => fileRequest('export')}
                  className="px-3 py-2 border border-neutral-300 rounded-md text-sm font-medium hover:bg-neutral-50 disabled:opacity-50">
            Request data export
          </button>
          <button type="button" disabled={busy}
                  onClick={() => fileRequest('erasure')}
                  className="px-3 py-2 border border-red-200 text-red-700 rounded-md text-sm font-medium hover:bg-red-50 disabled:opacity-50">
            Request erasure
          </button>
        </div>
      </div>

      {message && (
        <div className={`p-3 rounded-md text-sm border ${
          message.kind === 'ok'
            ? 'bg-green-50 border-green-200 text-green-700'
            : 'bg-red-50 border-red-200 text-red-700'
        }`}>
          {message.text}
        </div>
      )}
    </div>
  );
}
