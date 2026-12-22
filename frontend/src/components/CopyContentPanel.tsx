/**
 * Copy Content between courses (P3 B2 — Blackboard "Copy Content").
 *
 * Pick a source course, tick whole modules (subtree included) and/or
 * individual items, and copy them into the current course. The server
 * requires staff standing on BOTH courses, deep-copies items + blocks
 * with new ids, preserves published state, and appends after existing
 * content — this panel is selection + summary only.
 *
 * `initialSourceCourseId` / `initialModuleId` let the module "…" menu
 * open the panel pre-loaded with this course and that module ticked
 * (duplicate-a-module), while the add-content menu opens it blank.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Modal } from './Modal';
import {
  contentCopyApi,
  contentItemsApi,
  coursesApi,
  modulesApi,
  type ContentCopyResult,
} from '@/api/courses';
import { unpackList } from '@/api/pagination';

interface SourceModule {
  id: number;
  title: string;
  parent?: number | null;
  is_published: boolean;
  items: Array<{ id: number; title: string; is_published: boolean }>;
}

export function CopyContentPanel({
  open,
  onClose,
  targetCourseId,
  initialSourceCourseId,
  initialModuleId,
}: {
  open: boolean;
  onClose: () => void;
  targetCourseId: number;
  initialSourceCourseId?: number;
  initialModuleId?: number;
}) {
  const queryClient = useQueryClient();
  const [sourceCourseId, setSourceCourseId] = useState<number | null>(null);
  const [selectedModules, setSelectedModules] = useState<Set<number>>(new Set());
  const [selectedItems, setSelectedItems] = useState<Set<number>>(new Set());
  const [result, setResult] = useState<ContentCopyResult | null>(null);
  const [error, setError] = useState('');
  const seededFor = useRef<string>('');

  // Seed/reset each time the panel opens (the module menu passes a
  // pre-ticked module; the add menu passes nothing).
  useEffect(() => {
    if (!open) return;
    const key = `${initialSourceCourseId ?? ''}:${initialModuleId ?? ''}:${Date.now()}`;
    if (seededFor.current === key) return;
    seededFor.current = key;
    setSourceCourseId(initialSourceCourseId ?? null);
    setSelectedModules(
      initialModuleId ? new Set([initialModuleId]) : new Set(),
    );
    setSelectedItems(new Set());
    setResult(null);
    setError('');
  }, [open, initialSourceCourseId, initialModuleId]);

  const { data: coursesResp } = useQuery({
    queryKey: ['copy-content-courses'],
    queryFn: async () => (await coursesApi.list({ page_size: '500' })).data,
    enabled: open,
  });
  const courses = unpackList(coursesResp) as Array<{
    id: number;
    code: string;
    title: string;
  }>;

  const { data: outline, isLoading: outlineLoading, isError: outlineError } =
    useQuery({
      queryKey: ['copy-content-outline', sourceCourseId],
      queryFn: async (): Promise<SourceModule[]> => {
        const modules = unpackList(
          (await modulesApi.list({ course_id: String(sourceCourseId) })).data,
        ) as Array<Omit<SourceModule, 'items'>>;
        // Items are listed per module by the API; fetch them in parallel.
        return Promise.all(
          modules.map(async (mod) => ({
            ...mod,
            items: unpackList(
              (await contentItemsApi.list({ module_id: String(mod.id) })).data,
            ) as SourceModule['items'],
          })),
        );
      },
      enabled: open && !!sourceCourseId,
    });

  const copyMutation = useMutation({
    mutationFn: () =>
      contentCopyApi.copy({
        source_course: sourceCourseId!,
        target_course: targetCourseId,
        module_ids: [...selectedModules],
        content_item_ids: [...selectedItems],
      }),
    onSuccess: (res) => {
      setResult(res.data);
      setError('');
      queryClient.invalidateQueries({ queryKey: ['modules'] });
      queryClient.invalidateQueries({ queryKey: ['content-items'] });
    },
    onError: (err) => {
      const data = (err as any)?.response?.data;
      const detail = Array.isArray(data?.detail)
        ? data.detail.join(' ')
        : data?.detail;
      setError(detail || 'Copy failed. You need staff access to both courses.');
    },
  });

  const selectionCount = selectedModules.size + selectedItems.size;
  const targetCourse = useMemo(
    () => courses.find((c) => c.id === targetCourseId),
    [courses, targetCourseId],
  );

  const toggle = (
    set: Set<number>,
    apply: (next: Set<number>) => void,
    id: number,
  ) => {
    const next = new Set(set);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    apply(next);
  };

  return (
    <Modal open={open} onClose={onClose} title="Copy Content">
      <div className="space-y-4">
        <p className="text-sm text-neutral-600">
          Copy modules or items from another course into{' '}
          <span className="font-medium text-neutral-900">
            {targetCourse ? `${targetCourse.code} — ${targetCourse.title}` : 'this course'}
          </span>
          . Copies are independent (new items, published state preserved) and
          are appended after the existing content. You must be staff on both
          courses.
        </p>

        <label className="block">
          <span className="block text-xs font-medium text-neutral-700 mb-1">
            Source course
          </span>
          <select
            value={sourceCourseId ?? ''}
            onChange={(e) => {
              setSourceCourseId(e.target.value ? Number(e.target.value) : null);
              setSelectedModules(new Set());
              setSelectedItems(new Set());
              setResult(null);
              setError('');
            }}
            className="input text-sm w-full"
          >
            <option value="">Select a course…</option>
            {courses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} — {c.title}
                {c.id === targetCourseId ? ' (this course)' : ''}
              </option>
            ))}
          </select>
        </label>

        {sourceCourseId && outlineLoading && (
          <p className="text-sm text-neutral-500">Loading source content…</p>
        )}
        {sourceCourseId && outlineError && (
          <p className="text-sm text-red-600" role="alert">
            Could not load that course&apos;s content — staff access to the
            source course is required.
          </p>
        )}
        {outline && outline.length === 0 && (
          <p className="text-sm text-neutral-500">
            The source course has no modules yet.
          </p>
        )}

        {outline && outline.length > 0 && (
          <div className="max-h-80 overflow-y-auto border border-neutral-200 rounded-md divide-y divide-neutral-100">
            {outline.map((mod) => {
              const moduleSelected = selectedModules.has(mod.id);
              return (
                <div key={mod.id} className="px-3 py-2">
                  <label className="flex items-center gap-2 text-sm font-medium text-neutral-900">
                    <input
                      type="checkbox"
                      checked={moduleSelected}
                      onChange={() =>
                        toggle(selectedModules, setSelectedModules, mod.id)
                      }
                      className="w-4 h-4 text-primary-600 border-neutral-300 rounded"
                    />
                    <span className="min-w-0 truncate">{mod.title}</span>
                    <span className="text-xs font-normal text-neutral-500">
                      {mod.items.length} item{mod.items.length === 1 ? '' : 's'}
                      {mod.is_published ? '' : ' · unpublished'}
                    </span>
                  </label>
                  {mod.items.length > 0 && (
                    <div className="ms-6 mt-1 space-y-1">
                      {mod.items.map((item) => (
                        <label
                          key={item.id}
                          className={`flex items-center gap-2 text-sm ${
                            moduleSelected
                              ? 'text-neutral-400'
                              : 'text-neutral-700'
                          }`}
                        >
                          <input
                            type="checkbox"
                            disabled={moduleSelected}
                            checked={moduleSelected || selectedItems.has(item.id)}
                            onChange={() =>
                              toggle(selectedItems, setSelectedItems, item.id)
                            }
                            className="w-4 h-4 text-primary-600 border-neutral-300 rounded"
                          />
                          <span className="min-w-0 truncate">{item.title}</span>
                          {!item.is_published && (
                            <span className="text-xs text-neutral-400">
                              unpublished
                            </span>
                          )}
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {error && (
          <p className="text-sm text-red-600" role="alert">
            {error}
          </p>
        )}
        {result && (
          <div className="p-3 text-sm rounded-md bg-green-50 border border-green-200 text-green-800">
            Copied {result.modules_copied} module
            {result.modules_copied === 1 ? '' : 's'} and{' '}
            {result.content_items_copied} item
            {result.content_items_copied === 1 ? '' : 's'}
            {result.blocks_copied > 0
              ? ` (${result.blocks_copied} document blocks)`
              : ''}
            .
            {result.warnings.map((w) => (
              <p key={w} className="mt-1 text-amber-800">
                {w}
              </p>
            ))}
          </div>
        )}

        <div className="flex items-center justify-end gap-3 pt-1">
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            {result ? 'Done' : 'Cancel'}
          </button>
          <button
            onClick={() => copyMutation.mutate()}
            disabled={
              !sourceCourseId || selectionCount === 0 || copyMutation.isPending
            }
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {copyMutation.isPending
              ? 'Copying…'
              : `Copy ${selectionCount > 0 ? `(${selectionCount})` : ''}`}
          </button>
        </div>
      </div>
    </Modal>
  );
}
