import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { dashboardApi, type DashboardData } from '@/api/dashboard';
import { studentApi } from '@/api/student';
import { PageSkeleton } from '@/components/Skeletons';
import { ActivityStreamPanel } from '@/components/ActivityStreamPanel';

export function Dashboard() {
  const { user } = useAuth();
  const role = user?.role || 'student';

  const { data, isLoading, error } = useQuery<DashboardData>({
    queryKey: ['dashboard', role],
    queryFn: async () => {
      const res = await dashboardApi.summary();
      return res.data;
    },
  });

  if (isLoading) return <PageSkeleton />;
  if (error) return <ErrorBanner />;
  if (!data) return null;

  switch (data.role) {
    case 'platform_admin':
      return <PlatformDashboard data={data} />;
    case 'tenant_admin':
      return <AdminDashboard data={data} />;
    case 'instructor':
      return <InstructorDashboard data={data} />;
    case 'student':
      return <StudentDashboard data={data} />;
    default:
      return <AdminDashboard data={data} />;
  }
}

// ---------------------------------------------------------------------------
// Platform Admin Dashboard (public schema — no academic data)
// ---------------------------------------------------------------------------

function PlatformDashboard({ data }: { data: any }) {
  const { counts, recent_tenants } = data;

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Platform Dashboard</h1>
        <p className="text-sm text-neutral-500 mt-1">Global platform overview</p>
      </div>

      <div className="grid grid-cols-2 gap-4 mb-8">
        <StatCard label="Active Tenants" value={counts.total_tenants} />
        <StatCard label="Total Platform Users" value={counts.total_users} />
      </div>

      <div>
        <h2 className="text-lg font-semibold text-neutral-900 mb-3">Recent Tenants</h2>
        <div className="space-y-2">
          {recent_tenants?.map((t: any) => (
            <div key={t.id} className="bg-white border border-neutral-200 rounded-md px-4 py-3 flex items-center justify-between">
              <div>
                <span className="text-sm font-medium text-neutral-900">{t.organization_name}</span>
                <span className="text-xs text-neutral-500 ml-2">{t.subdomain}</span>
              </div>
              <span className={`text-xs px-2 py-0.5 rounded-full ${t.is_active ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'}`}>
                {t.is_active ? 'active' : 'inactive'}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Admin Dashboard
// ---------------------------------------------------------------------------

function AdminDashboard({ data }: { data: any }) {
  const { counts, offerings, recent_enrollments } = data;

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Admin Dashboard</h1>
        <p className="text-sm text-neutral-500 mt-1">Overview of your tenant</p>
      </div>

      {/* Stat Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-8">
        <StatCard label="Total Users" value={counts.total_users} />
        <StatCard label="Courses" value={counts.total_courses} />
        <StatCard label="Offerings" value={counts.total_offerings} />
        <StatCard label="Active Enrollments" value={`${counts.active_enrollments}/${counts.total_enrollments}`} />
      </div>

      {/* Users by Role */}
      <div className="mb-8">
        <h2 className="text-lg font-semibold text-neutral-900 mb-3">Users by Role</h2>
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          {Object.entries(counts.users_by_role).map(([role, count]) => (
            <div key={role} className="bg-white border border-neutral-200 rounded-lg p-4 text-center">
              <div className="text-2xl font-bold text-primary-700">{count as number}</div>
              <div className="text-xs text-neutral-500 mt-1 capitalize">{role.replace('_', ' ')}</div>
            </div>
          ))}
        </div>
      </div>

      {/* Course Offerings */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">Course Offerings</h2>
          <div className="space-y-2">
            {offerings.map((o: any) => (
              <div key={o.id} className="bg-white border border-neutral-200 rounded-md px-4 py-3">
                <div className="flex items-center justify-between">
                  <div>
                    <span className="text-sm font-medium text-neutral-900">{o.course_code} · {o.course_title}</span>
                    <span className="text-xs text-neutral-500 ml-2">Section {o.section}</span>
                  </div>
                  <span className={`text-xs px-2 py-0.5 rounded-full ${
                    o.status === 'open' ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'
                  }`}>{o.status}</span>
                </div>
                <div className="text-xs text-neutral-500 mt-1">
                  {o.instructor_name || 'Unassigned'}
                </div>
                <div className="mt-1.5">
                  <CapacityBar count={o.enrollment_count} capacity={o.capacity} />
                </div>
              </div>
            ))}
          </div>
        </div>

        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">Recent Enrollments</h2>
          {recent_enrollments.length === 0 ? (
            <p className="text-sm text-neutral-500">No enrollments yet.</p>
          ) : (
            <div className="space-y-2">
              {recent_enrollments.map((e: any) => (
                <div key={e.id} className="bg-white border border-neutral-200 rounded-md px-4 py-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <span className="text-sm font-medium text-neutral-900">{e.student_name}</span>
                      <span className="text-xs text-neutral-500 ml-2">→ {e.course_code}</span>
                    </div>
                    <span className="text-xs bg-blue-50 text-blue-700 px-2 py-0.5 rounded-full">{e.status}</span>
                  </div>
                  <div className="text-xs text-neutral-500 mt-1">{e.course_title} · {e.enrolled_at?.slice(0, 10)}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Instructor Dashboard
// ---------------------------------------------------------------------------

function InstructorDashboard({ data }: { data: any }) {
  const { instructor_name, total_offerings, total_students, my_courses, students } = data;

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Welcome, {instructor_name}</h1>
        <p className="text-sm text-neutral-500 mt-1">Your teaching overview</p>
      </div>

      <div className="grid grid-cols-2 gap-4 mb-8">
        <StatCard label="My Courses" value={total_offerings} />
        <StatCard label="Active Students" value={total_students} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">My Course Offerings</h2>
          {my_courses.length === 0 ? (
            <p className="text-sm text-neutral-500">No courses assigned.</p>
          ) : (
            <div className="space-y-2">
              {my_courses.map((c: any) => (
                <div key={c.offering_id} className="bg-white border border-neutral-200 rounded-md px-4 py-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <span className="text-sm font-medium text-neutral-900">{c.course_code} · {c.course_title}</span>
                      <span className="text-xs text-neutral-500 ml-2">Section {c.section}</span>
                    </div>
                    <span className="text-xs bg-green-50 text-green-700 px-2 py-0.5 rounded-full">{c.status}</span>
                  </div>
                  <div className="text-xs text-neutral-500 mt-1">
                    {c.term} · {c.enrollment_count}/{c.capacity} enrolled · {c.schedule} · {c.location}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">My Students</h2>
          {students.length === 0 ? (
            <p className="text-sm text-neutral-500">No students enrolled in your courses.</p>
          ) : (
            <div className="space-y-2">
              {students.map((s: any) => (
                <div key={s.enrollment_id} className="bg-white border border-neutral-200 rounded-md px-4 py-3 flex items-center justify-between">
                  <div>
                    <span className="text-sm font-medium text-neutral-900">{s.student_name}</span>
                    <span className="text-xs text-neutral-500 ml-2">→ {s.course_code}</span>
                  </div>
                  <span className="text-xs bg-blue-50 text-blue-700 px-2 py-0.5 rounded-full">{s.status}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="mt-8 max-w-2xl">
        <ActivityStreamPanel limit={10} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Student Dashboard (adapted from original)
// ---------------------------------------------------------------------------

function StudentDashboard({ data }: { data: any }) {
  const handleDownloadTranscript = async () => {
    const res = await studentApi.transcript();
    const url = URL.createObjectURL(res.data);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'transcript.pdf';
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleExportCsv = async () => {
    const res = await studentApi.exportCsv();
    const url = URL.createObjectURL(res.data);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'grades.csv';
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-neutral-900">Welcome, {data?.student_name}</h1>
          {data?.current_term.name && (
            <p className="text-sm text-neutral-500 mt-1">{data.current_term.name}</p>
          )}
        </div>
        <div className="flex gap-2">
          <button onClick={handleDownloadTranscript}
            className="text-sm px-3 py-2 border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors">
            Download Transcript (PDF)
          </button>
          <button onClick={handleExportCsv}
            className="text-sm px-3 py-2 border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors">
            Export Grades (CSV)
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-8">
        <StatCard label="Active Courses" value={data?.active_courses.length ?? '—'} />
        <StatCard label="Courses Completed" value={data?.grades_summary.total_courses_completed ?? '—'} />
        <StatCard label="GPA" value={data?.grades_summary.gpa ?? '—'} highlight />
      </div>

      {data?.upcoming_deadlines && data.upcoming_deadlines.length > 0 && (
        <div className="mb-8">
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">Upcoming Deadlines</h2>
          <div className="space-y-2">
            {data.upcoming_deadlines.map((d: any, i: number) => (
              <div key={i} className="flex items-center gap-3 bg-yellow-50 border border-yellow-200 rounded-md px-4 py-2">
                <span className="text-yellow-600 text-sm">⚠</span>
                <span className="text-sm text-yellow-800">{d.label}</span>
                <span className="text-xs text-yellow-600 ml-auto">{d.date}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">Active Courses</h2>
          {data?.active_courses.length === 0 ? (
            <p className="text-sm text-neutral-500">No active courses.</p>
          ) : (
            <div className="space-y-2">
              {data?.active_courses.map((c: any) => (
                <div key={c.enrollment_id} className="bg-white border border-neutral-200 rounded-md px-4 py-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <span className="text-sm font-medium text-neutral-900">{c.course_code}</span>
                      <span className="text-sm text-neutral-500 ml-2">{c.course_title}</span>
                    </div>
                    <span className="text-xs bg-green-50 text-green-700 px-2 py-0.5 rounded-full">{c.status}</span>
                  </div>
                  <div className="text-xs text-neutral-500 mt-1">{c.term} · {c.credits} credits · Section {c.section}</div>
                </div>
              ))}
            </div>
          )}
        </div>
        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">Activity</h2>
          <ActivityStreamPanel limit={8} />
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8 mt-8">
        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">Completed Grades</h2>
          {data?.grades_summary.grades.length === 0 ? (
            <p className="text-sm text-neutral-500">No grades published yet.</p>
          ) : (
            <div className="space-y-2">
              {data?.grades_summary.grades.map((g: any, i: number) => (
                <div key={i} className="bg-white border border-neutral-200 rounded-md px-4 py-3 flex items-center justify-between">
                  <div>
                    <span className="text-sm font-medium text-neutral-900">{g.course_code}</span>
                    <span className="text-sm text-neutral-500 ml-2">{g.course_title}</span>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-sm text-neutral-700">{g.total_score}%</span>
                    <span className="text-sm font-bold text-primary-700 w-8 text-right">{g.letter_grade}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Shared
// ---------------------------------------------------------------------------

function StatCard({ label, value, highlight }: { label: string; value: number | string; highlight?: boolean }) {
  return (
    <div className="bg-white rounded-lg border border-neutral-200 p-6">
      <h3 className="text-sm font-medium text-neutral-500">{label}</h3>
      <p className={`text-3xl font-bold mt-2 ${highlight ? 'text-primary-700' : 'text-neutral-900'}`}>
        {value}
      </p>
    </div>
  );
}

function ErrorBanner() {
  return (
    <div className="p-4 rounded-md bg-red-50 border border-red-200 text-sm text-red-700">
      Failed to load dashboard. Please try refreshing the page.
    </div>
  );
}

function CapacityBar({ count, capacity }: { count: number; capacity: number }) {
  const pct = capacity > 0 ? count / capacity : 0;
  const color = pct >= 0.9 ? 'bg-red-500' : pct >= 0.7 ? 'bg-yellow-500' : 'bg-green-500';
  return (
    <div className="flex items-center gap-2">
      <div className="flex-1 h-1.5 bg-neutral-200 rounded-full overflow-hidden">
        <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${Math.min(pct * 100, 100)}%` }} />
      </div>
      <span className="text-xs text-neutral-500 tabular-nums">{count}/{capacity}</span>
    </div>
  );
}
