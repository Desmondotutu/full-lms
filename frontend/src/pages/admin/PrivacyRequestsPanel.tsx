/**
 * PrivacyRequestsPanel — admin review of data subject requests (GDPR/FERPA).
 * Approval executes the request immediately: export writes the DSAR
 * document; erasure anonymizes the subject.
 */
import { useCallback, useEffect, useState } from 'react';
import apiClient from '@/api/client';

interface RequestRow {
  id: number;
  request_type: string;
  status: string;
  reason: string;
  created_at: string;
  reviewed_at: string | null;
  review_note: string;
  completed_at: string | null;
  result_available: boolean;
  user?: { id: number; email: string; name: string };
}

const inputClass =
  'w-full px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent';

/** One queue holds every student-data request type. */
const TYPE_LABELS: Record<string, string> = {
  export: 'Data export (DSAR access)',
  education_record: 'Education record export (FERPA)',
  erasure: 'Erasure / right to be forgotten',
};

export function PrivacyRequestsPanel() {
  const [rows, setRows] = useState<RequestRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [noteFor, setNoteFor] = useState<number | null>(null);
  const [note, setNote] = useState('');
  const [message, setMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    apiClient.get<RequestRow[]>('/privacy/requests/')
      .then((res) => setRows(res.data))
      .catch(() => setMessage({ kind: 'err', text: 'Could not load requests.' }))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  const review = async (id: number, action: 'approve' | 'reject', requestType: string) => {
    if (action === 'approve' &&
        requestType === 'erasure' &&
        !window.confirm('Approving an erasure permanently anonymizes the user (academic records are retained with a redacted identity). Continue?')) {
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const res = await apiClient.post(`/privacy/requests/${id}/review/`, { action, note });
      const status = res.data?.status;
      setMessage({
        kind: 'ok',
        text: status === 'completed'
          ? (res.data.summary?.erased_email
              ? `Erasure completed — subject anonymized as ${res.data.summary.erased_email}.`
              : 'Export completed — document saved for out-of-band delivery.')
          : 'Request rejected.',
      });
      setNote(''); setNoteFor(null);
      load();
    } catch (err: any) {
      setMessage({ kind: 'err', text: err?.response?.data?.detail || 'Review failed.' });
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return <div className="text-neutral-500 text-sm animate-pulse p-6">Loading requests…</div>;
  }

  const badge = (s: string) => {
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
    <div className="max-w-3xl space-y-4">
      <div className="bg-white border border-neutral-200 rounded-lg p-6">
        <h3 className="text-base font-semibold text-neutral-900 mb-1">Data subject requests</h3>
        <p className="text-sm text-neutral-500 mb-4">
          GDPR / FERPA requests filed by users. Approving an export generates a
          data document for delivery; approving an erasure anonymizes the
          subject while retaining academic records.
        </p>

        {rows.length === 0 && (
          <p className="text-sm text-neutral-500">No requests filed yet.</p>
        )}

        <ul className="divide-y divide-neutral-100">
          {rows.map((r) => (
            <li key={r.id} className="py-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-neutral-900">
                    <span>{TYPE_LABELS[r.request_type] ?? r.request_type}</span>
                    {' — '}{r.user?.name || r.user?.email || `user #${r.user?.id ?? '?'}`}
                  </p>
                  <p className="text-xs text-neutral-500">
                    {r.user?.email} · filed {new Date(r.created_at).toLocaleString()}
                  </p>
                  {r.reason && <p className="text-sm text-neutral-600 mt-1">“{r.reason}”</p>}
                  {r.review_note && (
                    <p className="text-xs text-neutral-500 mt-1">Review note: {r.review_note}</p>
                  )}
                  {r.status === 'completed' && r.result_available && (
                    <p className="text-xs text-green-700 mt-1">
                      Document ready — deliver out-of-band, then wipe from the server.
                    </p>
                  )}
                </div>
                <div className="flex flex-col items-end gap-2 flex-shrink-0">
                  {badge(r.status)}
                  {(r.status === 'pending' || r.status === 'in_progress') && (
                    <div className="flex gap-2">
                      <button type="button" disabled={busy}
                              onClick={() => review(r.id, 'approve', r.request_type)}
                              className="px-3 py-1.5 text-xs font-medium text-white bg-green-600 rounded-md hover:bg-green-700 disabled:opacity-50">
                        Approve
                      </button>
                      <button type="button" disabled={busy}
                              onClick={() => setNoteFor(noteFor === r.id ? null : r.id)}
                              className="px-3 py-1.5 text-xs font-medium border border-neutral-300 rounded-md hover:bg-neutral-50">
                        Reject…
                      </button>
                    </div>
                  )}
                </div>
              </div>

              {noteFor === r.id && (
                <div className="mt-3 space-y-2">
                  <textarea className={inputClass} rows={2} autoFocus
                            placeholder="Note to the subject (optional) — e.g. why the request is declined"
                            value={note} onChange={(e) => setNote(e.target.value)} />
                  <div className="flex gap-2">
                    <button type="button" disabled={busy}
                            onClick={() => review(r.id, 'reject', r.request_type)}
                            className="px-3 py-1.5 text-xs font-medium text-white bg-red-600 rounded-md hover:bg-red-700 disabled:opacity-50">
                      Confirm rejection
                    </button>
                    <button type="button" onClick={() => setNoteFor(null)}
                            className="px-3 py-1.5 text-xs font-medium border border-neutral-300 rounded-md hover:bg-neutral-50">
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </li>
          ))}
        </ul>

        {message && (
          <div className={`mt-4 p-3 rounded-md text-sm border ${
            message.kind === 'ok'
              ? 'bg-green-50 border-green-200 text-green-700'
              : 'bg-red-50 border-red-200 text-red-700'
          }`}>
            {message.text}
          </div>
        )}
      </div>
    </div>
  );
}
