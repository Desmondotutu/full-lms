import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useRoles } from '@/hooks/useRoles';
import { performanceSnapshotsApi, cohortPerformanceApi, instructorAnalyticsApi } from '@/api/phase5';
import type { CohortPerformance, InstructorAnalytics } from '@/types/phase5';
import { PageSkeleton } from '@/components/Skeletons';
import { advancedAnalyticsApi } from '@/api/advancedAnalytics';
import { offeringsApi } from '@/api/courses';

type Tab = 'performance' | 'cohorts' | 'instructor' | 'advanced' | 'institution';

export function Analytics() {
  const { hasAnyRole, hasPermission } = useRoles();
  // Institution analytics is a tenant.view_analytics surface (28 Dec
  // 2026): institution/platform admins, accountable manager, head of
  // training, quality manager, compliance officer — or an explicit
  // grant. Course-scatter stays course-staff-only in the API, so its
  // tab is shown only to the two administrator roles the API admits
  // as staff for every course.
  const mayViewInstitution = hasPermission('tenant.view_analytics');
  const mayViewCourseScatter = hasAnyRole(['institution_admin', 'platform_admin']);

  const [tab, setTab] = useState<Tab>(mayViewInstitution ? 'cohorts' : 'performance');

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Analytics</h1>
        <p className="text-sm text-neutral-500 mt-1">Performance insights and cohort metrics</p>
      </div>

      {/* Tab bar */}
      <div className="flex gap-1 mb-6 border-b border-neutral-200">
        <TabButton active={tab === 'performance'} onClick={() => setTab('performance')}>
          My Performance
        </TabButton>
        {mayViewInstitution && (
          <>
            <TabButton active={tab === 'cohorts'} onClick={() => setTab('cohorts')}>
              Cohorts
            </TabButton>
            <TabButton active={tab === 'instructor'} onClick={() => setTab('instructor')}>
              Instructor
            </TabButton>
            {mayViewCourseScatter && (
              <TabButton active={tab === 'advanced'} onClick={() => setTab('advanced')}>
                Course Analytics
              </TabButton>
            )}
          </>
        )}
        {mayViewInstitution && (
          <TabButton active={tab === 'institution'} onClick={() => setTab('institution')}>
            Institution
          </TabButton>
        )}
      </div>

      {tab === 'performance' && <PerformanceTab />}
      {tab === 'cohorts' && <CohortTab />}
      {tab === 'instructor' && <InstructorTab />}
      {tab === 'advanced' && <AdvancedTab />}
      {tab === 'institution' && mayViewInstitution && <InstitutionTab />}
    </div>
  );
}

function TabButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
        active
          ? 'border-primary-600 text-primary-700'
          : 'border-transparent text-neutral-500 hover:text-neutral-700'
      }`}
    >
      {children}
    </button>
  );
}

// ── Performance Tab ───────────────────────────────────────────────────────

function PerformanceTab() {
  const { data, isLoading } = useQuery({
    queryKey: ['performance-snapshots'],
    queryFn: async () => {
      const res = await performanceSnapshotsApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <PageSkeleton />;

  const snapshots = data ?? [];

  if (snapshots.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No performance data yet.</p>
        <p className="text-neutral-500 text-sm mt-1">Complete a language assessment to generate analytics.</p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Summary cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Current CEFR" value={snapshots[0]?.overall_cefr ?? '—'} highlight />
        <StatCard label="Overall Score" value={`${snapshots[0]?.overall_score_pct ?? '—'}%`} />
        <StatCard label="Assessments" value={snapshots[0]?.attempt_count ?? 0} />
        <StatCard label="Best Score" value={`${snapshots[0]?.best_score ?? '—'}%`} />
      </div>

      {/* History table */}
      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
        <div className="bg-neutral-50 border-b border-neutral-200 px-4 py-3">
          <h3 className="text-sm font-semibold text-neutral-700">Snapshot History</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-neutral-100 text-left">
                <th className="px-4 py-2 text-xs font-medium text-neutral-500">Date</th>
                <th className="px-4 py-2 text-xs font-medium text-neutral-500">Test</th>
                <th className="px-4 py-2 text-xs font-medium text-neutral-500">CEFR</th>
                <th className="px-4 py-2 text-xs font-medium text-neutral-500">Score</th>
                <th className="px-4 py-2 text-xs font-medium text-neutral-500">Change</th>
                <th className="px-4 py-2 text-xs font-medium text-neutral-500">Attempts</th>
                <th className="px-4 py-2 text-xs font-medium text-neutral-500">Time (min)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {snapshots.map((s) => (
                <tr key={s.id} className="hover:bg-neutral-50">
                  <td className="px-4 py-3 text-neutral-700">{s.snapshot_date}</td>
                  <td className="px-4 py-3 text-neutral-500">{s.test_title}</td>
                  <td className="px-4 py-3">
                    <CEFRBadge level={s.overall_cefr} />
                  </td>
                  <td className="px-4 py-3 text-neutral-700 font-medium">{s.overall_score_pct}%</td>
                  <td className="px-4 py-3">
                    {s.score_change_pct ? (
                      <span className={Number(s.score_change_pct) >= 0 ? 'text-green-600' : 'text-red-600'}>
                        {Number(s.score_change_pct) >= 0 ? '+' : ''}{s.score_change_pct}%
                      </span>
                    ) : (
                      <span className="text-neutral-300">—</span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-neutral-500">{s.attempt_count}</td>
                  <td className="px-4 py-3 text-neutral-500">{s.total_time_minutes}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Skill breakdown */}
      {snapshots[0]?.skill_scores && (
        <div className="bg-white border border-neutral-200 rounded-lg p-5">
          <h3 className="text-sm font-semibold text-neutral-700 mb-4">Latest Skill Breakdown</h3>
          <div className="space-y-3">
            {Object.entries(snapshots[0].skill_scores as Record<string, number>).map(([skill, score]) => (
              <div key={skill} className="flex items-center gap-3">
                <span className="text-sm text-neutral-600 w-28 capitalize">{skill.replace(/_/g, ' ')}</span>
                <div className="flex-1 h-2.5 bg-neutral-200 rounded-full overflow-hidden">
                  <div
                    className="h-full rounded-full bg-primary-500"
                    style={{ width: `${Math.min(Number(score), 100)}%` }}
                  />
                </div>
                <span className="text-sm text-neutral-700 font-medium w-12 text-right">{score}%</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// ── Cohort Tab ────────────────────────────────────────────────────────────

function CohortTab() {
  const { data, isLoading } = useQuery({
    queryKey: ['cohort-performance'],
    queryFn: async () => {
      const res = await cohortPerformanceApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <PageSkeleton />;

  const cohorts = data ?? [];

  if (cohorts.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No cohort data yet.</p>
        <p className="text-neutral-500 text-sm mt-1">Cohort analytics are generated after students complete assessments.</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {cohorts.map((c: CohortPerformance) => (
        <div key={c.id} className="bg-white border border-neutral-200 rounded-lg p-5">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h3 className="font-semibold text-neutral-900">{c.offering_name}</h3>
              <p className="text-xs text-neutral-500 mt-0.5">Snapshot: {c.snapshot_date}</p>
            </div>
            <div className="text-right">
              <div className="text-sm text-neutral-500">
                {c.completed_count}/{c.student_count} completed
              </div>
              <div className="text-lg font-bold text-primary-700">{Number(c.pass_rate_pct).toFixed(0)}% pass</div>
            </div>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-4">
            <MiniStat label="Avg Score" value={`${Number(c.average_score_pct).toFixed(0)}%`} />
            <MiniStat label="Median" value={`${Number(c.median_score_pct).toFixed(0)}%`} />
            <MiniStat label="Std Dev" value={Number(c.std_dev_score).toFixed(1)} />
            <MiniStat label="Range" value={`${Number(c.min_score_pct).toFixed(0)}–${Number(c.max_score_pct).toFixed(0)}%`} />
          </div>

          {/* CEFR distribution */}
          {c.cefr_distribution && Object.keys(c.cefr_distribution as Record<string, number>).length > 0 && (
            <div>
              <h4 className="text-xs font-medium text-neutral-500 mb-2">CEFR Distribution</h4>
              <div className="flex gap-2">
                {Object.entries(c.cefr_distribution as Record<string, number>).map(([level, count]) => (
                  <div key={level} className="flex-1 text-center bg-neutral-50 rounded-md py-2">
                    <div className="text-sm font-bold text-primary-700">{count}</div>
                    <div className="text-xs text-neutral-500">{level}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

// ── Instructor Tab ────────────────────────────────────────────────────────

function InstructorTab() {
  const { data, isLoading } = useQuery({
    queryKey: ['instructor-analytics'],
    queryFn: async () => {
      const res = await instructorAnalyticsApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <PageSkeleton />;

  const items = data ?? [];

  if (items.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No instructor analytics yet.</p>
        <p className="text-neutral-500 text-sm mt-1">Analytics are generated after courses begin.</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {items.map((a: InstructorAnalytics) => (
        <div key={a.id} className="bg-white border border-neutral-200 rounded-lg p-5">
          <div className="flex items-center justify-between mb-4">
            <div>
              <h3 className="font-semibold text-neutral-900">{a.instructor_name}</h3>
              <p className="text-xs text-neutral-500 mt-0.5">Snapshot: {a.snapshot_date}</p>
            </div>
            <span className={`text-xs px-2 py-1 rounded-full font-medium ${
              a.at_risk_count > 0 ? 'bg-red-50 text-red-700' : 'bg-green-50 text-green-700'
            }`}>
              {a.at_risk_count} at risk
            </span>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <MiniStat label="Active Students" value={a.active_students} />
            <MiniStat label="Attendance" value={`${Number(a.average_attendance_pct).toFixed(0)}%`} />
            <MiniStat label="Completion" value={`${Number(a.average_completion_rate_pct).toFixed(0)}%`} />
            <MiniStat label="Turnaround" value={`${Number(a.average_turnaround_hours).toFixed(0)}h`} />
            <MiniStat label="Assessments" value={a.assessments_created} />
            <MiniStat label="Struggling" value={a.struggling_students} />
          </div>
        </div>
      ))}
    </div>
  );
}

// ── Shared ────────────────────────────────────────────────────────────────

function StatCard({ label, value, highlight }: { label: string; value: number | string; highlight?: boolean }) {
  return (
    <div className="bg-white rounded-lg border border-neutral-200 p-5">
      <h3 className="text-sm font-medium text-neutral-500">{label}</h3>
      <p className={`text-2xl font-bold mt-2 ${highlight ? 'text-primary-700' : 'text-neutral-900'}`}>
        {value}
      </p>
    </div>
  );
}

function MiniStat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="bg-neutral-50 rounded-md px-3 py-3">
      <div className="text-xs text-neutral-500 mb-1">{label}</div>
      <div className="text-lg font-semibold text-neutral-900">{value}</div>
    </div>
  );
}

function CEFRBadge({ level }: { level: string }) {
  const colors: Record<string, string> = {
    A1: 'bg-blue-50 text-blue-700',
    A2: 'bg-cyan-50 text-cyan-700',
    B1: 'bg-green-50 text-green-700',
    B2: 'bg-lime-50 text-lime-700',
    C1: 'bg-yellow-50 text-yellow-700',
    C2: 'bg-red-50 text-red-700',
  };
  return (
    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${colors[level] ?? 'bg-neutral-100 text-neutral-600'}`}>
      {level}
    </span>
  );
}

