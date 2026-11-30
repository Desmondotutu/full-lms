import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { contentProgressApi } from '@/api/contentDelivery';

interface Props {
  moduleId: number;
  courseId: number;
  items: any[];
  /** Instructor flag: renders the collapsible TOC panel (LM-I01..04). */
  canEdit?: boolean;
  /** Opens an item in the overlay layer (LM-I02 TOC jump / LM-S05 prev-next). */
  onOpenItem?: (itemId: number) => void;
}

/**
 * Learning Module student/instructor surface (§2.7 / §2.8 of the Ultra Course
 * View spec). Responsibilities:
 *  - LM-S01 sticky navigation bar (stays pinned during vertical scroll)
 *  - LM-S02 progress summary at module top (completed / started / not started)
 *  - LM-S03/LM-S04 Start → Continue → Completed + progress bar
 *  - LM-S05 previous/next navigation (opens target item in overlay)
 *  - LM-I01..I04 collapsible TOC that mirrors the item order & status
 */
export function LearningModuleViewer({ moduleId, courseId, items, canEdit, onOpenItem }: Props) {
  const queryClient = useQueryClient();
  const [tocOpen, setTocOpen] = useState(false);

  const { data: summary, isError } = useQuery({
    queryKey: ['content-progress-course', courseId],
    queryFn: async () => {
      const res = await contentProgressApi.courseSummary(courseId);
      return res.data;
    },
    enabled: !!courseId,
    refetchOnMount: 'always',
  });

  // If the course-summary call fails (e.g. the viewer is not an enrolled
  // student, or a student-preview session just ended), treat every item as
  // not-started instead of showing stale cached progress from a preview.
  const effectiveSummary = isError ? { items: [] } : summary;

  const statusOf = (itemId: number) => {
    const entry = effectiveSummary?.items?.find((i: any) => i.content_item_id === itemId);
    return entry?.status || 'not_started';
  };

  const completedCount = items.filter((i) => statusOf(i.id) === 'completed').length;
  const startedCount = items.filter((i) => statusOf(i.id) === 'started').length;
  const notStartedCount = items.length - completedCount - startedCount;
  const allDone = items.length > 0 && completedCount === items.length;
  const nextIncomplete = items.find((i) => statusOf(i.id) !== 'completed');

  const markStarted = useMutation({
    mutationFn: (id: number) => contentProgressApi.markStarted(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['content-progress-course', courseId] }),
  });
  const markCompleted = useMutation({
    mutationFn: (id: number) => contentProgressApi.markCompleted(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['content-progress-course', courseId] }),
  });

  const buttonLabel = allDone ? 'Completed' : (completedCount > 0 || startedCount > 0 ? 'Continue' : 'Start');

  const onAction = () => {
    const target = allDone ? items[0] : (nextIncomplete || items[0]);
    if (!target) return;
    if (statusOf(target.id) === 'not_started') markStarted.mutate(target.id);
    onOpenItem?.(target.id);
  };

  const progressPct = items.length ? Math.round((completedCount / items.length) * 100) : 0;

  const goTo = (itemId: number) => {
    onOpenItem?.(itemId);
  };

  // ── LM-S05: Previous/Next navigation between module items ──────────
  const nextIndex = items.findIndex((i: any) => i.id === (nextIncomplete || items[0])?.id);
  const prevItem = nextIndex > 0 ? items[nextIndex - 1] : null;
  const nextItem = nextIndex >= 0 && !allDone ? items[nextIndex] : null;

  const stepTo = (item: any) => {
    if (item && statusOf(item.id) === 'not_started') markStarted.mutate(item.id);
    goTo(item.id);
  };

  return (
    <div className="mt-3 border-t border-neutral-100 pt-3">
      {/* ── LM-S01 — sticky navigation bar: pinned during vertical scroll ── */}
      <div className="sticky top-0 z-20 -mx-1 px-1 pt-2 pb-2 bg-white border-b border-neutral-100 rounded-t-lg">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs font-semibold text-neutral-900 truncate">
            Module {moduleId} · {items.length} item{items.length === 1 ? '' : 's'}
          </p>
          <button
            type="button"
            onClick={onAction}
            aria-label={`Module action: ${buttonLabel}. ${completedCount} of ${items.length} items completed.`}
            className={`text-xs px-3 py-1.5 rounded-md font-medium transition-colors ${
              allDone
                ? 'bg-green-100 text-green-800 cursor-default'
                : 'bg-primary-600 text-white hover:bg-primary-700'
            }`}
          >
            {buttonLabel}
          </button>
        </div>
        <div
          className="mt-2 w-full h-2 bg-neutral-100 rounded-full overflow-hidden"
          role="progressbar"
          aria-valuenow={progressPct}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Module progress"
        >
          <div
            className="h-full bg-primary-600 transition-all"
            style={{ width: `${progressPct}%` }}
          />
        </div>
        <div className="mt-2 flex items-center justify-between gap-2">
          <button
            type="button"
            disabled={!prevItem}
            className="text-xs px-3 py-1.5 rounded-md border border-neutral-200 text-primary-600 hover:bg-primary-50 disabled:text-neutral-300 disabled:border-neutral-100 transition-colors"
            onClick={() => prevItem && stepTo(prevItem)}
            aria-label="Previous content item"
          >
            ← Previous
          </button>
          <button
            type="button"
            disabled={allDone}
            className="text-xs px-3 py-1.5 rounded-md border border-neutral-200 text-primary-600 hover:bg-primary-50 disabled:text-neutral-300 disabled:border-neutral-100 transition-colors"
            onClick={() => nextItem && stepTo(nextItem)}
            aria-label="Next content item"
          >
            Next →
          </button>
        </div>
      </div>

      {/* ── LM-S02 — progress summary at module top ── */}
      <div className="mt-2 flex items-center justify-between gap-2">
        <div
          className="text-xs text-neutral-600"
          title={`Completed: ${completedCount} · Started: ${startedCount} · Not started: ${notStartedCount} of ${items.length} items`}
        >
          Progress: {completedCount} completed · {startedCount} started · {notStartedCount} not started
        </div>
        <button
          type="button"
          onClick={() => setTocOpen((v) => !v)}
          aria-expanded={tocOpen}
          aria-controls="module-toc-list"
          className="text-xs px-2 py-1 rounded-md border border-neutral-200 text-neutral-600 hover:bg-neutral-50 transition-colors"
        >
          {tocOpen ? 'Hide contents' : 'Contents'}
        </button>
      </div>

      {/* ── LM-I01..I04 — collapsible TOC mirroring the student nav ── */}
      {canEdit && tocOpen && (
        <ul id="module-toc-list" className="mt-2 space-y-1 rounded-lg border border-neutral-200 bg-neutral-50 p-2">
          {items.map((it: any, idx: number) => {
            const st = statusOf(it.id);
            const isHidden = it.is_published === false;
            return (
              <li key={it.id}>
                <button
                  type="button"
                  onClick={() => goTo(it.id)}
                  className="w-full text-start px-2 py-1.5 rounded text-sm hover:bg-white transition-colors flex items-center gap-2"
                  title={isHidden ? 'Hidden from students' : undefined}
                >
                  <span className="text-[10px] text-neutral-400 tabular-nums">{idx + 1}.</span>
                  <span className={`flex-1 truncate ${st === 'completed' ? 'text-neutral-400 line-through' : 'text-neutral-800'}`}>
                    {it.title}
                  </span>
                  <span className="text-[10px] uppercase tracking-wide text-neutral-500">{st.replace('_', ' ')}</span>
                  {isHidden && (
                    <span className="text-[8px] text-neutral-600 uppercase text-xs capitalize">hidden</span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {items.length === 0 ? (
        <p className="text-xs text-neutral-500 py-2">No content items in this module yet.</p>
      ) : (
        <ul className="mt-3 space-y-1">
          {items.map((it: any) => {
            const st = statusOf(it.id);
            return (
              <li key={it.id} className="flex items-center justify-between py-1 text-sm">
                {/* LM-S03 — the row itself opens the item overlay: a title
                    students can read but not open is a dead end. */}
                <button
                  type="button"
                  onClick={() => goTo(it.id)}
                  disabled={!onOpenItem}
                  title={`Open ${it.title}`}
                  aria-label={`Open ${it.title}`}
                  className={`min-w-0 flex-1 truncate text-start rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ${
                    st === 'completed'
                      ? 'text-neutral-400 line-through hover:text-primary-600'
                      : 'text-neutral-800 hover:text-primary-700 hover:underline'
                  }`}
                >
                  {it.title}
                </button>
                <span className="flex items-center gap-2">
                  <span className="text-xs text-neutral-500">{st.replace('_', ' ')}</span>
                  {st !== 'completed' && (
                    <button
                      type="button"
                      className="text-xs text-primary-600 hover:text-primary-700"
                      onClick={() => markCompleted.mutate(it.id)}
                    >
                      Mark complete
                    </button>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
