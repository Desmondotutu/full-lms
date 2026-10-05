import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { coursesApi, offeringsApi } from '@/api/courses';
import { addDropRequestsApi } from '@/api/enrollments';
import { studentApi } from '@/api/student';
import { Modal } from '@/components/Modal';
import { useAuth } from '@/hooks/useAuth';
import { unpackList } from '@/api/pagination';
import { CardsSkeleton } from '@/components/Skeletons';
import type { CourseOffering } from '@/types/models';
import { CourseBanner } from '@/components/CourseBanner';
import { useCourses } from '@/hooks/useCourses';

export function Catalog() {
  const { user } = useAuth();
  const [selectedCourseId, setSelectedCourseId] = useState<number | null>(null);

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

  if (isLoading) return <CardsSkeleton count={6} />;

  const activeCourses = (courses as any[] | undefined)?.filter((c: any) => c.is_active) ?? [];

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Course Catalog</h1>
        <p className="text-sm text-neutral-500 mt-1">
          Browse available courses and enroll in open sections.
        </p>
      </div>

      {activeCourses.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No courses available at this time.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {activeCourses.map((course) => (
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
                subtitle={course.term_name || undefined}
                heightClass="h-24"
              />
              <div className="p-5">
              <div className="flex items-start justify-between mb-2">
                <div>
                  <span className="text-xs font-medium text-primary-700 bg-primary-50 px-2 py-0.5 rounded">
                    {course.code}
                  </span>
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
