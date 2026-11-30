import { useQuery } from '@tanstack/react-query';
import apiClient from '@/api/client';

interface Props {
  courseId: number;
}

export function CourseMapPanel({ courseId }: Props) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['course-map', courseId],
    queryFn: async () => {
      const res = await apiClient.get('/course-map/', { params: { course_id: String(courseId) } });
      return res.data;
    },
    enabled: !!courseId,
  });

  if (isLoading) return <div className="text-sm text-neutral-500">Loading course map…</div>;
  if (isError || !data) return <div className="text-sm text-neutral-500">Course map unavailable.</div>;

  const modules = data.modules || [];
  const covered = data.covered_count ?? 0;
  const total = data.total_count ?? 0;

  return (
    <div className="bg-white border border-neutral-200 rounded-lg p-4">
      <h3 className="text-sm font-semibold text-neutral-900 mb-2">Course Map</h3>
      <p className="text-xs text-neutral-500 mb-3">
        {covered} of {total} modules covered
      </p>
      <ul className="space-y-1">
        {modules.map((m: any) => (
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
      {data.next_remaining_module_id && (
        <p className="mt-3 text-xs text-primary-600">
          Next: module #{data.next_remaining_module_id}
        </p>
      )}
    </div>
  );
}
