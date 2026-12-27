/**
 * Messages — GLOBAL-VIEWS-SPEC §1 primary-nav entry.
 *
 * Uses the live CourseChat component across the user's enrolled/taught
 * offerings. Role-aware: staff see all their sections; students see their
 * enrolled sections.
 */
import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { CourseChat } from '@/components/CourseChat';
import { offeringsApi } from '@/api/courses';
import { teachingApi } from '@/api/teaching';
import { useAuth } from '@/hooks/useAuth';
import { unpackList } from '@/api/pagination';

export function MessagesPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const isStaff = [
    'instructor', 'institution_admin', 'platform_admin',
  ].includes(user?.role ?? '');

  const { data: myCourses, isLoading: myCoursesLoading } = useQuery({
    queryKey: ['student-my-courses'],
    queryFn: async () => {
      const { studentApi } = await import('@/api/student');
      const res = await studentApi.myCourses();
      return res.data;
    },
    enabled: !isStaff,
  });
  const studentOfferingIds = useMemo(
    () =>
      ((myCourses?.enrolled_courses as any[] | undefined) ?? []).map(
        (c: { offering_id: number }) => c.offering_id,
      ),
    [myCourses],
  );

  const { data: offeringsResp, isLoading: offeringsLoading } = useQuery({
    queryKey: ['messages-offerings'],
    queryFn: async () => {
      const res = await offeringsApi.list({ page_size: '200' });
      return res.data;
    },
    enabled: isStaff,
  });
  const staffOfferingIds = useMemo(
    () => unpackList<{ id: number }>(offeringsResp).map((o) => o.id),
    [offeringsResp],
  );

  const { data: assignmentsResp, isLoading: assignmentsLoading } = useQuery({
    queryKey: ['messages-assignments'],
    queryFn: async () => {
      const res = await teachingApi.listAssignments();
      return res.data;
    },
    enabled: isStaff,
  });
  const assignmentOfferingIds = useMemo(
    () => unpackList<{ offering: number }>(assignmentsResp).map((a) => a.offering),
    [assignmentsResp],
  );

  const offeringIds = isStaff
    ? Array.from(new Set([...staffOfferingIds, ...assignmentOfferingIds]))
    : studentOfferingIds;

  return (
    <div className="max-w-4xl">
      <h1 className="text-2xl font-bold text-neutral-900 mb-1">{t('nav.messages')}</h1>
      <p className="text-sm text-neutral-500 mb-6">
        Course conversations for your sections.
      </p>
      {(isStaff ? offeringsLoading || assignmentsLoading : myCoursesLoading) ? (
        <div className="animate-pulse h-40 bg-neutral-100 rounded-lg" aria-label="Loading messages" />
      ) : offeringIds.length === 0 ? (
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">
            {isStaff
              ? 'No course sections found. Messages appear once you teach or manage a course.'
              : 'Enroll in a course to join its conversations.'}
          </p>
        </div>
      ) : (
        <CourseChat offeringIds={offeringIds} isStaff={isStaff} currentUserId={user?.id ?? 0} />
      )}
    </div>
  );
}
