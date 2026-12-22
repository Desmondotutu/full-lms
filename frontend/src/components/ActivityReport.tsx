import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { activityApi, calculationsApi } from '@/api/peerReview';
import { componentsApi, gradeCategoriesApi } from '@/api/gradebook';
import { FormulaBuilder } from '@/components/gradebook/FormulaBuilder';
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
  const [showBuilder, setShowBuilder] = useState(false);
  const [columnName, setColumnName] = useState('');
  const [columnFormula, setColumnFormula] = useState('');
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

  const { data: components } = useQuery({
    queryKey: ['assessment-components', String(offeringId)],
    queryFn: async () =>
      unpackList(
        (await componentsApi.list({ offering_id: String(offeringId) })).data,
      ),
    enabled: open && canView,
  });
  const { data: categories } = useQuery({
    queryKey: ['grade-categories', offeringId],
    queryFn: async () =>
      unpackList((await gradeCategoriesApi.list(offeringId)).data),
    enabled: open && canView,
  });

  const createColumn = useMutation({
    mutationFn: ({ name, formula }: { name: string; formula: string }) =>
      calculationsApi.create({ offering: offeringId, name, formula }),
    onSuccess: () => {
      setShowBuilder(false);
      setColumnName('');
      setColumnFormula('');
      queryClient.invalidateQueries({
        queryKey: ['calculation-columns', offeringId],
      });
      queryClient.invalidateQueries({ queryKey: ['scoring-grid'] });
    },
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
            {!showBuilder ? (
              <button
                onClick={() => setShowBuilder(true)}
                className="text-[11px] text-primary-600 hover:text-primary-700 font-medium mt-1"
              >
                + New calculation column
              </button>
            ) : (
              <div className="mt-2 space-y-2 rounded-md border border-neutral-200 p-3">
                <label className="block">
                  <span className="text-xs font-medium text-neutral-700">
                    Column name
                  </span>
                  <input
                    className="input mt-1"
                    value={columnName}
                    onChange={(e) => setColumnName(e.target.value)}
                    placeholder="e.g. Best of quizzes"
                  />
                </label>
                <FormulaBuilder
                  value={columnFormula}
                  onChange={setColumnFormula}
                  items={components ?? []}
                  categories={categories ?? []}
                />
                <div className="flex items-center gap-2">
                  <button
                    onClick={() =>
                      createColumn.mutate({
                        name: columnName,
                        formula: columnFormula,
                      })
                    }
                    disabled={
                      !columnName || !columnFormula || createColumn.isPending
                    }
                    className="rounded-md bg-primary-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-700 disabled:opacity-50"
                  >
                    {createColumn.isPending ? 'Creating…' : 'Create column'}
                  </button>
                  <button
                    onClick={() => setShowBuilder(false)}
                    className="text-xs font-medium text-neutral-600 hover:text-neutral-800"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
            {createColumn.isError && (
              <p className="text-[11px] text-red-500 mt-1">
                Invalid formula — references must be existing items or
                categories; AVG/MIN/MAX/SUM are available.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
