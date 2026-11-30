import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { performanceSnapshotsApi, cohortPerformanceApi, instructorAnalyticsApi } from '@/api/phase5';
import type { CohortPerformance, InstructorAnalytics } from '@/types/phase5';
import { PageSkeleton } from '@/components/Skeletons';

type Tab = 'performance' | 'cohorts' | 'instructor';

export function Analytics() {
  const { user } = useAuth();
  const isInstructor = user?.role === 'instructor' || user?.role === 'institution_admin';

  const [tab, setTab] = useState<Tab>(isInstructor ? 'cohorts' : 'performance');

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
        {(isInstructor || user?.role === 'institution_admin') && (
          <>
            <TabButton active={tab === 'cohorts'} onClick={() => setTab('cohorts')}>
              Cohorts
            </TabButton>
            <TabButton active={tab === 'instructor'} onClick={() => setTab('instructor')}>
              Instructor
            </TabButton>
          </>
        )}
      </div>

      {tab === 'performance' && <PerformanceTab />}
      {tab === 'cohorts' && <CohortTab />}
      {tab === 'instructor' && <InstructorTab />}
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