// ── Advanced course analytics tab (P2 item 9) ─────────────────────────────
// Wires the previously dead advancedAnalytics client: grade-vs-completion
// scatter + per-assessment submission summary for a chosen offering.
// Both endpoints are course-staff-only server-side.

function AdvancedTab() {
  const [offeringId, setOfferingId] = useState<number | undefined>(undefined);

  const offerings = useQuery({
    queryKey: ['offerings-for-analytics'],
    queryFn: async () => (await offeringsApi.list()).data.results,
  });
  const selectedId = offeringId ?? offerings.data?.[0]?.id;

  const scatter = useQuery({
    queryKey: ['advanced-scatter', selectedId],
    queryFn: async () => (await advancedAnalyticsApi.scatter(selectedId!)).data,
    enabled: !!selectedId,
  });
  const submissions = useQuery({
    queryKey: ['advanced-submissions', selectedId],
    queryFn: async () => (await advancedAnalyticsApi.submissions(selectedId!)).data,
    enabled: !!selectedId,
  });

  if (offerings.isLoading) return <PageSkeleton />;
  if (!offerings.data || offerings.data.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No course offerings available.</p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <label className="block text-sm text-neutral-700">
        Course offering
        <select
          value={selectedId ?? ''}
          onChange={(e) => setOfferingId(Number(e.target.value))}
          className="ml-2 rounded border border-neutral-300 px-2 py-1.5 text-sm"
        >
          {offerings.data.map((o) => (
            <option key={o.id} value={o.id}>
              {o.course_code} — {o.course_title} (section {o.section})
            </option>
          ))}
        </select>
      </label>

      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
        <div className="bg-neutral-50 border-b border-neutral-200 px-4 py-3">
          <h3 className="text-sm font-semibold text-neutral-700">
            Grade vs Content Completion
          </h3>
        </div>
        {scatter.isLoading ? (
          <p className="px-4 py-3 text-sm text-neutral-500">Loading…</p>
        ) : scatter.isError ? (
          <p className="px-4 py-3 text-sm text-danger-700">
            Only course staff can view this offering's analytics.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-neutral-100 text-left">
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Student</th>
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Completion</th>
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Grade</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-100">
                {(scatter.data?.points ?? []).map((point) => (
                  <tr key={point.student_id} className="hover:bg-neutral-50">
                    <td className="px-4 py-3 text-neutral-700">{point.student_name}</td>
                    <td className="px-4 py-3 text-neutral-500">
                      {point.completion === null
                        ? '—'
                        : `${Math.round(point.completion * 100)}%`}
                    </td>
                    <td className="px-4 py-3 text-neutral-500">
                      {point.grade_pct === null ? '—' : `${point.grade_pct}%`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
        <div className="bg-neutral-50 border-b border-neutral-200 px-4 py-3">
          <h3 className="text-sm font-semibold text-neutral-700">Submission Summary</h3>
        </div>
        {submissions.isLoading ? (
          <p className="px-4 py-3 text-sm text-neutral-500">Loading…</p>
        ) : submissions.isError ? (
          <p className="px-4 py-3 text-sm text-danger-700">
            Only course staff can view this offering's analytics.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-neutral-100 text-left">
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Component</th>
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Graded</th>
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Late</th>
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Pending</th>
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Missing</th>
                  <th className="px-4 py-2 text-xs font-medium text-neutral-500">Excused</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-100">
                {(submissions.data?.components ?? []).map((component) => (
                  <tr key={component.component_id} className="hover:bg-neutral-50">
                    <td className="px-4 py-3 text-neutral-700">{component.name}</td>
                    <td className="px-4 py-3 text-neutral-500">{component.graded}</td>
                    <td className="px-4 py-3 text-neutral-500">{component.late}</td>
                    <td className="px-4 py-3 text-neutral-500">{component.pending}</td>
                    <td className="px-4 py-3 text-neutral-500">{component.missing}</td>
                    <td className="px-4 py-3 text-neutral-500">{component.excused}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

// ── Institution roll-up tab (P2 item 9, admins only) ──────────────────────

function InstitutionTab() {
  const rollup = useQuery({
    queryKey: ['institution-rollup'],
    queryFn: async () => (await advancedAnalyticsApi.rollup()).data,
  });

  if (rollup.isLoading) return <PageSkeleton />;
  if (rollup.isError || !rollup.data) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">Institution roll-up unavailable.</p>
        <p className="text-neutral-500 text-sm mt-1">
          This view is restricted to institution analytics holders.
        </p>
      </div>
    );
  }

  const offerings = rollup.data.offerings;
  return (
    <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
      <div className="bg-neutral-50 border-b border-neutral-200 px-4 py-3">
        <h3 className="text-sm font-semibold text-neutral-700">
          Institution Roll-up — {offerings.length} offering
          {offerings.length === 1 ? '' : 's'}
        </h3>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-neutral-100 text-left">
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Course</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Section</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Status</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Students</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Completed</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Avg grade</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {offerings.map((offering) => (
              <tr key={offering.offering_id} className="hover:bg-neutral-50">
                <td className="px-4 py-3 text-neutral-700">
                  {offering.course_code} — {offering.course_title}
                </td>
                <td className="px-4 py-3 text-neutral-500">{offering.section}</td>
                <td className="px-4 py-3 text-neutral-500">{offering.status}</td>
                <td className="px-4 py-3 text-neutral-500">{offering.total_students}</td>
                <td className="px-4 py-3 text-neutral-500">{offering.completed_students}</td>
                <td className="px-4 py-3 text-neutral-500">
                  {offering.avg_grade === null ? '—' : `${offering.avg_grade}%`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
