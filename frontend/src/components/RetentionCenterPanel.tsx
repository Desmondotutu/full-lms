import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  activityAnalyticsApi,
  formatDateTime,
  type RetentionAlert,
} from '@/api/activityAnalytics';

/**
 * Retention Center (P2 item 9, Blackboard G3): at-risk alerts for one
 * offering with configurable thresholds. Opening the panel evaluates
 * the rules server-side; acknowledge/dismiss decisions persist across
 * re-evaluation while the condition holds, and alerts resolve
 * themselves when the student recovers. Instructor-only (API 403s
 * learners) — mount inside the course Analytics tab for staff.
 */

function statusClass(status: RetentionAlert['status']): string {
  if (status === 'active') return 'bg-rose-50 text-rose-800 border-rose-200';
  if (status === 'acknowledged') return 'bg-amber-50 text-amber-800 border-amber-200';
  return 'bg-neutral-100 text-neutral-600 border-neutral-200';
}

export function RetentionCenterPanel({ offeringId }: { offeringId: number }) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ['retention', offeringId],
    queryFn: async () => (await activityAnalyticsApi.retention(offeringId)).data,
    enabled: !!offeringId,
  });

  const [inactivityDays, setInactivityDays] = useState(7);
  const [missedThreshold, setMissedThreshold] = useState(1);
  const [gradeBelow, setGradeBelow] = useState(70);
  const [enabled, setEnabled] = useState(true);

  useEffect(() => {
    if (query.data) {
      setInactivityDays(query.data.thresholds.inactivity_days);
      setMissedThreshold(query.data.thresholds.missed_threshold);
      setGradeBelow(query.data.thresholds.grade_below_percent);
      setEnabled(query.data.thresholds.enabled);
    }
  }, [query.data]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['retention', offeringId] });
    void queryClient.invalidateQueries({ queryKey: ['student-activity', offeringId] });
  };

  const saveThresholds = useMutation({
    mutationFn: async () =>
      (
        await activityAnalyticsApi.updateRetentionThresholds(offeringId, {
          enabled,
          inactivity_days: inactivityDays,
          missed_threshold: missedThreshold,
          grade_below_percent: gradeBelow,
        })
      ).data,
    onSuccess: invalidate,
  });

  const alertAction = useMutation({
    mutationFn: async ({
      alertId,
      action,
    }: {
      alertId: number;
      action: 'acknowledge' | 'dismiss' | 'reopen';
    }) => (await activityAnalyticsApi.retentionAlertAction(offeringId, alertId, action)).data,
    onSuccess: invalidate,
  });

  if (query.isLoading) return <p className="text-sm text-neutral-500">Evaluating at-risk rules…</p>;
  if (query.isError || !query.data) {
    return <p className="text-sm text-danger-700">Could not load retention alerts.</p>;
  }

  const { alerts } = query.data;
  const active = alerts.filter((a) => a.status === 'active');

  return (
    <section className="rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="text-sm font-semibold text-neutral-800">Retention Center</h4>
          <p className="text-xs text-neutral-500">
            {active.length} active alert{active.length === 1 ? '' : 's'} ·{' '}
            {alerts.length} open · evaluated {formatDateTime(query.data.evaluated_at)}
          </p>
        </div>
      </header>

      <form
        className="mt-3 flex flex-wrap items-end gap-3 text-xs text-neutral-700"
        onSubmit={(e) => {
          e.preventDefault();
          saveThresholds.mutate();
        }}
      >
        <label className="flex items-center gap-1 pb-1.5">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />
          Rules enabled
        </label>
        <label>
          Inactive &gt; (days)
          <input
            type="number"
            min={0}
            value={inactivityDays}
            onChange={(e) => setInactivityDays(Number(e.target.value))}
            className="mt-0.5 block w-20 rounded border border-neutral-300 px-2 py-1"
          />
        </label>
        <label>
          Missed due dates ≥
          <input
            type="number"
            min={1}
            value={missedThreshold}
            onChange={(e) => setMissedThreshold(Number(e.target.value))}
            className="mt-0.5 block w-20 rounded border border-neutral-300 px-2 py-1"
          />
        </label>
        <label>
          Grade below (%)
          <input
            type="number"
            min={0}
            max={100}
            value={gradeBelow}
            onChange={(e) => setGradeBelow(Number(e.target.value))}
            className="mt-0.5 block w-20 rounded border border-neutral-300 px-2 py-1"
          />
        </label>
        <button
          type="submit"
          disabled={saveThresholds.isPending}
          className="rounded bg-primary-600 px-3 py-1.5 font-medium text-white disabled:opacity-50"
        >
          {saveThresholds.isPending ? 'Saving…' : 'Save & re-evaluate'}
        </button>
        {saveThresholds.isError ? (
          <span className="text-danger-700">Could not save thresholds.</span>
        ) : null}
      </form>

      {!query.data.enabled ? (
        <p className="mt-3 text-xs text-neutral-500">
          Retention rules are disabled for this course.
        </p>
      ) : alerts.length === 0 ? (
        <p className="mt-3 text-xs text-neutral-500">No students are at risk right now.</p>
      ) : (
        <ul className="mt-3 divide-y divide-neutral-100">
          {alerts.map((alert) => (
            <li key={alert.id} className="flex flex-wrap items-center gap-2 py-2 text-xs">
              <span className="font-medium text-neutral-800">{alert.student_name}</span>
              <span className={`rounded-full border px-2 py-0.5 ${statusClass(alert.status)}`}>
                {alert.rule_label} · {alert.status}
              </span>
              <span className="text-neutral-500">
                {String(alert.detail.label ?? '')} · since{' '}
                {formatDateTime(alert.first_triggered_at)}
              </span>
              <span className="ml-auto flex gap-1">
                {alert.status === 'active' ? (
                  <>
                    <button
                      type="button"
                      className="rounded border border-neutral-300 px-2 py-1 hover:bg-neutral-50"
                      disabled={alertAction.isPending}
                      onClick={() =>
                        alertAction.mutate({ alertId: alert.id, action: 'acknowledge' })
                      }
                    >
                      Acknowledge
                    </button>
                    <button
                      type="button"
                      className="rounded border border-neutral-300 px-2 py-1 hover:bg-neutral-50"
                      disabled={alertAction.isPending}
                      onClick={() =>
                        alertAction.mutate({ alertId: alert.id, action: 'dismiss' })
                      }
                    >
                      Dismiss
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className="rounded border border-neutral-300 px-2 py-1 hover:bg-neutral-50"
                    disabled={alertAction.isPending}
                    onClick={() => alertAction.mutate({ alertId: alert.id, action: 'reopen' })}
                  >
                    Reopen
                  </button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
