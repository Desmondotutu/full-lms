import { useQuery } from '@tanstack/react-query';

import {
  activityAnalyticsApi,
  formatDateTime,
} from '@/api/activityAnalytics';

/**
 * Student Activity Details for one assessment (P2 item 9, Blackboard
 * G8): per-student attempt access times, time spent and attempt count,
 * including roster students who never opened the assessment.
 *
 * Integration point: render in the assessment results area for course
 * staff, e.g. under the results/attempts table:
 *
 *   <AssessmentStudentActivity assessmentId={assessment.id} />
 *
 * Instructor-only — the API 403s learners.
 */

function formatDuration(seconds: number): string {
  if (!seconds) return '—';
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return minutes ? `${minutes}m ${rest}s` : `${rest}s`;
}

export function AssessmentStudentActivity({ assessmentId }: { assessmentId: number }) {
  const query = useQuery({
    queryKey: ['assessment-student-activity', assessmentId],
    queryFn: async () =>
      (await activityAnalyticsApi.assessmentStudentActivity(assessmentId)).data,
    enabled: !!assessmentId,
  });

  if (query.isLoading) {
    return <p className="text-sm text-neutral-500">Loading student activity…</p>;
  }
  if (query.isError || !query.data) {
    return <p className="text-sm text-danger-700">Could not load student activity.</p>;
  }

  const { assessment, students } = query.data;

  return (
    <section className="rounded border border-neutral-200 bg-white p-3">
      <h4 className="text-sm font-semibold text-neutral-800">
        Student Activity — {assessment.title}
      </h4>
      <p className="text-xs text-neutral-500">
        Attempt access times and time spent per student.
      </p>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="text-neutral-500">
              <th scope="col" className="py-1 pr-2 font-medium">Student</th>
              <th scope="col" className="py-1 pr-2 font-medium">Attempts</th>
              <th scope="col" className="py-1 pr-2 font-medium">First access</th>
              <th scope="col" className="py-1 pr-2 font-medium">Last access</th>
              <th scope="col" className="py-1 pr-2 font-medium">Time spent</th>
              <th scope="col" className="py-1 font-medium">Attempt detail</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100 text-neutral-800">
            {students.map((row) => (
              <tr key={row.student_id}>
                <td className="py-1.5 pr-2 font-medium">{row.student_name}</td>
                <td className="py-1.5 pr-2 tabular-nums">{row.attempt_count}</td>
                <td className="py-1.5 pr-2">{formatDateTime(row.first_access_at)}</td>
                <td className="py-1.5 pr-2">{formatDateTime(row.last_access_at)}</td>
                <td className="py-1.5 pr-2 tabular-nums">
                  {formatDuration(row.total_time_spent_seconds)}
                </td>
                <td className="py-1.5">
                  {row.attempts.length === 0 ? (
                    <span className="text-neutral-400">Never accessed</span>
                  ) : (
                    <ul className="space-y-0.5">
                      {row.attempts.map((attempt) => (
                        <li key={attempt.attempt_id}>
                          #{attempt.attempt_number} {attempt.status} · started{' '}
                          {formatDateTime(attempt.started_at)}
                          {attempt.submitted_at
                            ? ` · submitted ${formatDateTime(attempt.submitted_at)}`
                            : ''}
                          {attempt.time_spent_seconds
                            ? ` · ${formatDuration(attempt.time_spent_seconds)}`
                            : ''}
                          {attempt.percentage !== null
                            ? ` · ${attempt.percentage}%${attempt.passed === null ? '' : attempt.passed ? ' (passed)' : ' (not passed)'}`
                            : ''}
                        </li>
                      ))}
                    </ul>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
