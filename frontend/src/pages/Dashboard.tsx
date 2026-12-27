import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { openCourseDetail } from '@/lib/courseNav';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/hooks/useAuth';
import { dashboardApi, type DashboardData } from '@/api/dashboard';
import { studentApi } from '@/api/student';
import { PageSkeleton } from '@/components/Skeletons';
import { ActivityStreamPanel } from '@/components/ActivityStreamPanel';
import { CourseMapPanel } from '@/components/CourseMapPanel';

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
    case 'institution_admin':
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
// Shared building blocks
// ---------------------------------------------------------------------------

/** Page title block used by every dashboard. */
function PageHeading({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3 mb-6">
      <div>
        <h1 className="text-2xl font-bold text-neutral-900">{title}</h1>
        {subtitle && <p className="text-sm text-neutral-500 mt-0.5">{subtitle}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Panel with a consistent header — the workhorse container for lists. */
function Panel({ title, action, children }: { title: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="card">
      <div className="flex items-center justify-between px-5 py-3.5 border-b border-neutral-100">
        <h2 className="text-sm font-semibold text-neutral-900">{title}</h2>
        {action}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

function EmptyHint({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-neutral-500 px-1 py-2">{children}</p>;
}

/** Status pill — translated status text (color + words, never color alone). */
function StatusPill({ status }: { status: string }) {
  const { t } = useTranslation();
  const label = t(`statuses.${status}`, { defaultValue: status });
  const cls =
    status === 'open' || status === 'active' || status === 'completed'
      ? 'pill-success'
      : status === 'pending'
        ? 'pill-warning'
        : 'pill-neutral';
  return <span className={cls}>{label}</span>;
}

// ---------------------------------------------------------------------------
// Platform Admin Dashboard (public schema — no academic data)
// ---------------------------------------------------------------------------

function PlatformDashboard({ data }: { data: any }) {
  const { t } = useTranslation();
  const { counts, recent_users } = data;

  return (
    <div>
      <PageHeading
        title={t('dashboard.platformTitle')}
        subtitle={t('dashboard.platformSubtitle')}
      />

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
        <StatCard label={t('dashboard.totalPlatformUsers')} value={counts.total_users} icon={usersIcon} />
        <StatCard label={t('dashboard.courses')} value={counts.total_courses} icon={coursesIcon} />
        <StatCard label={t('dashboard.offerings')} value={counts.total_offerings} icon={calendarIcon} />
        <StatCard
          label={t('dashboard.activeEnrollments')}
          value={`${counts.active_enrollments}/${counts.total_enrollments}`}
          icon={enrollIcon}
        />
      </div>

      <Panel title={t('dashboard.recentUsers')}>
        {!recent_users?.length ? (
          <EmptyHint>{t('dashboard.noUsers')}</EmptyHint>
        ) : (
          <div className="divide-y divide-neutral-100">
            {recent_users?.map((member: any) => (
              <div key={member.id} className="py-2.5 flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <div className="w-8 h-8 rounded-lg bg-neutral-100 flex items-center justify-center text-sm font-semibold text-neutral-500">
                    {(member.email ?? '?').charAt(0).toUpperCase()}
                  </div>
                  <div>
                    <span className="text-sm font-medium text-neutral-900">{member.email}</span>
                    <span className="text-xs text-neutral-500 ml-2 capitalize">
                      {String(member.role ?? '').replace(/_/g, ' ')}
                    </span>
                  </div>
                </div>
                <span className={member.is_active ? 'pill-success' : 'pill-danger'}>
                  {member.is_active ? t('dashboard.active') : t('dashboard.inactive')}
                </span>
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Admin Dashboard
// ---------------------------------------------------------------------------

function AdminDashboard({ data }: { data: any }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { counts, offerings, recent_enrollments } = data;

  return (
    <div>
      <PageHeading title={t('dashboard.adminTitle')} subtitle={t('dashboard.adminSubtitle')} />

      {/* Stat Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
        <StatCard label={t('dashboard.totalUsers')} value={counts.total_users} icon={usersIcon} />
        <StatCard label={t('dashboard.courses')} value={counts.total_courses} icon={coursesIcon} />
        <StatCard label={t('dashboard.offerings')} value={counts.total_offerings} icon={calendarIcon} />
        <StatCard
          label={t('dashboard.activeEnrollments')}
          value={`${counts.active_enrollments}/${counts.total_enrollments}`}
          icon={enrollIcon}
        />
      </div>

      {/* Users by Role */}
      <div className="mb-6">
        <h2 className="text-base font-semibold text-neutral-900 mb-3">{t('dashboard.usersByRole')}</h2>
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          {Object.entries(counts.users_by_role).map(([roleName, count]) => (
            <div key={roleName} className="card px-4 py-3.5">
              <div className="text-2xl font-bold text-primary-700 tabular-nums">{count as number}</div>
              <div className="text-xs text-neutral-500 mt-0.5">
                {t(`roles.${roleName}`, { defaultValue: roleName.replace('_', ' ') })}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Course Offerings + Recent Enrollments */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Panel title={t('dashboard.courseOfferings')}>
          {offerings.length === 0 ? (
            <EmptyHint>{t('dashboard.noOfferings')}</EmptyHint>
          ) : (
            <div className="space-y-2.5">
              {offerings.map((o: any) => (
                <button key={o.id} type="button" onClick={() => o.course_id && openCourseDetail(navigate, o.course_id)} className="block w-full text-left rounded-lg border border-neutral-100 px-4 py-3 hover:border-primary-300 transition-colors">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium text-neutral-900 truncate">
                      {o.course_code} · {o.course_title}
                    </span>
                    <StatusPill status={o.status} />
                  </div>
                  <div className="text-xs text-neutral-500 mt-0.5">
                    {t('common.section')} {o.section} · {o.instructor_name || t('common.unassigned')}
                  </div>
                  <div className="mt-2">
                    <CapacityBar count={o.enrollment_count} capacity={o.capacity} />
                  </div>
                </button>
              ))}
            </div>
          )}
        </Panel>

        <Panel title={t('dashboard.recentEnrollments')}>
          {recent_enrollments.length === 0 ? (
            <EmptyHint>{t('dashboard.noEnrollments')}</EmptyHint>
          ) : (
            <div className="divide-y divide-neutral-100">
              {recent_enrollments.map((e: any) => (
                <div key={e.id} className="py-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium text-neutral-900 truncate">
                      {e.student_name}
                      <span className="text-xs text-neutral-500 ml-1.5">→ {e.course_code}</span>
                    </span>
                    <StatusPill status={e.status} />
                  </div>
                  <div className="text-xs text-neutral-500 mt-0.5">
                    {e.course_title} · {e.enrolled_at?.slice(0, 10)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Instructor Dashboard
// ---------------------------------------------------------------------------

function InstructorDashboard({ data }: { data: any }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { instructor_name, total_offerings, total_students, my_courses, students } = data;

  return (
    <div>
      <PageHeading
        title={t('dashboard.instructorTitle', { name: instructor_name })}
        subtitle={t('dashboard.instructorSubtitle')}
      />

      <div className="grid grid-cols-2 gap-4 mb-6">
        <StatCard label={t('dashboard.myCourses')} value={total_offerings} icon={coursesIcon} />
        <StatCard label={t('dashboard.activeStudents')} value={total_students} icon={usersIcon} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Panel title={t('dashboard.myCourseOfferings')}>
          {my_courses.length === 0 ? (
            <EmptyHint>{t('dashboard.noCoursesAssigned')}</EmptyHint>
          ) : (
            <div className="space-y-2.5">
              {my_courses.map((c: any) => (
                <button key={c.offering_id} type="button" onClick={() => c.course_id && openCourseDetail(navigate, c.course_id)} className="block w-full text-left rounded-lg border border-neutral-100 px-4 py-3 hover:border-primary-300 transition-colors">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium text-neutral-900 truncate">
                      {c.course_code} · {c.course_title}
                    </span>
                    <StatusPill status={c.status} />
                  </div>
                  <div className="text-xs text-neutral-500 mt-0.5">
                    {t('common.section')} {c.section} · {c.term} · {c.schedule} · {c.location}
                  </div>
                  <div className="mt-2">
                    <CapacityBar count={c.enrollment_count} capacity={c.capacity} />
                  </div>
                </button>
              ))}
            </div>
          )}
        </Panel>

        <Panel title={t('dashboard.myStudents')}>
          {students.length === 0 ? (
            <EmptyHint>{t('dashboard.noStudents')}</EmptyHint>
          ) : (
            <div className="divide-y divide-neutral-100">
              {students.map((s: any) => (
                <div key={s.enrollment_id} className="py-2.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div className="w-7 h-7 rounded-full bg-primary-50 text-primary-700 flex items-center justify-center text-xs font-semibold flex-shrink-0">
                      {s.student_name?.charAt(0) ?? '?'}
                    </div>
                    <span className="text-sm font-medium text-neutral-900 truncate">{s.student_name}</span>
                    <span className="text-xs text-neutral-500">→ {s.course_code}</span>
                  </div>
                  <StatusPill status={s.status} />
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>

      <div className="mt-6 max-w-2xl">
        <ActivityStreamPanel limit={10} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Student Dashboard
// ---------------------------------------------------------------------------

function StudentDashboard({ data }: { data: any }) {
  const { t } = useTranslation();
  const navigate = useNavigate();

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
      <PageHeading
        title={t('dashboard.studentTitle', { name: data?.student_name })}
        subtitle={data?.current_term.name}
        actions={
          <>
            <button onClick={handleDownloadTranscript} className="btn-secondary">
              {t('dashboard.transcriptPdf')}
            </button>
            <button onClick={handleExportCsv} className="btn-secondary">
              {t('dashboard.exportGradesCsv')}
            </button>
          </>
        }
      />

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
        <StatCard label={t('dashboard.activeCourses')} value={data?.active_courses.length ?? '—'} icon={coursesIcon} />
        <StatCard label={t('dashboard.coursesCompleted')} value={data?.grades_summary.total_courses_completed ?? '—'} icon={checkIcon} />
        <StatCard label={t('dashboard.gpa')} value={data?.grades_summary.gpa ?? '—'} icon={starIcon} highlight />
      </div>

      {data?.upcoming_deadlines && data.upcoming_deadlines.length > 0 && (
        <div className="mb-6">
          <h2 className="text-base font-semibold text-neutral-900 mb-3">{t('dashboard.upcomingDeadlines')}</h2>
          <div className="card divide-y divide-neutral-100">
            {data.upcoming_deadlines.map((d: any, i: number) => (
              <div key={i} className="px-4 py-2.5 flex items-center gap-3">
                <span aria-hidden="true" className="w-1.5 h-1.5 rounded-full bg-warning-600 flex-shrink-0" />
                <span className="text-sm text-neutral-800 flex-1">{d.label}</span>
                <span className="text-xs text-neutral-500 tabular-nums">{d.date}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Panel title={t('dashboard.activeCourses')}>
          {data?.active_courses.length === 0 ? (
            <EmptyHint>{t('dashboard.noActiveCourses')}</EmptyHint>
          ) : (
            <div className="space-y-2.5">
              {data?.active_courses.map((c: any) => (
                <div key={c.enrollment_id} className="rounded-lg border border-neutral-100 px-4 py-3 hover:border-neutral-200 transition-colors">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => c.course_id && openCourseDetail(navigate, c.course_id)}
                      className="text-sm font-medium text-neutral-900 truncate text-left hover:text-primary-700 hover:underline"
                    >
                      {c.course_code}
                      <span className="text-neutral-500 font-normal ml-1.5">{c.course_title}</span>
                    </button>
                    <StatusPill status={c.status} />
                  </div>
                  <div className="text-xs text-neutral-500 mt-0.5">
                    {c.term} · {c.credits} {t('common.credits')} · {t('common.section')} {c.section}
                  </div>
                  <CourseMapPanel courseId={c.course_id} />
                </div>
              ))}
            </div>
          )}
        </Panel>

        <div>
          <ActivityStreamPanel limit={8} />
        </div>
      </div>

      <div className="mt-6">
        <Panel title={t('dashboard.completedGrades')}>
          {data?.grades_summary.grades.length === 0 ? (
            <EmptyHint>{t('dashboard.noGradesYet')}</EmptyHint>
          ) : (
            <div className="divide-y divide-neutral-100">
              {data?.grades_summary.grades.map((g: any, i: number) => (
                <div key={i} className="py-2.5 flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-neutral-900 truncate">
                    {g.course_code}
                    <span className="text-neutral-500 font-normal ml-1.5">{g.course_title}</span>
                  </span>
                  <span className="flex items-center gap-3 flex-shrink-0">
                    <span className="text-sm text-neutral-600 tabular-nums">{g.total_score}%</span>
                    <span className="w-8 h-8 rounded-lg bg-primary-50 text-primary-700 text-sm font-bold flex items-center justify-center">
                      {g.letter_grade}
                    </span>
                  </span>
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Shared
// ---------------------------------------------------------------------------

/* 20px line icons for stat cards */
const coursesIcon = (
  <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={1.7} viewBox="0 0 24 24">
    <path strokeLinecap="round" strokeLinejoin="round" d="M12 6.042A8.967 8.967 0 006 3.75c-1.052 0-2.062.18-3 .512v14.25A8.987 8.987 0 016 18c2.305 0 4.408.867 6 2.292m0-14.25a8.966 8.966 0 016-2.292c1.052 0 2.062.18 3 .512v14.25A8.987 8.987 0 0018 18a8.967 8.967 0 00-6 2.292m0-14.25v14.25" />
  </svg>
);
const usersIcon = (
  <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={1.7} viewBox="0 0 24 24">
    <path strokeLinecap="round" strokeLinejoin="round" d="M15 19.128a9.38 9.38 0 002.625.372 9.337 9.337 0 004.121-.952 4.125 4.125 0 00-7.533-2.493M15 19.128v-.003c0-1.113-.285-2.16-.786-3.07M15 19.128v.106A12.318 12.318 0 018.624 21c-2.331 0-4.512-.645-6.374-1.766l-.001-.109a6.375 6.375 0 0111.964-3.07M12 6.375a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zm8.25 2.25a2.625 2.625 0 11-5.25 0 2.625 2.625 0 015.25 0z" />
  </svg>
);
const enrollIcon = (
  <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={1.7} viewBox="0 0 24 24">
    <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
  </svg>
);
const calendarIcon = (
  <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={1.7} viewBox="0 0 24 24">
    <path strokeLinecap="round" strokeLinejoin="round" d="M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 012.25-2.25h13.5A2.25 2.25 0 0121 7.5v11.25m-18 0A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75m-18 0v-7.5A2.25 2.25 0 015.25 9h13.5A2.25 2.25 0 0121 11.25v7.5" />
  </svg>
);
const checkIcon = (
  <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={1.7} viewBox="0 0 24 24">
    <path strokeLinecap="round" strokeLinejoin="round" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
  </svg>
);
const starIcon = (
  <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={1.7} viewBox="0 0 24 24">
    <path strokeLinecap="round" strokeLinejoin="round" d="M16.5 18.75h-6m2.25-9.75V3.375c0-.621.504-1.125 1.125-1.125h5.25c.621 0 1.125.504 1.125 1.125v17.25c0 .621-.504 1.125-1.125 1.125h-5.25a1.125 1.125 0 01-1.125-1.125v-1.5m-6-3.75H3.375a1.125 1.125 0 01-1.125-1.125v-9.75c0-.621.504-1.125 1.125-1.125H9.75c.621 0 1.125.504 1.125 1.125v9.75c0 .621-.504 1.125-1.125 1.125h-.375" />
  </svg>
);
function StatCard({ label, value, highlight, icon }: { label: string; value: number | string; highlight?: boolean; icon?: React.ReactNode }) {
  return (
    <div className="card-hover p-5">
      <div className="flex items-start justify-between">
        <div className="min-w-0">
          <h3 className="text-sm font-medium text-neutral-500">{label}</h3>
          <p className={`text-3xl font-bold mt-1.5 tabular-nums ${highlight ? 'text-primary-700' : 'text-neutral-900'}`}>
            {value}
          </p>
        </div>
        {icon && (
          <div aria-hidden="true" className={`w-10 h-10 rounded-lg flex items-center justify-center flex-shrink-0 ${highlight ? 'bg-primary-50 text-primary-600' : 'bg-neutral-100 text-neutral-500'}`}>
            {icon}
          </div>
        )}
      </div>
    </div>
  );
}

function ErrorBanner() {
  const { t } = useTranslation();
  return (
    <div className="p-4 rounded-lg bg-danger-50 border border-danger-600/20 text-sm text-danger-600" role="alert">
      {t('dashboard.loadFailed')}
    </div>
  );
}

function CapacityBar({ count, capacity }: { count: number; capacity: number }) {
  const pct = capacity > 0 ? count / capacity : 0;
  const color = pct >= 0.9 ? 'bg-danger-600' : pct >= 0.7 ? 'bg-warning-600' : 'bg-success-600';
  return (
    <div className="flex items-center gap-2">
      <div className="flex-1 h-1.5 bg-neutral-100 rounded-full overflow-hidden">
        <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${Math.min(pct * 100, 100)}%` }} />
      </div>
      <span className="text-xs text-neutral-500 tabular-nums whitespace-nowrap">{count}/{capacity}</span>
    </div>
  );
}
