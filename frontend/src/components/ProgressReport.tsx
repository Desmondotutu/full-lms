import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { progressReportsApi } from '@/api/contentDelivery';
import type { ProgressMatrix, ProgressMatrixRow } from '@/types/models';

/**
 * Instructor "Student progress" panel (Blackboard Ultra parity, gap-analysis
 * row #49): a student × content-item grid per offering, with completion
 * counts and progress-cell states.
 */
export function ProgressReport({
  offeringId,
  canView,
}: {
  offeringId: number;
  canView: boolean;
}) {
  const [open, setOpen] = useState(false);

  const { data, isLoading, isError } = useQuery({
    queryKey: ['progress-matrix', offeringId],
    queryFn: async () => {
      const res = await progressReportsApi.offering(offeringId);
      return res.data;
    },
    enabled: open && canView,
  });

  if (!canView) return null;

  const matrix = (data ?? null) as ProgressMatrix | null;

  return (
    <div>
      <button
        onClick={() => setOpen(!open)}
        className="text-xs text-neutral-500 hover:text-primary-600 font-medium inline-flex items-center gap-1"
        aria-expanded={open}
      >
        <span aria-hidden="true">📊</span>
        {open ? 'Hide progress report' : 'Progress report'}
      </button>

      {open && (
        <div className="mt-2 bg-white border border-neutral-200 rounded-md p-3">
          {isLoading && (
            <p className="text-xs text-neutral-400 animate-pulse">Loading progress…</p>
          )}
          {isError && (
            <p className="text-xs text-red-500">
              Could not load the progress report.
            </p>
          )}
          {matrix && matrix.items.length === 0 && (
            <p className="text-xs text-neutral-400">
              No published content yet — publish modules and items to track progress.
            </p>
          )}
          {matrix && matrix.items.length > 0 && matrix.rows.length === 0 && (
            <p className="text-xs text-neutral-400">
              No actively enrolled students yet.
            </p>
          )}
          {matrix && matrix.items.length > 0 && matrix.rows.length > 0 && (
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs">
                <thead>
                  <tr className="border-b border-neutral-200">
                    <th className="text-left py-1.5 pr-3 font-medium text-neutral-500">
                      Student
                    </th>
                    {matrix.items.map((item) => (
                      <th
                        key={item.id}
                        className="py-1.5 px-2 font-medium text-neutral-500 text-left whitespace-nowrap"
                        title={`${item.module} — ${item.title}`}
                      >
                        {item.title.length > 18
                          ? `${item.title.slice(0, 17)}…`
                          : item.title}
                      </th>
                    ))}
                    <th className="py-1.5 px-2 font-medium text-neutral-500 whitespace-nowrap">
                      Done
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {matrix.rows.map((row: ProgressMatrixRow) => (
                    <tr key={row.enrollment_id} className="border-b border-neutral-50">
                      <td className="py-1.5 pr-3 text-neutral-700 whitespace-nowrap">
                        {row.student_name}
                      </td>
                      {row.cells.map((cell, idx) => (
                        <td key={idx} className="py-1.5 px-2">
                          <ProgressCell state={cell} />
                        </td>
                      ))}
                      <td className="py-1.5 px-2 text-neutral-500 whitespace-nowrap">
                        {row.completed}/{row.total}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ProgressCell({ state }: { state: 'not_started' | 'started' | 'completed' }) {
  if (state === 'completed') {
    return (
      <span
        className="inline-flex w-4 h-4 rounded-full bg-green-500 text-white items-center justify-center"
        title="Completed"
        aria-label="Completed"
      >
        <svg className="w-2.5 h-2.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" />
        </svg>
      </span>
    );
  }
  if (state === 'started') {
    return (
      <span
        className="inline-flex w-4 h-4 rounded-full border-2 border-primary-400 items-center justify-center"
        title="Started"
        aria-label="Started"
      >
        <span className="w-1.5 h-1.5 rounded-full bg-primary-400" />
      </span>
    );
  }
  return (
    <span
      className="inline-block w-4 h-4 rounded-full border border-neutral-200"
      title="Not started"
      aria-label="Not started"
    />
  );
}
