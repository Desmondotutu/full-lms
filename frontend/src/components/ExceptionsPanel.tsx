import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import {
  assessmentExceptionsApi,
  assessmentsApi,
} from '@/api/assessment';
import { unpackList } from '@/api/pagination';
import type { AssessmentException } from '@/api/assessment';
import type { Assessment } from '@/types/assessment';

/**
 * Per-student assessment exceptions panel (gap-analysis row #61):
 * grant extra attempts or personal results-release windows, without
 * changing the assessment for the whole class.
 */
export function ExceptionsPanel({ offeringId }: { offeringId: number }) {
  const queryClient = useQueryClient();
  const [assessmentId, setAssessmentId] = useState<number | null>(null);
  const [studentId, setStudentId] = useState('');
  const [extraAttempts, setExtraAttempts] = useState('1');
  const [showResultsAt, setShowResultsAt] = useState('');
  const [hideResultsAt, setHideResultsAt] = useState('');
  const [reason, setReason] = useState('');
  const [editingId, setEditingId] = useState<number | null>(null);

  const { data: assessmentsResp } = useQuery({
    queryKey: ['assessments', 'offering', offeringId],
    queryFn: async () => {
      const res = await assessmentsApi.list({
        course_offering: String(offeringId),
      });
      return res.data;
    },
  });
  const assessments = unpackList(assessmentsResp) as Assessment[];

  const { data: exceptionsResp, isLoading } = useQuery({
    queryKey: ['assessment-exceptions', assessmentId],
    queryFn: async () => {
      const res = await assessmentExceptionsApi.list(
        assessmentId ? { assessment: String(assessmentId) } : undefined,
      );
      return res.data;
    },
  });
  const exceptions = unpackList(exceptionsResp) as AssessmentException[];

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['assessment-exceptions'] });
  };

  const upsert = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      editingId
        ? assessmentExceptionsApi.update(editingId, payload)
        : assessmentExceptionsApi.create(payload as never),
    onSuccess: () => {
      invalidate();
      setEditingId(null);
      setStudentId('');
      setExtraAttempts('1');
      setShowResultsAt('');
      setHideResultsAt('');
      setReason('');
    },
    meta: { toast: { success: 'Exception saved.' } },
  });

  const remove = useMutation({
    mutationFn: assessmentExceptionsApi.remove,
    onSuccess: invalidate,
    meta: { toast: { success: 'Exception removed.' } },
  });

  const submit = () => {
    if (!assessmentId) return;
    const payload: Record<string, unknown> = {
      assessment: assessmentId,
      student: Number(studentId),
      extra_attempts: Number(extraAttempts) || 0,
      reason,
    };
    if (showResultsAt) payload.show_results_at = showResultsAt;
    if (hideResultsAt) payload.hide_results_at = hideResultsAt;
    upsert.mutate(payload);
  };

  const inputCls =
    'w-full border border-neutral-300 rounded-md px-2 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-primary-500';

  return (
    <div className="border border-neutral-200 rounded-lg bg-white">
      <div className="px-4 py-3 border-b border-neutral-100">
        <h3 className="text-sm font-semibold text-neutral-900">
          Assessment exceptions
        </h3>
        <p className="text-xs text-neutral-500">
          Grant individual students extra attempts or personal results windows.
        </p>
      </div>

      <div className="px-4 py-3 space-y-3">
        <label className="text-xs text-neutral-600 block">
          Assessment
          <select
            value={assessmentId ?? ''}
            onChange={(e) => setAssessmentId(e.target.value ? Number(e.target.value) : null)}
            className={inputCls}
          >
            <option value="">Choose an assessment…</option>
            {assessments.map((a) => (
              <option key={a.id} value={a.id}>
                {a.title}
              </option>
            ))}
          </select>
        </label>

        {assessmentId && (
          <>
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs text-neutral-600">
                Student ID
                <input
                  value={studentId}
                  onChange={(e) => setStudentId(e.target.value)}
                  placeholder="e.g. 1042"
                  className={inputCls}
                />
              </label>
              <label className="text-xs text-neutral-600">
                Extra attempts
                <input
                  type="number"
                  min={0}
                  value={extraAttempts}
                  onChange={(e) => setExtraAttempts(e.target.value)}
                  className={inputCls}
                />
              </label>
              <label className="text-xs text-neutral-600">
                Show results at
                <input
                  type="datetime-local"
                  value={showResultsAt}
                  onChange={(e) => setShowResultsAt(e.target.value)}
                  className={inputCls}
                />
              </label>
              <label className="text-xs text-neutral-600">
                Hide results at
                <input
                  type="datetime-local"
                  value={hideResultsAt}
                  onChange={(e) => setHideResultsAt(e.target.value)}
                  className={inputCls}
                />
              </label>
              <label className="text-xs text-neutral-600 col-span-2">
                Reason (internal note)
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  className={inputCls}
                />
              </label>
            </div>
            <button
              onClick={submit}
              disabled={upsert.isPending || !studentId}
              className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 disabled:opacity-50"
            >
              {editingId ? 'Update exception' : 'Grant exception'}
            </button>
          </>
        )}

        {isLoading ? (
          <p className="text-xs text-neutral-500">Loading exceptions…</p>
        ) : exceptions.length === 0 ? (
          <p className="text-xs text-neutral-500">No exceptions granted.</p>
        ) : (
          <ul className="space-y-2" aria-label="Granted exceptions">
            {exceptions.map((exc) => (
              <li
                key={exc.id}
                className="flex items-start justify-between gap-3 border border-neutral-200 rounded-md px-3 py-2"
              >
                <div>
                  <p className="text-sm font-medium text-neutral-800">
                    {exc.student_name}
                  </p>
                  <p className="text-xs text-neutral-500">
                    +{exc.extra_attempts} attempt(s)
                    {exc.show_results_at
                      ? ` · show ${new Date(exc.show_results_at).toLocaleString()}`
                      : ''}
                    {exc.hide_results_at
                      ? ` · hide ${new Date(exc.hide_results_at).toLocaleString()}`
                      : ''}
                    {exc.reason ? ` — ${exc.reason}` : ''}
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={() => {
                      setEditingId(exc.id);
                      setStudentId(String(exc.student));
                      setExtraAttempts(String(exc.extra_attempts));
                      setShowResultsAt(exc.show_results_at?.slice(0, 16) ?? '');
                      setHideResultsAt(exc.hide_results_at?.slice(0, 16) ?? '');
                      setReason(exc.reason);
                    }}
                    className="text-xs text-primary-600 hover:text-primary-700"
                  >
                    Edit
                  </button>
                  <button
                    onClick={() => remove.mutate(exc.id)}
                    className="text-xs text-red-500 hover:text-red-700"
                  >
                    Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
