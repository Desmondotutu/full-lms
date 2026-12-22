import { Fragment, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import {
  activityAnalyticsApi,
  formatDateTime,
  type StudentActivityRow,
} from '@/api/activityAnalytics';

/**
 * Course Activity table (P2 item 9, Blackboard G1): one row per student
 * with last course access, missed due dates, message/discussion counts,
 * current grade and at-risk alerts. Instructor-only — the API 403s a
 * learner, so mount this only for course staff (e.g. inside the course
 * Analytics tab, under the aggregate blocks).
 */

type SortKey = 'name' | 'last_access' | 'missed' | 'grade' | 'alerts';

function alertBadgeClass(rule: string): string {
  if (rule === 'inactive') return 'bg-amber-50 text-amber-800 border-amber-200';
  if (rule === 'missed_work') return 'bg-rose-50 text-rose-800 border-rose-200';
  return 'bg-purple-50 text-purple-800 border-purple-200';
}

export function StudentActivityTable({ offeringId }: { offeringId: number }) {
  const [sortKey, setSortKey] = useState<SortKey>('alerts');
  const [onlyAtRisk, setOnlyAtRisk] = useState(false);
  const [expanded, setExpanded] = useState<number | null>(null);

  const query = useQuery({
    queryKey: ['student-activity', offeringId],
    queryFn: async () => (await activityAnalyticsApi.studentActivity(offeringId)).data,
    enabled: !!offeringId,
  });

  const rows = useMemo(() => {
    const all = query.data?.students ?? [];
    const filtered = onlyAtRisk ? all.filter((r) => r.at_risk) : [...all];
    const by: Record<SortKey, (a: StudentActivityRow, b: StudentActivityRow) => number> = {
      name: (a, b) => a.student_name.localeCompare(b.student_name),
      last_access: (a, b) => (a.last_access_at ?? '').localeCompare(b.last_access_at ?? ''),
      missed: (a, b) => b.missed_count - a.missed_count,
      grade: (a, b) => (a.grade_percent ?? 101) - (b.grade_percent ?? 101),
      alerts: (a, b) => b.alerts.length - a.alerts.length,
    };
    return filtered.sort(by[sortKey]);
  }, [query.data, onlyAtRisk, sortKey]);

  if (query.isLoading) return <p className="text-sm text-neutral-500">Loading student activity…</p>;
  if (query.isError || !query.data) {
    return <p className="text-sm text-danger-700">Could not load student activity.</p>;
  }

  const { thresholds, at_risk_count } = query.data;

  return (
    <section className="rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="text-sm font-semibold text-neutral-800">Course Activity</h4>
          <p className="text-xs text-neutral-500">
            {at_risk_count} at risk · alerts: inactive &gt; {thresholds.inactivity_days} days,
            missed ≥ {thresholds.missed_threshold}, grade &lt; {thresholds.grade_below_percent}%
          </p>
        </div>
        <div className="flex items-center gap-3 text-xs text-neutral-600">
          <label className="flex items-center gap-1">
            <input
              type="checkbox"
              checked={onlyAtRisk}
              onChange={(e) => setOnlyAtRisk(e.target.checked)}
            />
            At risk only
          </label>
          <label>
            Sort
            <select
              value={sortKey}
              onChange={(e) => setSortKey(e.target.value as SortKey)}
              className="ml-1 rounded border border-neutral-300 px-2 py-1 text-xs"
            >
              <option value="alerts">Alerts</option>
              <option value="name">Name</option>
              <option value="last_access">Last access</option>
              <option value="missed">Missed due dates</option>
              <option value="grade">Grade</option>
            </select>
          </label>
        </div>
      </header>

      {rows.length === 0 ? (
        <p className="mt-2 text-xs text-neutral-500">
          {onlyAtRisk ? 'No students are at risk.' : 'No actively enrolled students.'}
        </p>
      ) : (
        <div className="mt-2 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="text-neutral-500">
                <th scope="col" className="py-1 pr-2 font-medium">Student</th>
                <th scope="col" className="py-1 pr-2 font-medium">Last access</th>
                <th scope="col" className="py-1 pr-2 font-medium">Missed</th>
                <th scope="col" className="py-1 pr-2 font-medium">Messages</th>
                <th scope="col" className="py-1 pr-2 font-medium">Posts</th>
                <th scope="col" className="py-1 pr-2 font-medium">Grade</th>
                <th scope="col" className="py-1 font-medium">Alerts</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100 text-neutral-800">
              {rows.map((row) => (
                <Fragment key={row.student_id}>
                  <tr className={row.at_risk ? 'bg-amber-50/40' : undefined}>
                    <td className="py-1.5 pr-2 font-medium">
                      {row.student_name}
                      {row.email ? (
                        <span className="block font-normal text-neutral-500">{row.email}</span>
                      ) : null}
                    </td>
                    <td className="py-1.5 pr-2">
                      {formatDateTime(row.last_access_at)}
                      {row.days_inactive !== null && row.days_inactive > 0 ? (
                        <span className="block text-neutral-500">
                          {row.days_inactive} day{row.days_inactive === 1 ? '' : 's'} inactive
                        </span>
                      ) : null}
                    </td>
                    <td className="py-1.5 pr-2 tabular-nums">
                      {row.missed_count > 0 ? (
                        <button
                          type="button"
                          className="text-rose-700 underline"
                          onClick={() =>
                            setExpanded(expanded === row.student_id ? null : row.student_id)
                          }
                        >
                          {row.missed_count}
                        </button>
                      ) : (
                        0
                      )}
                    </td>
                    <td className="py-1.5 pr-2 tabular-nums">{row.message_count}</td>
                    <td className="py-1.5 pr-2 tabular-nums">{row.discussion_post_count}</td>
                    <td className="py-1.5 pr-2 tabular-nums">
                      {row.grade_percent === null
                        ? '—'
                        : `${row.grade_percent}%${row.grade_letter ? ` (${row.grade_letter})` : ''}`}
                    </td>
                    <td className="py-1.5">
                      {row.alerts.length === 0 ? (
                        <span className="text-neutral-400">—</span>
                      ) : (
                        <span className="flex flex-wrap gap-1">
                          {row.alerts.map((alert) => (
                            <span
                              key={alert.rule}
                              className={`rounded-full border px-2 py-0.5 ${alertBadgeClass(alert.rule)}`}
                            >
                              {alert.label}
                            </span>
                          ))}
                        </span>
                      )}
                    </td>
                  </tr>
                  {expanded === row.student_id && row.missed.length > 0 ? (
                    <tr key={`${row.student_id}-missed`}>
                      <td colSpan={7} className="bg-neutral-50 px-3 py-2 text-neutral-700">
                        Missed due dates:{' '}
                        {row.missed
                          .map((m) => `${m.title} (due ${formatDateTime(m.due_at)})`)
                          .join(' · ')}
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
