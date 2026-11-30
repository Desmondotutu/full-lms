import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { activityApi, calculationsApi } from '@/api/peerReview';
import { unpackList } from '@/api/pagination';

/**
 * Instructor analytics panel (Blackboard parity rows #51 + #67):
 * weekly course activity bars and formula-driven calculation columns.
 */
export function ActivityReport({
  offeringId,
  canView,
}: {
  offeringId: number;
  canView: boolean;
}) {
  const [open, setOpen] = useState(false);
  const queryClient = useQueryClient();

  const { data: report } = useQuery({
    queryKey: ['activity-report', offeringId],
    queryFn: async () => {
      const res = await activityApi.course(offeringId);
      return res.data;
    },
    enabled: open && canView,
  });

  const { data: columns } = useQuery({
    queryKey: ['calculation-columns', offeringId],
    queryFn: async () => {
      const res = await calculationsApi.list(offeringId);
      return res.data;
    },
    enabled: open && canView,
  });

  const createColumn = useMutation({
    mutationFn: ({ name, formula }: { name: string; formula: string }) =>
      calculationsApi.create({ offering: offeringId, name, formula }),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ['calculation-columns', offeringId],
      }),
  });

  if (!canView) return null;

  // The calculation-columns endpoint is paginated — unpacking handles both
  // the bare-array and {results} shapes. Treating the envelope as an array
  // crashed this panel with "(columns ?? []).map is not a function".
  const columnList = unpackList(columns);
  const weeks = report?.weeks ?? [];
  const maxActivity = Math.max(
    1,
    ...weeks.map(
      (w) =>
        Object.values(w.completions).reduce((a, b) => a + b, 0) +
        Object.values(w.submissions).reduce((a, b) => a + b, 0),
    ),
  );

  return (
    <div>
      <button
        onClick={() => setOpen(!open)}
        className="text-xs text-neutral-500 hover:text-primary-600 font-medium inline-flex items-center gap-1"
        aria-expanded={open}
      >
        <span aria-hidden="true">📈</span>
        {open ? 'Hide analytics' : 'Activity & calculations'}
      </button>

      {open && (
        <div className="mt-2 space-y-3 bg-white border border-neutral-200 rounded-md p-3">
          {/* Weekly activity */}
          <div>
            <p className="text-xs font-medium text-neutral-600 mb-2">
              Weekly activity (last 8 weeks)
            </p>
            {weeks.length === 0 ? (
              <p className="text-xs text-neutral-400">No data yet.</p>
            ) : (
              <div className="flex items-end gap-1.5 h-16">
                {weeks.map((w) => {
                  const total =
                    Object.values(w.completions).reduce((a, b) => a + b, 0) +
                    Object.values(w.submissions).reduce((a, b) => a + b, 0);
                  return (
                    <div
                      key={w.week}
                      className="flex-1 flex flex-col items-center gap-1"
                      title={`${w.week}: ${total} events`}
                    >
                      <div
                        className="w-full bg-primary-400 rounded-t"
                        style={{ height: `${(total / maxActivity) * 100}%`, minHeight: total > 0 ? 4 : 1 }}
                      />
                      <span className="text-[9px] text-neutral-400">
                        {w.week.slice(5)}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Calculation columns */}
          <div className="border-t border-neutral-100 pt-2">
            <p className="text-xs font-medium text-neutral-600 mb-1">
              Calculation columns
            </p>
            {columnList.length === 0 && (
              <p className="text-xs text-neutral-400">
                None yet — e.g. <code className="text-[10px]">[Midterm] * 0.4 + [Final] * 0.6</code>
              </p>
            )}
            {columnList.map((col) => (
              <div
                key={col.id}
                className="flex items-center justify-between text-xs py-0.5"
              >
                <span className="text-neutral-700">
                  {col.name}
                  <code className="ml-2 text-[10px] text-neutral-400">{col.formula}</code>
                </span>
                <button
                  onClick={() =>
                    calculationsApi.remove(col.id).then(() =>
                      queryClient.invalidateQueries({
                        queryKey: ['calculation-columns', offeringId],
                      }),
                    )
                  }
                  className="text-[11px] text-red-400 hover:text-red-600"
                >
                  Delete
                </button>
              </div>
            ))}
            <button
              onClick={() => {
                const name = window.prompt('Column name?');
                if (!name) return;
                const formula = window.prompt(
                  'Formula (e.g. [Midterm] * 0.4 + [Final] * 0.6)?',
                );
                if (!formula) return;
                createColumn.mutate({ name, formula });
              }}
              disabled={createColumn.isPending}
              className="text-[11px] text-primary-600 hover:text-primary-700 font-medium mt-1"
            >
              + New calculation column
            </button>
            {createColumn.isError && (
              <p className="text-[11px] text-red-500 mt-1">
                Invalid formula — use only numbers, + - * /, parentheses and
                [Component] references.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
