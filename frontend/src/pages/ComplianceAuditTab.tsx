/**
 * Audit readiness (Phase 2, Sprint 12 — Part V/VI).
 *
 * One screen for the question an inspector asks: *who can we hand over
 * today, and what is missing for everyone else?* The matrix is per pilot ×
 * per authority, with the gaps named, and each row carries the export links
 * for the package itself.
 *
 * Read-only by design: the readiness verdict comes from the same service the
 * inspector's PDF is rendered from, so the screen can never disagree with
 * the document.
 */
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { auditReadinessApi, type ReadinessRow } from '@/api/auditReadiness';

export function ComplianceAuditTab({
  canRead,
  canExport,
}: {
  canRead: boolean;
  canExport: boolean;
}) {
  const [selected, setSelected] = useState<ReadinessRow | null>(null);
  const [authorityFilter, setAuthorityFilter] = useState<string>('');

  const matrixQuery = useQuery({
    queryKey: ['aviation-audit-readiness', authorityFilter],
    queryFn: async () =>
      (await auditReadinessApi.matrix(authorityFilter ? [authorityFilter] : undefined))
        .data,
    enabled: canRead,
  });

  if (!canRead) {
    return (
      <p className="rounded-lg bg-neutral-50 p-4 text-sm text-neutral-700">
        The readiness matrix needs <code>audit.view</code>. Ask an institution admin or
        auditor for access — you can still export your own training record from
        your profile.
      </p>
    );
  }

  const matrix = matrixQuery.data;

  return (
    <section aria-label="Audit readiness" className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          Authority
          <select
            value={authorityFilter}
            onChange={(e) => {
              setAuthorityFilter(e.target.value);
              setSelected(null);
            }}
            className="mt-1 block rounded border px-2 py-1.5"
          >
            <option value="">All authorities</option>
            {(matrix?.authorities ?? []).map((authority) => (
              <option key={authority.code} value={authority.code}>
                {authority.name}
              </option>
            ))}
          </select>
        </label>
        {matrix && (
          <p className="text-sm text-neutral-700">
            {matrix.summary.students} pilot(s) · {matrix.summary.complete_anywhere}{' '}
            ready for at least one authority · {matrix.summary.with_blockers} with
            gaps
          </p>
        )}
      </div>

      {matrixQuery.isLoading ? (
        <p className="text-sm text-neutral-600">Assembling the readiness matrix…</p>
      ) : !matrix || matrix.students.length === 0 ? (
        <p className="text-sm text-neutral-600">
          No active pilots on file — nothing to hand an inspector.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-left text-sm">
            <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
              <tr>
                <th className="px-3 py-2">Pilot</th>
                <th className="px-3 py-2">Hours</th>
                <th className="px-3 py-2">Ready for</th>
                <th className="px-3 py-2">Gaps</th>
                <th className="px-3 py-2"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {matrix.students.map((row) => {
                const gapAuthorities = Object.entries(row.authorities).filter(
                  ([, value]) => !value.complete,
                );
                return (
                  <tr key={row.student_id} className="border-t">
                    <td className="px-3 py-2">{row.name}</td>
                    <td className="px-3 py-2">{row.hours_total}</td>
                    <td className="px-3 py-2">
                      {row.ready_for.length === 0 ? (
                        <span className="rounded bg-red-100 px-2 py-0.5 text-xs text-red-800">
                          none
                        </span>
                      ) : (
                        row.ready_for.map((code) => (
                          <span
                            key={code}
                            className="mr-1 rounded bg-green-100 px-2 py-0.5 text-xs text-green-800"
                          >
                            {code}
                          </span>
                        ))
                      )}
                    </td>
                    <td className="px-3 py-2 text-xs text-neutral-600">
                      {selected?.student_id === row.student_id
                        ? gapAuthorities
                            .map(([code, value]) => `${code}: ${value.gaps.join(', ')}`)
                            .join(' · ')
                        : `${gapAuthorities.length} authority gap(s)`}
                    </td>
                    <td className="px-3 py-2">
                      <button
                        onClick={() =>
                          setSelected(selected?.student_id === row.student_id ? null : row)
                        }
                        className="text-xs text-blue-700 underline"
                      >
                        {selected?.student_id === row.student_id ? 'Hide' : 'Detail'}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {selected && (
        <div className="rounded-lg border p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-base font-semibold text-neutral-900">
              {selected.name} — package export
            </h3>
            <p className="text-xs text-neutral-600">
              {canExport
                ? 'The package contains licence numbers, medical references and flight hours: personal data.'
                : 'Exporting a package for another pilot needs audit.export (auditor). You can read the whole readiness picture here.'}
            </p>
          </div>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
                <tr>
                  <th className="px-3 py-2">Authority</th>
                  <th className="px-3 py-2">Progress</th>
                  <th className="px-3 py-2">Missing</th>
                  {canExport && <th className="px-3 py-2">Export</th>}
                </tr>
              </thead>
              <tbody>
                {Object.entries(selected.authorities).map(([code, value]) => (
                  <tr key={code} className="border-t">
                    <td className="px-3 py-2">
                      {code}
                      <span className="block text-xs text-neutral-500">{value.rules}</span>
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`rounded px-2 py-0.5 text-xs ${
                          value.complete
                            ? 'bg-green-100 text-green-800'
                            : 'bg-amber-100 text-amber-800'
                        }`}
                      >
                        {value.met}/{value.total} · {value.percent}%
                      </span>
                    </td>
                    <td className="px-3 py-2 text-xs text-neutral-600">
                      {value.gaps.length ? value.gaps.join(', ') : 'nothing missing'}
                    </td>
                    {canExport && (
                      <td className="px-3 py-2">
                        <div className="flex gap-2">
                          <a
                            href={auditReadinessApi.exportUrl(selected.student_id, code, 'pdf')}
                            className="rounded border px-2 py-1 text-xs"
                          >
                            PDF
                          </a>
                          <a
                            href={auditReadinessApi.exportUrl(selected.student_id, code, 'json')}
                            className="rounded border px-2 py-1 text-xs"
                          >
                            JSON
                          </a>
                        </div>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}
