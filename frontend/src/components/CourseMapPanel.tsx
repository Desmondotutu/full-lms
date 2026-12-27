import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { courseMapApi } from '@/api/courseMap';

interface Props {
  courseId: number;
}

export function CourseMapPanel({ courseId }: Props) {
  const { t } = useTranslation();
  const { data, isLoading, isError } = useQuery({
    queryKey: ['course-map', courseId],
    queryFn: async () => {
      const res = await courseMapApi.learner(courseId);
      return res.data;
    },
    enabled: !!courseId,
  });

  if (isLoading) return <div className="text-sm text-neutral-500">{t('common.loading')}</div>;
  if (isError) return <div className="text-sm text-neutral-500">{t('courseMap.error')}</div>;

  // No course id, or a course with no modules yet: a clean empty state,
  // not an error. The endpoint returns 200 with modules: [] for a course
  // without map data, so this is the normal "nothing here yet" case.
  const modules = Array.isArray(data?.modules) ? data.modules : [];
  if (!courseId || modules.length === 0) {
    return (
      <div className="bg-white border border-neutral-200 rounded-lg p-4">
        <h3 className="text-sm font-semibold text-neutral-900 mb-2">{t('courseMap.title')}</h3>
        <p className="text-sm text-neutral-500">{t('courseMap.empty')}</p>
      </div>
    );
  }

  const covered = data?.covered_count ?? modules.filter((m) => m.status === 'covered').length;
  const total = data?.total_count ?? modules.length;
  const nextModule = modules.find((m) => m.id === data?.next_remaining_module_id);

  return (
    <div className="bg-white border border-neutral-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-neutral-900 mb-2">{t('courseMap.title')}</h3>
      <p className="text-xs text-neutral-500 mb-3">
        {t('courseMap.progress', { covered, total })}
      </p>
      <ul className="space-y-1">
        {modules.map((m) => (
          <li key={m.id} className="flex items-center gap-2 text-sm">
            <span className={m.status === 'covered' ? 'text-green-600' : 'text-neutral-400'}>
              {m.status === 'covered' ? '✓' : '○'}
            </span>
            <span className={m.status === 'covered' ? 'text-neutral-500 line-through' : 'text-neutral-800'}>
              {m.title}
            </span>
          </li>
        ))}
      </ul>
      {nextModule && (
        <p className="mt-3 text-xs text-primary-600">
          {t('common.next')}: {nextModule.title}
        </p>
      )}
    </div>
  );
}
