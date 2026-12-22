import { useMemo, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  coursesApi,
  offeringsApi,
  publicCatalogApi,
} from '@/api/courses';
import { addDropRequestsApi } from '@/api/enrollments';
import { studentApi } from '@/api/student';
import { Modal } from '@/components/Modal';
import { useAuth } from '@/hooks/useAuth';
import { unpackList } from '@/api/pagination';
import { CardsSkeleton } from '@/components/Skeletons';
import type { CourseOffering } from '@/types/models';
import { CourseBanner } from '@/components/CourseBanner';
import { useCourses } from '@/hooks/useCourses';

/**
 * Course catalogue (P3 A9). One page, two audiences:
 *
 *  - Signed in: the full catalogue with enrolment (add/drop request or
 *    direct self-enrolment), as before.
 *  - Guest (signed out): the public catalogue API — published courses
 *    only, browsable by programme category (AMT/AVM/FDK/GNC/GOP…,
 *    derived from the institution's Program rows) — and Enrol prompts
 *    sign-in instead of writing anything anonymously.
 */
export function Catalog() {
  const { user, isAuthenticated, isLoading: authLoading } = useAuth();
  if (authLoading) return <CardsSkeleton count={6} />;
  return isAuthenticated && user ? <MemberCatalog /> : <GuestCatalog />;
}

