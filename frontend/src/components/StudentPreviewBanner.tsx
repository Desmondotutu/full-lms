import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { studentPreviewApi } from '@/api/preview';
import { useRoles } from '@/hooks/useRoles';
import { useNavigate } from 'react-router-dom';

/**
 * Student Preview mode banner (Blackboard Ultra parity, row #41).
 *
 * Rendered inside AppLayout. Polls the session-backed preview state;
 * when active, shows a sticky amber banner with the previewed course
 * and an Exit button. Instructors can enter preview from a course they
 * teach (CourseDetail header button).
 */
export function StudentPreviewBanner() {
  const { hasAnyRole } = useRoles();
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const isStaff = hasAnyRole(['institution_admin', 'platform_admin', 'instructor']);

  const { data: state } = useQuery({
    queryKey: ['student-preview-state'],
    queryFn: async () => {
      const res = await studentPreviewApi.state();
      return res.data;
    },
    enabled: isStaff,
    refetchInterval: 30_000,
    staleTime: 10_000,
  });

  const exitMutation = useMutation({
    mutationFn: () => studentPreviewApi.exit(),
    onSuccess: () => {
      const courseId = state?.course_id;
      queryClient.setQueryData(['student-preview-state'], { active: false });
      queryClient.invalidateQueries({ queryKey: ['student-my-courses'] });
      // Return to the course being previewed, not an empty My Courses.
      if (courseId) navigate(`/courses/${courseId}`);
    },
  });

  if (!isStaff || !state?.active) return null;

  return (
    <div
      role="status"
      className="sticky top-14 z-30 bg-amber-400/95 backdrop-blur text-amber-950 border-b border-amber-500/60 shadow-sm"
    >
      <div className="max-w-7xl mx-auto px-6 py-2 flex items-center justify-between gap-4">
        <p className="text-sm font-medium flex items-center gap-2 min-w-0">
          <svg className="w-4 h-4 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
          </svg>
          <span className="truncate">
            {t('preview.activeBanner', {
              course: `${state.course_code ?? ''} — ${state.course_title ?? ''}`.trim(),
            })}
          </span>
        </p>
        <button
          onClick={() => exitMutation.mutate()}
          disabled={exitMutation.isPending}
          className="flex-shrink-0 px-3 py-1 text-xs font-semibold bg-amber-950 text-amber-50 rounded-full hover:bg-black/80 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-950"
        >
          {exitMutation.isPending ? t('preview.exiting') : t('preview.exit')}
        </button>
      </div>
    </div>
  );
}
