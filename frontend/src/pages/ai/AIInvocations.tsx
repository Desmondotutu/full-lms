/**
 * AI invocation log (Phase 2, Sprint 12 — §3.8, A16).
 *
 * The read-only record of every AI call: who, which feature, which provider
 * and region, when, what was redacted, and the hash that chains the row to
 * the one before it. The header carries the three answers an auditor asks
 * for — is the chain intact, how much ran locally, and what did it cost.
 *
 * Nothing here can be edited or deleted: the API is read-only and the model
 * refuses updates, so the screen deliberately offers filters, verification
 * and export only.
 */
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { aiGovernanceApi, type AIInvocation } from '@/api/aiGovernance';
import { unpackList } from '@/api/pagination';

const STATUS_STYLE: Record<string, string> = {
  completed: 'bg-green-100 text-green-800',
  failed: 'bg-red-100 text-red-800',
  refused: 'bg-amber-100 text-amber-800',
};

/**
 * "email×1, phone×2" from whatever shape the stored redaction payload has.
 * Rows written before the summary fields existed carry only the per-label
 * list, so both shapes have to render.
 */
function redactionSummary(row: AIInvocation): string {
  const payload = row.redactions ?? ({} as AIInvocation['redactions']);
  const labels = payload.labels ?? (payload.redactions ?? []).map((r) => r.label);
  if (!payload.total && !labels.length) return '—';
  return labels.map((label) => `${label}×${payload.total ?? ''}`).join(', ');
}

export function AIInvocationsTab({ canExport }: { canExport: boolean }) {
  const [filters, setFilters] = useState({ provider: '', status: '', feature: '', selfHosted: '' });

  const params: Record<string, string> = { page_size: '100' };
  if (filters.provider) params.provider = filters.provider;
  if (filters.status) params.status = filters.status;
  if (filters.feature) params.feature = filters.feature;
  if (filters.selfHosted) params.self_hosted = filters.selfHosted;

  const logQuery = useQuery({
    queryKey: ['ai-invocations', filters],
    queryFn: async () => unpackList((await aiGovernanceApi.invocations.list(params)).data),
  });
  const reportQuery = useQuery({
    queryKey: ['ai-invocations-report'],
    queryFn: async () => (await aiGovernanceApi.invocations.report()).data,
    enabled: canExport,
  });

  const rows = (logQuery.data ?? []) as AIInvocation[];
  const report = reportQuery.data;

  return (
    <section aria-label="AI invocation log" className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          Provider
          <select
            value={filters.provider}
            onChange={(e) => setFilters({ ...filters, provider: e.target.value })}
            className="mt-1 block rounded border px-2 py-1.5"
          >
            <option value="">All</option>
            {(report?.by_provider
              ? Object.keys(report.by_provider).map((p) => p.split('/')[0])
              : ['ollama', 'vllm', 'lmstudio', 'openai', 'anthropic']
            ).map((provider) => (
              <option key={provider} value={provider}>{provider}</option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          Status
          <select
            value={filters.status}
            onChange={(e) => setFilters({ ...filters, status: e.target.value })}
            className="mt-1 block rounded border px-2 py-1.5"
          >
            <option value="">All</option>
            <option value="completed">completed</option>
            <option value="failed">failed</option>
            <option value="refused">refused by policy</option>
          </select>
        </label>
        <label className="text-sm">
          Hosting
          <select
            value={filters.selfHosted}
            onChange={(e) => setFilters({ ...filters, selfHosted: e.target.value })}
            className="mt-1 block rounded border px-2 py-1.5"
          >
            <option value="">All</option>
            <option value="true">self-hosted</option>
            <option value="false">hosted</option>
          </select>
        </label>
        <label className="text-sm">
          Feature
          <input
            value={filters.feature}
            onChange={(e) => setFilters({ ...filters, feature: e.target.value })}
            placeholder="writing_scoring"
            className="mt-1 block rounded border px-2 py-1.5"
          />
        </label>
        {canExport && (
          <a
            href={aiGovernanceApi.invocations.exportUrl(params)}
            className="rounded-lg border px-3 py-2 text-sm"
          >
            Export CSV
          </a>
        )}
      </div>

      {report && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Stat
            label="Calls"
            value={String(report.total)}
            hint={Object.entries(report.by_status)
              .map(([status, n]) => `${status} ${n}`)
              .join(' · ')}
          />
          <Stat
            label="Self-hosted share"
            value={`${report.self_hosted_share}%`}
            hint={Object.entries(report.by_region)
              .map(([region, n]) => `${region} ${n}`)
              .join(' · ')}
          />
          <Stat
            label="Redacted PII"
            value={String(Object.values(report.redactions).reduce((a, b) => a + b, 0))}
            hint={Object.entries(report.redactions)
              .map(([label, n]) => `${label} ${n}`)
              .join(' · ') || 'nothing redacted'}
          />
          <Stat
            label="Hash chain"
            value={report.chain.valid ? 'intact' : 'BROKEN'}
            hint={
              report.chain.valid
                ? `${report.chain.checked} row(s) verified`
                : `row #${report.chain.broken_at}: ${report.chain.reason}`
            }
          />
        </div>
      )}
      {!canExport && (
        <p className="rounded-lg bg-neutral-50 p-3 text-sm text-neutral-600">
          The summary, the chain check and the CSV export need <code>audit.export</code>{' '}
          (platform admin). You can still read every row below.
        </p>
      )}

      {logQuery.isLoading ? (
        <p className="text-sm text-neutral-600">Loading the invocation log…</p>
      ) : rows.length === 0 ? (
        <p className="text-sm text-neutral-600">
          No AI calls recorded yet. Every evaluation writes a row here — successes,
          failures and policy refusals alike.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-left text-sm">
            <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
              <tr>
                <th className="px-3 py-2">When</th>
                <th className="px-3 py-2">Feature</th>
                <th className="px-3 py-2">Provider / model</th>
                <th className="px-3 py-2">Region</th>
                <th className="px-3 py-2">Actor</th>
                <th className="px-3 py-2">Tokens</th>
                <th className="px-3 py-2">Redacted</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Entry hash</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-t">
                  <td className="px-3 py-2 whitespace-nowrap">
                    {new Date(row.created_at).toLocaleString(undefined, {
                      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
                    })}
                  </td>
                  <td className="px-3 py-2">{row.feature || '—'}</td>
                  <td className="px-3 py-2 font-mono text-xs">
                    {row.provider}/{row.model}
                    {row.self_hosted && (
                      <span className="ml-1 rounded bg-neutral-100 px-1 text-neutral-700">
                        local
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">{row.region}</td>
                  <td className="px-3 py-2 text-xs text-neutral-600">
                    {row.actor_email || 'system'}
                  </td>
                  <td className="px-3 py-2">
                    {row.input_tokens} / {row.output_tokens}
                  </td>
                  <td className="px-3 py-2 text-xs">{redactionSummary(row)}</td>
                  <td className="px-3 py-2">
                    <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[row.status] ?? ''}`}>
                      {row.status}
                    </span>
                  </td>
                  <td className="px-3 py-2 font-mono text-xs text-neutral-500">
                    {row.entry_hash.slice(0, 12)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <p className="text-xs text-neutral-500">
        Append-only: rows cannot be edited or deleted through the API or the ORM, and
        the hash chain makes a silent edit detectable.
      </p>
    </section>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className="rounded-lg border p-3">
      <p className="text-xs uppercase tracking-wide text-neutral-500">{label}</p>
      <p className="text-lg font-semibold text-neutral-900">{value}</p>
      <p className="text-xs text-neutral-500">{hint}</p>
    </div>
  );
}