/** Programme-category chips + search, shared by both audiences. */
function CatalogFilters({
  programmes,
  selected,
  onSelect,
  search,
  onSearch,
}: {
  programmes: Array<{ code: string; name: string; course_count?: number }>;
  selected: string | null;
  onSelect: (code: string | null) => void;
  search: string;
  onSearch: (value: string) => void;
}) {
  return (
    <div className="mb-5 space-y-3">
      <label className="block max-w-md">
        <span className="sr-only">Search courses</span>
        <input
          type="search"
          value={search}
          onChange={(e) => onSearch(e.target.value)}
          placeholder="Search by course code or title…"
          className="input text-sm w-full"
        />
      </label>
      {programmes.length > 0 && (
        <div
          className="flex flex-wrap gap-2"
          role="group"
          aria-label="Browse by programme"
        >
          <button
            onClick={() => onSelect(null)}
            aria-pressed={selected === null}
            className={`px-3 py-1.5 text-xs font-medium rounded-full border transition-colors ${
              selected === null
                ? 'bg-primary-600 text-white border-primary-600'
                : 'border-neutral-300 text-neutral-700 hover:bg-neutral-50'
            }`}
          >
            All programmes
          </button>
          {programmes.map((p) => (
            <button
              key={p.code}
              onClick={() => onSelect(selected === p.code ? null : p.code)}
              aria-pressed={selected === p.code}
              title={p.name}
              className={`px-3 py-1.5 text-xs font-medium rounded-full border transition-colors ${
                selected === p.code
                  ? 'bg-primary-600 text-white border-primary-600'
                  : 'border-neutral-300 text-neutral-700 hover:bg-neutral-50'
              }`}
            >
              {p.code} · {p.name}
              {p.course_count !== undefined ? ` (${p.course_count})` : ''}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function matchesSearch(course: { code: string; title: string }, search: string) {
  const q = search.trim().toLowerCase();
  return (
    !q ||
    course.code.toLowerCase().includes(q) ||
    course.title.toLowerCase().includes(q)
  );
}

/* ── Guest catalogue (signed out) ─────────────────────────────────────── */

function GuestCatalog() {
  const [selectedCourseId, setSelectedCourseId] = useState<number | null>(null);
  const [program, setProgram] = useState<string | null>(null);
  const [search, setSearch] = useState('');

  const { data, isLoading, isError } = useQuery({
    queryKey: ['public-catalog'],
    queryFn: async () => (await publicCatalogApi.list()).data,
  });

  const courses = useMemo(
    () =>
      (data?.courses ?? []).filter(
        (c) =>
          (!program || c.program?.code === program) &&
          matchesSearch(c, search),
      ),
    [data, program, search],
  );

  if (isLoading) return <CardsSkeleton count={6} />;

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Course Catalog</h1>
        <p className="text-sm text-neutral-500 mt-1">
          Browse our published training courses by programme. Sign in to
          enrol.
        </p>
      </div>

      <CatalogFilters
        programmes={data?.programmes ?? []}
        selected={program}
        onSelect={setProgram}
        search={search}
        onSearch={setSearch}
      />

      {isError ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          The catalogue could not be loaded. Please try again shortly.
        </div>
      ) : courses.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No published courses match at this time.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {courses.map((course) => (
            <div
              key={course.id}
              className="bg-white border border-neutral-200 rounded-lg overflow-hidden hover:border-primary-300 transition-colors"
            >
              <CourseBanner
                image={course.banner_image}
                alt={course.banner_alt_text}
                decorative={course.banner_is_decorative}
                themeColor={course.theme_color}
                bannerStyle={course.banner_style}
                subtitle={course.program?.name || undefined}
                heightClass="h-24"
              />
              <div className="p-5">
                <div className="flex items-start justify-between mb-2">
                  <div className="min-w-0">
                    <span className="text-xs font-medium text-primary-700 bg-primary-50 px-2 py-0.5 rounded">
                      {course.code}
                    </span>
                    {course.program && (
                      <span className="text-xs font-medium text-neutral-600 bg-neutral-100 px-2 py-0.5 rounded ms-1.5">
                        {course.program.code}
                      </span>
                    )}
                    <h3 className="text-sm font-semibold text-neutral-900 mt-1.5">
                      {course.title}
                    </h3>
                  </div>
                  <span className="text-xs text-neutral-500">
                    {course.credits} cr
                  </span>
                </div>
                {course.description && (
                  <p className="text-xs text-neutral-500 mb-3 line-clamp-3">
                    {course.description}
                  </p>
                )}
                <div className="text-xs text-neutral-500 mb-3">
                  {course.open_offering_count} open section
                  {course.open_offering_count === 1 ? '' : 's'}
                </div>
                <button
                  onClick={() => setSelectedCourseId(course.id)}
                  className="w-full text-sm px-3 py-2 border border-primary-200 text-primary-700 rounded-md hover:bg-primary-50 transition-colors font-medium"
                >
                  View course
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <GuestCourseModal
        courseId={selectedCourseId}
        onClose={() => setSelectedCourseId(null)}
      />
    </div>
  );
}

function GuestCourseModal({
  courseId,
  onClose,
}: {
  courseId: number | null;
  onClose: () => void;
}) {
  const { data: course } = useQuery({
    queryKey: ['public-catalog-course', courseId],
    queryFn: async () => (await publicCatalogApi.get(courseId!)).data,
    enabled: !!courseId,
  });
  const offerings = course?.offerings ?? [];

  return (
    <Modal
      open={!!courseId}
      onClose={onClose}
      title={course?.title || 'Course Detail'}
    >
      <div className="space-y-4">
        {course && (
          <div className="text-sm space-y-1">
            <p>
              <span className="text-neutral-500">Code:</span>{' '}
              <span className="font-medium">{course.code}</span>
              {course.program && (
                <>
                  {' · '}
                  <span className="text-neutral-500">Programme:</span>{' '}
                  <span className="font-medium">
                    {course.program.code} — {course.program.name}
                  </span>
                </>
              )}
            </p>
            <p>
              <span className="text-neutral-500">Credits:</span>{' '}
              <span className="font-medium">{course.credits}</span>
              {' · '}
              <span className="text-neutral-500">Level:</span>{' '}
              <span className="font-medium">{course.level}</span>
            </p>
            {course.description && (
              <div>
                <span className="text-neutral-500">Description:</span>
                <p className="mt-1 text-neutral-700">{course.description}</p>
              </div>
            )}
            {course.learning_objectives && (
              <div>
                <span className="text-neutral-500">Learning Objectives:</span>
                <p className="mt-1 text-neutral-700">
                  {course.learning_objectives}
                </p>
              </div>
            )}
          </div>
        )}

        <div className="border-t border-neutral-200 pt-4">
          <h4 className="text-sm font-semibold text-neutral-900 mb-3">
            Open Sections ({offerings.length})
          </h4>
          {offerings.length === 0 ? (
            <p className="text-sm text-neutral-500">
              No sections currently open for enrollment.
            </p>
          ) : (
            <div className="space-y-2">
              {offerings.map((off) => (
                <div
                  key={off.id}
                  className="border border-neutral-200 rounded-md px-3 py-2.5 flex items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <span className="text-sm font-medium text-neutral-900">
                      Section {off.section}
                    </span>
                    <span className="text-xs text-neutral-500 ms-2">
                      {off.term_name}
                    </span>
                    {off.instructor_name && (
                      <div className="text-xs text-neutral-500">
                        {off.instructor_name}
                      </div>
                    )}
                    {off.schedule_days && (
                      <div className="text-xs text-neutral-500">
                        {off.schedule_days}
                        {off.schedule_start_time
                          ? ` ${off.schedule_start_time.slice(0, 5)}`
                          : ''}
                        {off.location ? ` · ${off.location}` : ''}
                      </div>
                    )}
                  </div>
                  {/* Enrolling needs an account: prompt sign-in, never an
                      anonymous write. */}
                  <Link
                    to="/login"
                    state={{ from: '/catalog' }}
                    className="shrink-0 text-xs px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors font-medium"
                  >
                    Sign in to enrol
                  </Link>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}

/* ── Member catalogue (signed in) ─────────────────────────────────────── */

function MemberCatalog() {
  const { user } = useAuth();
  const [selectedCourseId, setSelectedCourseId] = useState<number | null>(null);
  const [program, setProgram] = useState<string | null>(null);
  const [search, setSearch] = useState('');

  // Shared with /courses: one cache entry, one page size. Asking for the
  // API default here while Courses asked for 500 meant whichever page
  // mounted second silently inherited the other's truncation.
  const { courses, isLoading } = useCourses();

  const { data: myCourses } = useQuery({
    queryKey: ['student-my-courses'],
    queryFn: async () => {
      const res = await studentApi.myCourses();
      return res.data;
    },
    enabled: user?.role === 'student',
  });

  // Build enrolled offering IDs set for quick lookup
  const enrolledOfferingIds = new Set<number>(
    (myCourses?.enrolled_courses as any[] | undefined)?.map((c: { offering_id: number }) => c.offering_id) ?? []
  );

  const activeCourses = useMemo(
    () =>
      ((courses as any[] | undefined) ?? []).filter((c: any) => c.is_active),
    [courses],
  );
  const programmes = useMemo(() => {
    const byCode = new Map<string, { code: string; name: string; course_count: number }>();
    for (const c of activeCourses) {
      if (!c.program_code) continue;
      const entry = byCode.get(c.program_code) ?? {
        code: c.program_code,
        name: c.program_name || c.program_code,
        course_count: 0,
      };
      entry.course_count += 1;
      byCode.set(c.program_code, entry);
    }
    return [...byCode.values()].sort((a, b) => a.code.localeCompare(b.code));
  }, [activeCourses]);
  const visibleCourses = activeCourses.filter(
    (c: any) =>
      (!program || c.program_code === program) && matchesSearch(c, search),
  );

  if (isLoading) return <CardsSkeleton count={6} />;

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Course Catalog</h1>
        <p className="text-sm text-neutral-500 mt-1">
          Browse available courses and enroll in open sections.
        </p>
      </div>

      <CatalogFilters
        programmes={programmes}
        selected={program}
        onSelect={setProgram}
        search={search}
        onSearch={setSearch}
      />

      {visibleCourses.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No courses available at this time.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {visibleCourses.map((course) => (
            <div
              key={course.id}
              className="bg-white border border-neutral-200 rounded-lg overflow-hidden hover:border-primary-300 transition-colors"
            >
              {/* Banner from the course's offering, above the card body.
                  Image only — the code and title are in the body below, so
                  repeating them over the image would just double them up. */}
              <CourseBanner
                image={course.banner_image}
                alt={course.banner_alt_text}
                decorative={course.banner_is_decorative}
                themeColor={course.theme_color}
                bannerStyle={course.banner_style}
                subtitle={course.term_name || undefined}
                heightClass="h-24"
              />
              <div className="p-5">
              <div className="flex items-start justify-between mb-2">
                <div>
                  <span className="text-xs font-medium text-primary-700 bg-primary-50 px-2 py-0.5 rounded">
                    {course.code}
                  </span>
                  {course.program_code && (
                    <span className="text-xs font-medium text-neutral-600 bg-neutral-100 px-2 py-0.5 rounded ms-1.5">
                      {course.program_code}
                    </span>
                  )}
                  <h3 className="text-sm font-semibold text-neutral-900 mt-1.5">{course.title}</h3>
                </div>
                <span className="text-xs text-neutral-500">{course.credits} cr</span>
              </div>
              <div className="text-xs text-neutral-500 mb-3">
                {course.department_name || '—'} · {course.level}
              </div>
              <button
                onClick={() => setSelectedCourseId(course.id)}
                className="w-full text-sm px-3 py-2 border border-primary-200 text-primary-700 rounded-md hover:bg-primary-50 transition-colors font-medium"
              >
                View Offerings
              </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Course detail + offerings modal */}
      <CatalogDetailModal
        courseId={selectedCourseId}
        onClose={() => setSelectedCourseId(null)}
        enrolledOfferingIds={enrolledOfferingIds}
      />
    </div>
  );
}

function CatalogDetailModal({
  courseId,
  onClose,
  enrolledOfferingIds,
}: {
  courseId: number | null;
  onClose: () => void;
  enrolledOfferingIds: Set<number>;
}) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const isStudent = user?.role === 'student';

  const { data: course } = useQuery({
    queryKey: ['course', courseId],
    queryFn: async () => {
      const res = await coursesApi.get(courseId!);
      return res.data;
    },
    enabled: !!courseId,
  });

  const { data: offeringsResp } = useQuery({
    queryKey: ['offerings', courseId],
    queryFn: async () => {
      const res = await offeringsApi.list({ course_id: String(courseId) });
      return res.data;
    },
    enabled: !!courseId,
  });
  const offerings = unpackList(offeringsResp);

  const enrollMutation = useMutation({
    mutationFn: (offeringId: number) =>
      addDropRequestsApi.create({
        student: user!.id,
        course_offering: offeringId,
        request_type: 'add',
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['add-drop-requests'] });
    },
  });

  // Direct self-enrollment (Blackboard parity #12) — bypasses add/drop review
  const selfEnrollMutation = useMutation({
    mutationFn: async ({ offering, code }: { offering: CourseOffering; code?: string }) => {
      const res = await offeringsApi.selfEnroll(offering.id, code);
      return res.data;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['student-my-courses'] });
      queryClient.invalidateQueries({ queryKey: ['course-offerings'] });
    },
  });

  const handleSelfEnroll = (offering: CourseOffering) => {
    const code = offering.requires_access_code
      ? window.prompt('This course requires an access code:') ?? undefined
      : undefined;
    if (offering.requires_access_code && !code) return;
    selfEnrollMutation.mutate({ offering, code });
  };

  // Filter offerings to only open ones (students shouldn't self-enroll into closed/cancelled)
  const openOfferings = offerings?.filter((o) => o.status === 'open') ?? [];

  return (
    <Modal open={!!courseId} onClose={onClose} title={course?.title || 'Course Detail'}>
      <div className="space-y-4">
        {course && (
          <div className="text-sm space-y-1">
            <p><span className="text-neutral-500">Code:</span> <span className="font-medium">{course.code}</span></p>
            <p><span className="text-neutral-500">Credits:</span> <span className="font-medium">{course.credits}</span></p>
            <p><span className="text-neutral-500">Level:</span> <span className="font-medium">{course.level}</span></p>
            {course.description && (
              <div>
                <span className="text-neutral-500">Description:</span>
                <p className="mt-1 text-neutral-700">{course.description}</p>
              </div>
            )}
            {course.learning_objectives && (
              <div>
                <span className="text-neutral-500">Learning Objectives:</span>
                <p className="mt-1 text-neutral-700">{course.learning_objectives}</p>
              </div>
            )}
          </div>
        )}

        <div className="border-t border-neutral-200 pt-4">
          <h4 className="text-sm font-semibold text-neutral-900 mb-3">
            Open Sections ({openOfferings.length})
          </h4>
          {openOfferings.length === 0 ? (
            <p className="text-sm text-neutral-500">No sections currently open for enrollment.</p>
          ) : (
            <div className="space-y-2">
              {openOfferings.map((off) => (
                <OfferingCard
                  key={off.id}
                  offering={off}
                  alreadyEnrolled={enrolledOfferingIds.has(off.id)}
                  pending={enrollMutation.variables === off.id || enrollMutation.isPending || (selfEnrollMutation.variables as any)?.offering?.id === off.id && selfEnrollMutation.isPending}
                  onEnroll={() =>
                    off.self_enrollment_enabled
                      ? handleSelfEnroll(off)
                      : enrollMutation.mutate(off.id)
                  }
                  isSelfEnroll={!!off.self_enrollment_enabled}
                  isStudent={isStudent}
                />
              ))}
            </div>
          )}
          {enrollMutation.isSuccess && (
            <div className="p-3 mt-3 text-sm rounded-md bg-green-50 border border-green-200 text-green-700">
              ✓ Enrollment request submitted! An administrator will review it.
            </div>
          )}
          {selfEnrollMutation.isSuccess && (
            <div className="p-3 mt-3 text-sm rounded-md bg-green-50 border border-green-200 text-green-700">
              ✓ You are enrolled! Find the course under My Courses.
            </div>
          )}
          {selfEnrollMutation.isError && (
            <div className="p-3 mt-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
              {(selfEnrollMutation.error as any)?.response?.data?.detail?.[0]
                || (selfEnrollMutation.error as any)?.response?.data?.detail
                || 'Self-enrollment failed.'}
            </div>
          )}
          {enrollMutation.isError && (
            <div className="p-3 mt-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
              {(enrollMutation.error as any)?.response?.data?.detail || 'Failed to submit enrollment request.'}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}

function OfferingCard({
  offering,
  alreadyEnrolled,
  pending,
  onEnroll,
  isSelfEnroll,
  isStudent,
}: {
  offering: CourseOffering;
  alreadyEnrolled: boolean;
  pending: boolean;
  onEnroll: () => void;
  isSelfEnroll?: boolean;
  isStudent: boolean;
}) {
  const pct = offering.capacity > 0 ? offering.enrollment_count / offering.capacity : 0;
  const barColor = pct >= 0.9 ? 'bg-red-500' : pct >= 0.7 ? 'bg-yellow-500' : 'bg-green-500';

  return (
    <div className="border border-neutral-200 rounded-md px-3 py-2.5">
      <div className="flex items-center justify-between">
        <div>
          <span className="text-sm font-medium text-neutral-900">Section {offering.section}</span>
          <span className="text-xs text-neutral-500 ml-2">{offering.term_name}</span>
          {offering.schedule_days && (
            <span className="text-xs text-neutral-500 ml-2">
              {offering.schedule_days} {offering.schedule_start_time}–{offering.schedule_end_time}
            </span>
          )}
        </div>
        {isStudent && (
          alreadyEnrolled ? (
            <span className="text-xs px-2 py-0.5 rounded-full bg-green-50 text-green-700 font-medium">
              Enrolled
            </span>
          ) : (
            <button
              onClick={onEnroll}
              disabled={pending}
              className="text-xs px-3 py-1 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors disabled:opacity-50"
            >
              {pending
                ? isSelfEnroll ? 'Joining...' : 'Requesting...'
                : isSelfEnroll ? 'Join' : 'Enroll'}
            </button>
          )
        )}
      </div>
      <div className="mt-1.5 flex items-center gap-2">
        <div className="flex-1 h-1.5 bg-neutral-100 rounded-full overflow-hidden">
          <div className={`h-full rounded-full ${barColor}`} style={{ width: `${Math.min(pct * 100, 100)}%` }} />
        </div>
        <span className="text-xs text-neutral-500 tabular-nums">
          {offering.enrollment_count}/{offering.capacity}
        </span>
      </div>
      {offering.location && (
        <div className="text-xs text-neutral-500 mt-1">📍 {offering.location}</div>
      )}
    </div>
  );
}
