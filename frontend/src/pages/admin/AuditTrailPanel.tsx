/**
 * AuditTrailPanel — admin/compliance viewer for the immutable audit trail
 * (Unified Upgrade, Sprint 3 deliverable).
 *
 * - Filterable event list (action, actor email, severity).
 * - "Verify integrity" runs the tamper-evidence check against the chained
 *   hashes and reports linkage + payload status.
 * - Read-only by design: the API exposes no mutations.
 */
import { useCallback, useEffect, useState } from 'react';
import apiClient from '@/api/client';

interface AuditRow {
  id: number;
  timestamp: string;
  actor_email: string;
  actor_role: string;
  action: string;
  target_type: string;
  target_id: string;
  severity: 'info' | 'warning' | 'error' | 'critical';
  event_hash: string;
}

interface VerifyResult {
  valid: boolean;
  checked: number;
  broken_linkage: number[];
  unverified_payload: number[];
}

const inputClass =
  'px-3 py-2 border border-neutral-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent';

const SEVERITY_STYLES: Record<string, string> = {
  info: 'bg-neutral-100 text-neutral-700',
  warning: 'bg-amber-50 text-amber-800',
  error: 'bg-red-50 text-red-700',
  critical: 'bg-red-100 text-red-800 font-semibold',
};

export function AuditTrailPanel() {
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [actionFilter, setActionFilter] = useState('');
  const [actorFilter, setActorFilter] = useState('');
  // §1.2 / INCIDENT-RESPONSE-RUNBOOK §3 — the panel opens on the triage
  // view (warning/critical); "All" and single levels remain one click away.
  const [severityFilter, setSeverityFilter] = useState('warning,critical');

  const [verifying, setVerifying] = useState(false);
  const [verification, setVerification] = useState<VerifyResult | null>(null);

  const load = useCallback((targetPage: number) => {
    setLoading(true);
    setError(null);
    const params: Record<string, string> = { page: String(targetPage) };
    if (actionFilter.trim()) params.action = actionFilter.trim();
    if (actorFilter.trim()) params.actor_email = actorFilter.trim();
    if (severityFilter) params.severity = severityFilter;
    apiClient
      .get<{ results: AuditRow[]; total: number; page: number }>('/audit/events/', { params })
      .then((res) => {
        setRows(res.data.results);
        setTotal(res.data.total);
        setPage(res.data.page);
      })
      .catch((err) => {
        const status = err?.response?.status;
        setError(
          status === 403
            ? 'You need the audit.view permission to open the audit trail.'
            : 'Could not load the audit trail.',
        );
      })
      .finally(() => setLoading(false));
  }, [actionFilter, actorFilter, severityFilter]);

  useEffect(() => { load(1); }, [load]);

  const verify = async () => {
    setVerifying(true);
    setVerification(null);
    try {
      const res = await apiClient.get<VerifyResult>('/audit/events/verify/');
      setVerification(res.data);
    } catch {
      setError('Integrity check failed to run.');
    } finally {
      setVerifying(false);
    }
  };

  const pageSize = 50;
  const maxPage = Math.max(Math.ceil(total / pageSize), 1);

  return (
    <div>
      <div className="flex flex-wrap items-end gap-3 mb-4">
        <label className="text-sm">
          <span className="block text-xs font-medium text-neutral-600 mb-1">Action</span>
          <input
            className={inputClass}
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value)}
            placeholder="e.g. user.deactivated"
          />
        </label>
        <label className="text-sm">
          <span className="block text-xs font-medium text-neutral-600 mb-1">Actor email</span>
          <input
            className={inputClass}
            value={actorFilter}
            onChange={(e) => setActorFilter(e.target.value)}
            placeholder="name@…"
          />
        </label>
        <label className="text-sm">
          <span className="block text-xs font-medium text-neutral-600 mb-1">Severity</span>
          <select
            className={inputClass}
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
          >
            <option value="warning,critical">Warning &amp; critical (triage)</option>
            <option value="">All</option>
            <option value="info">Info</option>
            <option value="warning">Warning</option>
            <option value="error">Error</option>
            <option value="critical">Critical</option>
          </select>
        </label>
        <button
          onClick={verify}
          disabled={verifying}
          className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50"
        >
          {verifying ? 'Verifying…' : 'Verify integrity'}
        </button>
      </div>

      {verification && (
        <div
          role="status"
          className={`mb-4 p-3 text-sm rounded-md border ${
            verification.valid
              ? 'bg-green-50 border-green-200 text-green-800'
              : 'bg-red-50 border-red-200 text-red-800'
          }`}
        >
          {verification.valid
            ? `Chain intact — ${verification.checked} events verified (linkage + payload hashes).`
            : `TAMPERING DETECTED — ${verification.checked} events checked; ` +
              `broken linkage: [${verification.broken_linkage.join(', ') || '—'}]; ` +
              `modified payloads: [${verification.unverified_payload.join(', ') || '—'}].`}
        </div>
      )}

      {error && (
        <div role="alert" className="mb-4 p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
          {error}
        </div>
      )}

      {loading ? (
        <p className="text-sm text-neutral-500">Loading audit trail…</p>
      ) : rows.length === 0 ? (
        <p className="text-sm text-neutral-500">No audit events match the current filters.</p>
      ) : (
        <>
          <div className="overflow-x-auto border border-neutral-200 rounded-lg bg-white">
            <table className="w-full text-sm">
              <thead className="bg-neutral-50 border-b border-neutral-200">
                <tr>
                  <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">When</th>
                  <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Actor</th>
                  <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Action</th>
                  <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Target</th>
                  <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Severity</th>
                  <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Hash</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-100">
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td className="px-3 py-2 text-neutral-600 whitespace-nowrap">
                      {new Date(row.timestamp).toLocaleString()}
                    </td>
                    <td className="px-3 py-2 text-neutral-800">
                      <div className="truncate max-w-[16rem]">{row.actor_email}</div>
                      <div className="text-xs text-neutral-400">{row.actor_role}</div>
                    </td>
                    <td className="px-3 py-2 font-mono text-xs text-neutral-800">{row.action}</td>
                    <td className="px-3 py-2 text-neutral-600">
                      {row.target_type}/{row.target_id}
                    </td>
                    <td className="px-3 py-2">
                      <span className={`px-2 py-0.5 rounded-full text-xs ${SEVERITY_STYLES[row.severity] ?? ''}`}>
                        {row.severity}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-xs text-neutral-400" title={row.event_hash}>
                      {row.event_hash.slice(0, 10)}…
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between mt-3 text-sm text-neutral-600">
            <span>
              {total} events · page {page} of {maxPage}
            </span>
            <div className="flex gap-2">
              <button
                onClick={() => load(page - 1)}
                disabled={page <= 1}
                className="px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 disabled:opacity-40"
              >
                Previous
              </button>
              <button
                onClick={() => load(page + 1)}
                disabled={page >= maxPage}
                className="px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
