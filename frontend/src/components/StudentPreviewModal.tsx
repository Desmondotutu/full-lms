import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Modal } from '@/components/Modal';
import { ContentItemViewer } from '@/components/ContentItemViewer';
import { LearningModuleViewer } from '@/components/LearningModuleViewer';
import {
  studentPreviewApi,
  type StudentPreviewModule,
  type StudentPreviewState,
} from '@/api/preview';

interface Props {
  open: boolean;
  courseId: number;
  courseCode?: string;
  courseTitle?: string;
  onClose: () => void;
}

/**
 * Student Preview modal (Blackboard Ultra parity).
 *
 * Entering creates the preview student — the instructor's username with
 * `_previewuser` appended, last name suffixed `_PreviewUser` — enrolls it
 * active in the course, and the session impersonates that student for the
 * learner API, so the modal shows the full student experience: learner-eyes
 * content with availability rules, lock reasons and real progress, plus the
 * Start/Continue/Completed learning-module flow.
 *
 * Exiting offers the Blackboard choice: save the preview student and its
 * data, or delete the preview user and everything it generated.
 */
export function StudentPreviewModal({
  open,
  courseId,
  courseCode,
  courseTitle,
  onClose,
}: Props) {
  const queryClient = useQueryClient();
  const [preview, setPreview] = useState<StudentPreviewState | null>(null);
  const [modules, setModules] = useState<StudentPreviewModule[]>([]);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [viewingItemId, setViewingItemId] = useState<number | null>(null);
  const [confirmingExit, setConfirmingExit] = useState(false);
  const [deleteData, setDeleteData] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const enter = useMutation({
    mutationFn: () => studentPreviewApi.enter(courseId),
    onSuccess: async (res) => {
      setPreview(res.data);
      const view = await studentPreviewApi.learnerView(courseId);
      setModules(view.data.modules ?? []);
    },
    onError: () => setError('Could not start student preview. Only course staff can preview a course.'),
  });

  const exit = useMutation({
    mutationFn: () => studentPreviewApi.exit(deleteData),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['student-preview-state'] });
      // Drop the cached progress so the instructor's own view never shows the
      // preview student's completed items after exiting preview.
      queryClient.removeQueries({ queryKey: ['content-progress-course', courseId] });
      onClose();
    },
  });

  useEffect(() => {
    if (!open) return;
    setPreview(null);
    setModules([]);
    setExpanded({});
    setViewingItemId(null);
    setConfirmingExit(false);
    setDeleteData(true);
    setError(null);
    enter.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, courseId]);

  const stats = useMemo(() => {
    let done = 0;
    let started = 0;
    let total = 0;
    for (const mod of modules) {
      for (const item of mod.content_items) {
        total += 1;
        if (item.progress_status === 'completed') done += 1;
        else if (item.progress_status === 'started') started += 1;
      }
    }
    return { done, started, total };
  }, [modules]);

  const previewUser = preview?.preview_user;

  const title = courseCode
    ? `Student Preview — ${courseCode}${courseTitle ? `: ${courseTitle}` : ''}`
    : 'Student Preview';

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      wide
    >
      {error && (
        <div className="p-4 text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg">
          {error}
        </div>
      )}

      {!error && !preview && (
        <div className="p-10 text-center text-sm text-neutral-500">
          Creating the preview student and loading the course…
        </div>
      )}

      {preview && (
        <div className="space-y-4">
          {/* Who the instructor is acting as */}
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-amber-400/70 text-amber-950" aria-hidden="true">
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
              </svg>
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-amber-950">
                Previewing as {previewUser?.first_name} {previewUser?.last_name}
              </p>
              <p className="text-xs text-amber-800 truncate">
                {previewUser?.email} · student · activity is recorded against this preview account
              </p>
            </div>
            <div className="text-right">
              <p className="text-xs text-amber-800">Progress</p>
              <p className="text-sm font-semibold text-amber-950 tabular-nums">
                {stats.done}/{stats.total} completed · {stats.started} started
              </p>
            </div>
          </div>

          {/* The course as the preview student sees it */}
          <div className="max-h-[52vh] overflow-y-auto space-y-2 pr-1">
            {modules.length === 0 && (
              <div className="p-8 text-center text-sm text-neutral-500 bg-white rounded-lg border border-neutral-200">
                No published content is available to students in this course yet.
              </div>
            )}
            {modules.map((mod) => {
              const isOpen = !!expanded[mod.id];
              const isLM = mod.container_type === 'learning_module';
              return (
                <div key={mod.id} className="border border-neutral-200 rounded-lg bg-white">
                  <button
                    type="button"
                    onClick={() => setExpanded((s) => ({ ...s, [mod.id]: !s[mod.id] }))}
                    aria-expanded={isOpen}
                    className="w-full flex items-center gap-2 px-4 py-3 text-left hover:bg-neutral-50 rounded-lg"
                  >
                    <span aria-hidden="true">{isLM ? '📘' : '📁'}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-medium text-neutral-900 truncate">
                        Module {mod.order}: {mod.title}
                      </span>
                      <span className="block text-xs text-neutral-500">
                        {isLM ? 'Learning Module' : 'Folder'} · {mod.content_items.length} items
                      </span>
                    </span>
                    <svg
                      className={`w-4 h-4 text-neutral-400 transition-transform ${isOpen ? 'rotate-180' : ''}`}
                      fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"
                    >
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                    </svg>
                  </button>

                  {isOpen && (
                    <div className="border-t border-neutral-100 px-4 pb-3">
                      {isLM && (
                        <LearningModuleViewer
                          moduleId={mod.id}
                          courseId={courseId}
                          items={mod.content_items as any[]}
                          canEdit={false}
                        />
                      )}
                      <ul className="divide-y divide-neutral-100">
                        {mod.content_items.map((item) => (
                          <li key={item.id} className="flex items-center gap-3 py-2">
                            <span
                              className={`mt-0.5 h-2 w-2 shrink-0 rounded-full ${
                                item.progress_status === 'completed'
                                  ? 'bg-green-500'
                                  : item.progress_status === 'started'
                                    ? 'bg-amber-400'
                                    : 'bg-neutral-300'
                              }`}
                              aria-hidden="true"
                            />
                            <div className="min-w-0 flex-1">
                              <p className="text-sm text-neutral-800 truncate">{item.title}</p>
                              <p className="text-xs text-neutral-500">
                                {item.content_type}
                                {item.is_formative ? ' · formative' : ''}
                              </p>
                            </div>
                            {item.locked ? (
                              <span
                                className="inline-flex items-center gap-1 text-[11px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-500"
                                title={item.lock_reason}
                              >
                                🔒 Locked
                              </span>
                            ) : (
                              <button
                                type="button"
                                onClick={() => setViewingItemId(item.id)}
                                className="text-xs font-medium text-primary-600 hover:text-primary-700"
                              >
                                View
                              </button>
                            )}
                            <span className="text-[11px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-500 capitalize">
                              {item.progress_status.replace('_', ' ')}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Exit: Blackboard's save-or-delete choice */}
          {!confirmingExit ? (
            <div className="flex justify-end border-t border-neutral-200 pt-3">
              <button
                type="button"
                onClick={() => setConfirmingExit(true)}
                className="text-sm px-3 py-1.5 bg-neutral-100 text-neutral-800 rounded-md hover:bg-neutral-200 transition-colors"
              >
                Exit Student Preview
              </button>
            </div>
          ) : (
            <div className="rounded-lg border border-neutral-200 bg-neutral-50 p-4 space-y-3">
              <p className="text-sm font-medium text-neutral-900">
                Save or delete the preview student?
              </p>
              <div className="space-y-1.5">
                <label className="flex items-start gap-2 text-sm text-neutral-700">
                  <input
                    type="radio"
                    name="preview-exit"
                    checked={!deleteData}
                    onChange={() => setDeleteData(false)}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="font-medium">Save</span> — keep {previewUser?.email} in the
                    course roster with its activity.
                  </span>
                </label>
                <label className="flex items-start gap-2 text-sm text-neutral-700">
                  <input
                    type="radio"
                    name="preview-exit"
                    checked={deleteData}
                    onChange={() => setDeleteData(true)}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="font-medium">Delete</span> — remove the preview user and all
                    of its course data.
                  </span>
                </label>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setConfirmingExit(false)}
                  className="text-sm px-3 py-1.5 bg-white border border-neutral-300 text-neutral-700 rounded-md hover:bg-neutral-50 transition-colors"
                >
                  Keep previewing
                </button>
                <button
                  type="button"
                  onClick={() => exit.mutate()}
                  disabled={exit.isPending}
                  className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors disabled:opacity-60"
                >
                  {exit.isPending
                    ? 'Exiting…'
                    : deleteData
                      ? 'Delete preview student & exit'
                      : 'Save preview student & exit'}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* The content item the preview student opened */}
      <ContentItemViewer
        open={viewingItemId !== null}
        onClose={() => setViewingItemId(null)}
        itemId={viewingItemId}
      />
    </Modal>
  );
}
