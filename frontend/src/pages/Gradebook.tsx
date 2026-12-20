import { useEffect, useRef, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  componentsApi, gradeRecordsApi, gradebookReportApi, scoringApi,
  type CsvDiffResult,
  type GradebookReport,
  type GradebookReportNode,
  type GradebookReportRoster,
} from '@/api/gradebook';
import { offeringsApi } from '@/api/courses';
import { Modal } from '@/components/Modal';
import { useAuth } from '@/hooks/useAuth';
import { useToast } from '@/hooks/useToast';
import { unpackList } from '@/api/pagination';
import { TableSkeleton } from '@/components/Skeletons';
import type { CourseOffering, GradeRecord } from '@/types/models';

type Tab = 'grid' | 'grades' | 'components' | 'report';

interface GradebookProps {
  /**
   * When set, the gradebook is scoped to these offerings — the course view
   * passes the opened course's own offerings so the tab can never show
   * another course's grades, and the selector disappears when there is only
   * one (which it always is for a single section).
   */
  offerings?: CourseOffering[];
  /** Whether the viewer may mark grades *in this course*. */
  canGrade?: boolean;
}

export function Gradebook({ offerings: scopedOfferings, canGrade: canGradeProp }: GradebookProps = {}) {
  const { user } = useAuth();

  // Course-scoped when the caller says so; otherwise fall back to the
  // role-derived default, which is the standalone /gradebook page.
  const canGrade = canGradeProp ?? (user?.role === 'institution_admin' || user?.role === 'instructor');
  // Students open on their own report; staff open on the scoring grid.
  const [tab, setTab] = useState<Tab>(canGrade ? 'grid' : 'report');
  const [selectedOfferingId, setSelectedOfferingId] = useState<string>('');

  const { data: offeringsResp } = useQuery({
    queryKey: ['offerings', user?.role],
    queryFn: async () => {
      const params: Record<string, string> = {};
      if (user?.role === 'instructor') params.instructor_id = String(user.id);
      // Students may only pick a section whose gradebook they can open: the
      // server applies the same course-membership gate as the gradebook, so
      // the picker cannot offer a section that would answer 403.
      if (user?.role === 'student') params.member = '1';
      const res = await offeringsApi.list(params);
      return res.data;
    },
    // The course view already has this course's offerings; fetching every
    // offering in the institution here is what let the tab show unrelated ones.
    enabled: scopedOfferings === undefined,
    staleTime: 60_000,
  });
  const offerings = scopedOfferings ?? unpackList(offeringsResp);
  // Nothing to choose when the list has exactly one entry — which is the
  // usual case for a single-section course view. The standalone page keeps
  // its selector so a multi-course instructor can switch.
  const offeringsLoaded = scopedOfferings !== undefined || offeringsResp !== undefined;
  const noOfferings = offeringsLoaded && (offerings?.length ?? 0) === 0;
  const showSelector = (offerings?.length ?? 0) > 1;

  // Auto-select the single offering so the tab renders grades immediately
  // instead of "Select an offering" above a selector that isn't shown.
  useEffect(() => {
    if (selectedOfferingId) return;
    if (offerings?.length === 1) setSelectedOfferingId(String(offerings[0].id));
  }, [offerings, selectedOfferingId]);

  // Drop a stale selection if the scoped list changes underneath it (a
  // second section added, or the course view switching courses).
  useEffect(() => {
    if (!selectedOfferingId || !offerings?.length) return;
    if (!offerings.some((o) => String(o.id) === selectedOfferingId)) {
      setSelectedOfferingId('');
    }
  }, [offerings, selectedOfferingId]);

  const { data: gridData, isLoading: gridLoading } = useQuery({
    queryKey: ['scoring-grid', selectedOfferingId],
    queryFn: async () => {
      const res = await scoringApi.grid(Number(selectedOfferingId));
      return res.data;
    },
    enabled: tab === 'grid' && !!selectedOfferingId,
  });

  const { data: gradeRecordsResp, isLoading: gradesLoading } = useQuery({
    queryKey: ['grade-records', selectedOfferingId],
    queryFn: async () => {
      const res = await gradeRecordsApi.list({ offering_id: selectedOfferingId });
      return res.data;
    },
    enabled: (tab === 'grades' || tab === 'components') && !!selectedOfferingId,
  });
  const gradeRecords = unpackList(gradeRecordsResp);

  const { data: componentsResp } = useQuery({
    queryKey: ['assessment-components', selectedOfferingId],
    queryFn: async () => {
      const res = await componentsApi.list({ offering_id: selectedOfferingId });
      return res.data;
    },
    enabled: tab === 'components' && !!selectedOfferingId,
  });
  const components = unpackList(componentsResp);

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Gradebook</h1>
      </div>

      {/* Offering Selector — hidden when there is only one to pick (the
          usual case for a single-section course view). */}
      <div className={`mb-6 flex items-center gap-3 ${showSelector ? '' : 'sr-only'}`}>
        <label className="text-sm font-medium text-neutral-700">Offering:</label>
        <select
          className="input max-w-sm"
          value={selectedOfferingId}
          onChange={(e) => setSelectedOfferingId(e.target.value)}
        >
          <option value="">— Select offering —</option>
          {offerings?.map((off) => (
            <option key={off.id} value={off.id}>
              {off.course_code} — Section {off.section} ({off.term_name})
            </option>
          ))}
        </select>
      </div>

      {noOfferings && !selectedOfferingId ? (
        <div className="p-12 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          {canGrade
            ? 'No offerings yet — add a course offering to grade it.'
            : 'You are not enrolled in any courses, so there are no grades to show.'}
        </div>
      ) : !selectedOfferingId ? (
        <div className="p-12 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          Select an offering to view or manage grades.
        </div>
      ) : (
        <>
          <div className="flex gap-0 border-b border-neutral-200 mb-6">
            {(['grid', 'grades', 'components', 'report'] as Tab[]).map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors capitalize ${
                  tab === t
                    ? 'border-primary-600 text-primary-700'
                    : 'border-transparent text-neutral-500 hover:text-neutral-700'
                }`}
              >
                {t === 'components' ? 'Assessment Components' : t === 'report' ? 'Report' : t}
              </button>
            ))}
          </div>

          {tab === 'grid' && (
            <>
              {canGrade && (
                <GradebookToolbar
                  key={`toolbar-${selectedOfferingId}`}
                  offeringId={Number(selectedOfferingId)}
                />
              )}
              <ScoringGrid
                offeringId={Number(selectedOfferingId)}
                data={gridData}
                isLoading={gridLoading}
                canGrade={canGrade}
              />
            </>
          )}
          {tab === 'grades' && (
            <GradeRecordsList
              records={gradeRecords ?? []}
              isLoading={gradesLoading}
              canGrade={canGrade}
            />
          )}
          {tab === 'components' && (
            <ComponentsList
              offeringId={Number(selectedOfferingId)}
              components={components ?? []}
              canGrade={canGrade}
            />
          )}
          {tab === 'report' && (
            <GradebookReportPanel
              offeringId={Number(selectedOfferingId)}
              canGrade={canGrade}
            />
          )}
        </>
      )}
    </div>
  );
}

// ── Gradebook toolbar: CSV sync + grade-entry lock ──────────────
// 4.1 (export/diff/apply) and 4.3 (soft-lock) surfaced as controls.
// Rendered only for graders, above the scoring grid.

function GradebookToolbar({ offeringId }: { offeringId: number }) {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const [diff, setDiff] = useState<CsvDiffResult | null>(null);
  const [applyErrors, setApplyErrors] = useState<string[]>([]);

  // 4.3 — who holds the editing lock right now (cheap GET; status badge).
  const { data: lockStatus } = useQuery({
    queryKey: ['grade-lock', String(offeringId)],
    queryFn: async () => {
      const res = await scoringApi.lockStatus(offeringId);
      return res.data;
    },
    staleTime: 10_000,
  });

  const lockMutation = useMutation({
    mutationFn: (next: boolean) =>
      next ? scoringApi.lock(offeringId) : scoringApi.unlock(offeringId),
    onSuccess: (_d, next) => {
      queryClient.invalidateQueries({ queryKey: ['grade-lock', String(offeringId)] });
      toast(next ? 'Editing lock held (expires in 2 min).' : 'Editing lock released.', 'success');
    },
    // 409 from a competing grader → global toast shows the server detail.
    onError: () =>
      queryClient.invalidateQueries({ queryKey: ['grade-lock', String(offeringId)] }),
  });

  // 4.1 — download the current grading matrix for offline editing.
  const exportMutation = useMutation({
    mutationFn: async () => {
      const res = await scoringApi.csvExport(offeringId);
      const url = URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = `gradebook-${offeringId}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    },
    meta: { toast: { success: 'Gradebook CSV downloaded.' } },
  });

  // 4.1 — upload → server-side diff → review modal → apply.
  const diffMutation = useMutation({
    mutationFn: (file: File) => scoringApi.csvDiff(offeringId, file),
    onSuccess: (res) => {
      setApplyErrors([]);
      setDiff(res.data);
    },
  });

  const applyMutation = useMutation({
    mutationFn: () => {
      const cells = (diff?.cells ?? [])
        .filter((c) => c.new_score !== '')
        .map((c) => ({
          student_id: c.student_id,
          component_id: c.component_id,
          earned_score: c.new_score,
        }));
      return scoringApi.csvApply(offeringId, cells);
    },
    onSuccess: (res) => {
      if (res.data.rejected > 0) {
        // Keep the modal open so the grader sees which cells failed.
        setApplyErrors(res.data.errors);
        queryClient.invalidateQueries({ queryKey: ['scoring-grid'] });
        return;
      }
      toast(`Applied ${res.data.applied} score change(s).`, 'success');
      setDiff(null);
      setApplyErrors([]);
      queryClient.invalidateQueries({ queryKey: ['scoring-grid'] });
    },
  });

  const handleFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) diffMutation.mutate(file);
    // Allow re-selecting the same file after a cancel.
    e.target.value = '';
  };

  const lockBadge = !lockStatus?.locked ? (
    <span className="text-xs text-neutral-500">No editing lock</span>
  ) : lockStatus.mine ? (
    <span className="text-xs font-medium text-green-700 bg-green-50 border border-green-200 rounded-full px-2 py-0.5">
      Locked by you
    </span>
  ) : (
    <span className="text-xs font-medium text-amber-700 bg-amber-50 border border-amber-200 rounded-full px-2 py-0.5">
      {lockStatus.lock_holder} is editing
    </span>
  );

  const lockHeld = !!lockStatus?.locked && !lockStatus.mine;

  return (
    <div className="mb-3 flex flex-wrap items-center gap-2">
      <button
        onClick={() => exportMutation.mutate()}
        disabled={exportMutation.isPending}
        className="px-3 py-1.5 text-sm font-medium text-neutral-700 bg-white border border-neutral-300 hover:bg-neutral-50 rounded-md transition-colors disabled:opacity-50"
      >
        {exportMutation.isPending ? 'Exporting…' : '⤓ Export CSV'}
      </button>
      <button
        onClick={() => fileRef.current?.click()}
        disabled={diffMutation.isPending || applyMutation.isPending}
        className="px-3 py-1.5 text-sm font-medium text-neutral-700 bg-white border border-neutral-300 hover:bg-neutral-50 rounded-md transition-colors disabled:opacity-50"
      >
        {diffMutation.isPending ? 'Diffing…' : '⤒ Import CSV'}
      </button>
      <input
        ref={fileRef}
        type="file"
        accept=".csv,text/csv"
        className="hidden"
        aria-label="Choose gradebook CSV to import"
        onChange={handleFile}
      />

      <span className="ml-auto flex items-center gap-2">
        {lockBadge}
        <button
          onClick={() => lockMutation.mutate(!lockStatus?.mine)}
          disabled={lockMutation.isPending || lockHeld}
          title={lockHeld ? 'Another grader holds the editing lock' : undefined}
          className={`px-3 py-1.5 text-sm font-medium rounded-md border transition-colors disabled:opacity-50 ${
            lockStatus?.mine
              ? 'text-green-700 bg-green-50 border-green-200 hover:bg-green-100'
              : 'text-neutral-700 bg-white border-neutral-300 hover:bg-neutral-50'
          }`}
        >
          {lockMutation.isPending
            ? '…'
            : lockStatus?.mine
              ? '🔒 Unlock grading'
              : '🔓 Lock grading'}
        </button>
      </span>

      {/* 4.1 — diff review: every cell change shown before committing. */}
      <Modal
        open={!!diff}
        onClose={() => setDiff(null)}
        title="Review CSV changes"
        wide
      >
        <div className="space-y-4">
          {diff && (
            <>
              <div className="flex flex-wrap gap-2 text-xs">
                <span className="px-2 py-1 rounded bg-neutral-100 text-neutral-700">
                  {diff.rows} row(s) read
                </span>
                <span className="px-2 py-1 rounded bg-blue-50 text-blue-700">
                  {diff.updates} update(s)
                </span>
                <span className="px-2 py-1 rounded bg-green-50 text-green-700">
                  {diff.creates} new score(s)
                </span>
                {diff.skipped > 0 && (
                  <span className="px-2 py-1 rounded bg-amber-50 text-amber-700">
                    {diff.skipped} skipped
                  </span>
                )}
              </div>

              {diff.errors.length > 0 && (
                <div className="p-3 text-xs rounded-md bg-amber-50 border border-amber-200 text-amber-800 space-y-1">
                  {diff.errors.map((err, i) => (
                    <div key={i}>{err}</div>
                  ))}
                </div>
              )}

              {applyErrors.length > 0 && (
                <div className="p-3 text-xs rounded-md bg-red-50 border border-red-200 text-red-700 space-y-1">
                  <div className="font-semibold">Some cells were rejected:</div>
                  {applyErrors.map((err, i) => (
                    <div key={i}>{err}</div>
                  ))}
                </div>
              )}

              {diff.cells.length === 0 ? (
                <p className="text-sm text-neutral-500">
                  No changes — every cell already matches the gradebook.
                </p>
              ) : (
                <div className="max-h-72 overflow-auto border border-neutral-200 rounded-md">
                  <table className="w-full text-sm">
                    <thead className="bg-neutral-50 sticky top-0">
                      <tr>
                        <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Student</th>
                        <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Assessment</th>
                        <th className="text-right px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Current</th>
                        <th className="text-right px-3 py-2 text-xs font-medium text-neutral-500 uppercase">New</th>
                        <th className="text-left px-3 py-2 text-xs font-medium text-neutral-500 uppercase">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-neutral-100">
                      {diff.cells.map((c, i) => (
                        <tr key={`${c.student_id}_${c.component_id}_${i}`}>
                          <td className="px-3 py-2 text-neutral-900">{c.student_name}</td>
                          <td className="px-3 py-2 text-neutral-700">{c.component_name}</td>
                          <td className="px-3 py-2 text-right text-neutral-500">
                            {c.current_score ?? '—'}
                          </td>
                          <td className="px-3 py-2 text-right font-medium text-neutral-900">
                            {c.new_score}
                          </td>
                          <td className="px-3 py-2">
                            <span className={`text-xs font-medium ${
                              c.action === 'create' ? 'text-green-700' : 'text-blue-700'
                            }`}>
                              {c.action}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}

          <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
            <button
              onClick={() => setDiff(null)}
              className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
            >
              Cancel
            </button>
              <button
                onClick={() => applyMutation.mutate()}
                disabled={
                  applyMutation.isPending || (diff?.cells.length ?? 0) === 0
                }
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {applyMutation.isPending ? 'Applying…' : `Apply ${diff?.cells.length ?? 0} change(s)`}
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

// ── Scoring Grid ─────────────────────────────────────────────────
// 2.1 — windowed rendering dimensions. Only the rows and columns inside
// (or near) the viewport are mounted, so a 500-student roster with dozens
// of components scrolls smoothly instead of mounting every cell at once.
const ROW_HEIGHT = 56;
const COL_WIDTH = 96;
const STUDENT_COL_WIDTH = 200;
const GRID_MAX_HEIGHT = 480;

interface GridRow {
  id: number;
  name: string;
  staff_id: string;
  scores: Array<{
    component_id: number;
    score_id: number | null;
    earned_score: string | null;
    status: string;
  }>;
}

function ScoringGrid({
  offeringId,
  data,
  isLoading,
  canGrade,
}: {
  offeringId: number;
  data: any;
  isLoading: boolean;
  canGrade: boolean;
}) {
  const [editedScores, setEditedScores] = useState<Record<string, string>>({});
  const queryClient = useQueryClient();

  const saveMutation = useMutation({
    mutationFn: () => {
      const scores = Object.entries(editedScores)
        .filter(([, val]) => val !== '')
        .map(([key, val]) => {
          const [studentId, componentId] = key.split('_');
          return {
            student_id: Number(studentId),
            component_id: Number(componentId),
            earned_score: val,
          };
        });
      return scoringApi.bulkScores({ offering_id: offeringId, scores });
    },
    // 2.2 — optimistic cells: write the pending edits straight into the
    // scoring-grid cache so Save reflects instantly; roll back to the
    // snapshot if the server rejects the batch (locked offering, validation).
    onMutate: async () => {
      const key = ['scoring-grid', String(offeringId)];
      await queryClient.cancelQueries({ queryKey: key });
      const previous = queryClient.getQueryData(key);
      queryClient.setQueryData(key, (old: any) => {
        if (!old?.students) return old;
        return {
          ...old,
          students: old.students.map((student: GridRow) => ({
            ...student,
            scores: student.scores.map((score) => {
              const pending = editedScores[`${student.id}_${score.component_id}`];
              return pending !== undefined && pending !== ''
                ? { ...score, earned_score: pending }
                : score;
            }),
          })),
        };
      });
      return { previous };
    },
    onError: (_err, _vars, context) => {
      if (context?.previous !== undefined) {
        queryClient.setQueryData(
          ['scoring-grid', String(offeringId)],
          context.previous,
        );
      }
      // Keep editedScores so the grader can retry the failed batch.
    },
    onSuccess: () => setEditedScores({}),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['scoring-grid'] });
    },
    meta: { toast: { success: 'Scores saved.' } },
  });

  // 2.1 — windowing hooks run unconditionally; the grid may be loading or
  // empty, so the scroll container stays mounted for the virtualizers.
  const scrollRef = useRef<HTMLDivElement>(null);
  const components = (data?.components ?? []) as Array<{
    id: number;
    name: string;
    max_score: string;
    weight: string;
  }>;
  const students: GridRow[] = data?.students ?? [];

  const rowVirtualizer = useVirtualizer({
    count: students.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
  });
  const colVirtualizer = useVirtualizer({
    horizontal: true,
    count: components.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => COL_WIDTH,
    overscan: 4,
  });

  const cellKey = (studentId: number, componentId: number) => `${studentId}_${componentId}`;

  // Visible windows: rows outside [start, end] and columns outside the
  // horizontal range are replaced by spacer cells rather than mounted.
  const virtualRows = rowVirtualizer.getVirtualItems();
  const virtualCols = colVirtualizer.getVirtualItems();
  const paddingTop = virtualRows.length > 0 ? virtualRows[0].start : 0;
  const paddingBottom = virtualRows.length > 0
    ? rowVirtualizer.getTotalSize() - virtualRows[virtualRows.length - 1].end
    : 0;
  const leadingPad = virtualCols.length > 0 ? virtualCols[0].start : 0;
  const trailingPad = virtualCols.length > 0
    ? colVirtualizer.getTotalSize() - virtualCols[virtualCols.length - 1].end
    : 0;
  const totalWidth = STUDENT_COL_WIDTH + colVirtualizer.getTotalSize();

  return (
    <div>
      {canGrade && Object.keys(editedScores).length > 0 && (
        <div className="mb-3 flex items-center gap-3">
          <span className="text-sm text-neutral-500">{Object.keys(editedScores).length} unsaved change(s)</span>
          <button
            onClick={() => saveMutation.mutate()}
            disabled={saveMutation.isPending}
            className="px-3 py-1.5 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50"
          >
            {saveMutation.isPending ? 'Saving...' : 'Save All Scores'}
          </button>
          <button
            onClick={() => setEditedScores({})}
            className="px-3 py-1.5 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            Cancel
          </button>
          {saveMutation.isError && (
            <span className="text-sm text-red-600">Save failed. Try again.</span>
          )}
        </div>
      )}

      <div className="bg-white rounded-lg border border-neutral-200">
        <div
          ref={scrollRef}
          className="overflow-auto"
          style={{ maxHeight: GRID_MAX_HEIGHT }}
        >
        {isLoading ? (
          <TableSkeleton rows={4} cols={5} />
        ) : !data ? null : components.length === 0 ? (
          <div className="p-8 text-center text-neutral-500">
            No assessment components for this offering. Add components first.
          </div>
        ) : (
          <table className="table-fixed" style={{ width: totalWidth }}>
            <thead className="bg-neutral-50">
              <tr>
                <th
                  className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase sticky top-0 left-0 z-30 bg-neutral-50 border-b border-neutral-200"
                  style={{ width: STUDENT_COL_WIDTH }}
                >
                  Student
                </th>
                {leadingPad > 0 && (
                  <td
                    aria-hidden
                    className="sticky top-0 z-20 bg-neutral-50 border-b border-neutral-200"
                    style={{ width: leadingPad }}
                  />
                )}
                {virtualCols.map((vc) => {
                  const comp = components[vc.index];
                  if (!comp) return null;
                  return (
                    <th
                      key={comp.id}
                      className="text-center px-3 py-3 text-xs font-medium text-neutral-500 uppercase sticky top-0 z-20 bg-neutral-50 border-b border-neutral-200"
                      style={{ width: vc.size }}
                    >
                      <div className="truncate">{comp.name}</div>
                      <div className="text-[10px] text-neutral-500 font-normal truncate">
                        Max: {comp.max_score} · Wt: {comp.weight}
                      </div>
                    </th>
                  );
                })}
                {trailingPad > 0 && (
                  <td
                    aria-hidden
                    className="sticky top-0 z-20 bg-neutral-50 border-b border-neutral-200"
                    style={{ width: trailingPad }}
                  />
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {paddingTop > 0 && (
                <tr aria-hidden style={{ height: paddingTop }}>
                  <td style={{ padding: 0 }}>
                    <div style={{ height: paddingTop }} />
                  </td>
                </tr>
              )}
              {virtualRows.map((row) => {
                const student = students[row.index];
                if (!student) return null;
                return (
                  <tr
                    key={student.id}
                    style={{ height: row.size }}
                    className="hover:bg-neutral-50 transition-colors"
                  >
                    <td
                      className="px-4 py-3 text-sm text-neutral-900 sticky left-0 z-10 bg-white overflow-hidden"
                      style={{ width: STUDENT_COL_WIDTH }}
                    >
                      <div className="truncate">{student.name}</div>
                      {student.staff_id && (
                        <div className="text-xs text-neutral-500 truncate">{student.staff_id}</div>
                      )}
                    </td>
                    {leadingPad > 0 && (
                      <td aria-hidden style={{ width: leadingPad }} />
                    )}
                    {virtualCols.map((vc) => {
                      const comp = components[vc.index];
                      if (!comp) return null;
                      const score = student.scores.find(
                        (s) => s.component_id === comp.id,
                      ) ?? {
                        component_id: comp.id,
                        score_id: null,
                        earned_score: null,
                        status: 'pending',
                      };
                      const key = cellKey(student.id, comp.id);
                      const editedVal = editedScores[key];
                      const displayVal = editedVal !== undefined
                        ? editedVal
                        : score.earned_score ?? '';
                      const isEdited = editedVal !== undefined;

                      return (
                        <td
                          key={comp.id}
                          className="px-1 py-3 text-center overflow-hidden"
                          style={{ width: vc.size, height: row.size }}
                        >
                          {canGrade ? (
                            <input
                              type="text"
                              className={`w-16 text-center text-sm border rounded px-1 py-1 ${
                                isEdited
                                  ? 'border-primary-400 bg-primary-50 text-primary-900'
                                  : 'border-neutral-200 text-neutral-700'
                              } focus:border-primary-500 focus:outline-none focus:ring-1 focus:ring-primary-500`}
                              value={displayVal}
                              onChange={(e) => {
                                const val = e.target.value;
                                if (val === '' || /^\d+(\.\d{0,2})?$/.test(val)) {
                                  setEditedScores((prev) => {
                                    const next = { ...prev };
                                    if (val === '' && prev[key] !== undefined) {
                                      delete next[key];
                                    } else {
                                      next[key] = val;
                                    }
                                    return next;
                                  });
                                }
                              }}
                              placeholder="—"
                            />
                          ) : (
                            <span className={`text-sm ${
                              score.status === 'pending' ? 'text-neutral-300' : 'text-neutral-700'
                            }`}>
                              {score.earned_score ?? '—'}
                            </span>
                          )}
                        </td>
                      );
                    })}
                    {trailingPad > 0 && (
                      <td aria-hidden style={{ width: trailingPad }} />
                    )}
                  </tr>
                );
              })}
              {paddingBottom > 0 && (
                <tr aria-hidden style={{ height: paddingBottom }}>
                  <td style={{ padding: 0 }}>
                    <div style={{ height: paddingBottom }} />
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          )}
        </div>
      </div>
    </div>
  );
}

// ── Gradebook Report ────────────────────────────────────────────
// Uses the report API: students get their own report, staff get the roster
// summary and can open one student's report.

function GradebookReportPanel({
  offeringId,
  canGrade,
}: {
  offeringId: number;
  canGrade: boolean;
}) {
  const [selectedStudentId, setSelectedStudentId] = useState<number | null>(null);

  useEffect(() => {
    setSelectedStudentId(null);
  }, [offeringId]);

  const rosterQuery = useQuery({
    queryKey: ['gradebook-report-roster', offeringId],
    queryFn: async () => {
      const res = await gradebookReportApi.report(offeringId);
      return res.data as GradebookReportRoster;
    },
    enabled: canGrade,
  });

  const detailQuery = useQuery({
    queryKey: ['gradebook-report', offeringId, selectedStudentId],
    queryFn: async () => {
      const res = await gradebookReportApi.report(
        offeringId,
        selectedStudentId ?? undefined,
      );
      return res.data as GradebookReport;
    },
    enabled: !canGrade || selectedStudentId !== null,
  });

  if (canGrade) {
    if (rosterQuery.isLoading) return <TableSkeleton rows={4} cols={5} />;
    const rows = rosterQuery.data?.students ?? [];
    const selectedName = rows.find(
      (row) => row.student === selectedStudentId,
    )?.student_name;
    return (
      <div className="space-y-6">
        <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
          <table className="w-full">
            <thead className="bg-neutral-50 border-b border-neutral-200">
              <tr>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Student</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Total</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Letter Grade</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Grade Point</th>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Grading Scale</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {rows.map((row) => (
                <tr
                  key={row.student}
                  onClick={() => setSelectedStudentId(row.student)}
                  className={`cursor-pointer hover:bg-neutral-50 transition-colors ${
                    selectedStudentId === row.student ? 'bg-primary-50' : ''
                  }`}
                >
                  <td className="px-4 py-3 text-sm text-neutral-900">{row.student_name}</td>
                  <td className="px-4 py-3 text-sm text-neutral-700">{Number(row.total).toFixed(2)}%</td>
                  <td className="px-4 py-3 text-sm font-semibold text-primary-700">{row.letter_grade ?? '—'}</td>
                  <td className="px-4 py-3 text-sm text-neutral-700">{row.grade_point ?? '—'}</td>
                  <td className="px-4 py-3 text-sm text-neutral-700">{row.grading_scale_name ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && (
            <div className="p-8 text-center text-neutral-500">No students in this offering.</div>
          )}
        </div>

        {selectedStudentId !== null && (
          <div className="bg-white rounded-lg border border-neutral-200 p-4">
            <h2 className="text-lg font-semibold text-neutral-900 mb-4">
              {selectedName ?? 'Student'} — Report
            </h2>
            {detailQuery.isLoading ? (
              <TableSkeleton rows={3} cols={2} />
            ) : detailQuery.data ? (
              <>
                <ReportSummary report={detailQuery.data} />
                <BreakdownList nodes={detailQuery.data.breakdown} />
              </>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  if (detailQuery.isLoading) return <TableSkeleton rows={4} cols={2} />;
  const report = detailQuery.data;
  if (!report) {
    return (
      <div className="p-8 text-center text-neutral-500">
        No gradebook report available.
      </div>
    );
  }
  return (
    <div className="bg-white rounded-lg border border-neutral-200 p-4">
      <h2 className="text-lg font-semibold text-neutral-900 mb-4">My Gradebook Report</h2>
      <ReportSummary report={report} />
      <BreakdownList nodes={report.breakdown} />
    </div>
  );
}

function ReportSummary({ report }: { report: GradebookReport }) {
  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 mb-6">
      <div className="rounded-md border border-neutral-200 p-3">
        <div className="text-xs text-neutral-500 uppercase">Total</div>
        <div className="text-lg font-semibold text-neutral-900">
          {Number(report.total).toFixed(2)}%
        </div>
      </div>
      <div className="rounded-md border border-neutral-200 p-3">
        <div className="text-xs text-neutral-500 uppercase">Letter Grade</div>
        <div className="text-lg font-semibold text-primary-700">
          {report.letter_grade ?? '—'}
        </div>
      </div>
      <div className="rounded-md border border-neutral-200 p-3">
        <div className="text-xs text-neutral-500 uppercase">Grade Point</div>
        <div className="text-lg font-semibold text-neutral-900">
          {report.grade_point ?? '—'}
        </div>
      </div>
      <div className="rounded-md border border-neutral-200 p-3">
        <div className="text-xs text-neutral-500 uppercase">Grading Scale</div>
        <div className="text-lg font-semibold text-neutral-900">
          {report.grading_scale_name ?? '—'}
        </div>
      </div>
    </div>
  );
}

function BreakdownList({ nodes }: { nodes: GradebookReportNode[] }) {
  if (!nodes || nodes.length === 0) {
    return <p className="text-sm text-neutral-500">No grade items yet.</p>;
  }
  return (
    <ul className="divide-y divide-neutral-100 border border-neutral-200 rounded-md">
      {nodes.map((node) => (
        <li key={`${node.kind}-${node.id}`}>
          <div className="flex items-center justify-between px-3 py-2 text-sm">
            <span className={node.kind === 'category' ? 'font-medium text-neutral-900' : 'text-neutral-700'}>
              {node.name}
            </span>
            <span className="text-neutral-700">
              {node.percentage === null || node.percentage === undefined
                ? '—'
                : `${Number(node.percentage).toFixed(2)}%`}
            </span>
          </div>
          {node.children && node.children.length > 0 && (
            <div className="pl-4 border-t border-neutral-100">
              <BreakdownList nodes={node.children} />
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

// ── Grade Records List ───────────────────────────────────────────

function GradeRecordsList({
  records,
  isLoading,
  canGrade,
}: {
  records: GradeRecord[];
  isLoading: boolean;
  canGrade: boolean;
}) {
  const queryClient = useQueryClient();

  const publishMutation = useMutation({
    mutationFn: (id: number) => gradeRecordsApi.publish(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['grade-records'] }),
    meta: { toast: { success: 'Grade published.' } },
  });

  const [correctTarget, setCorrectTarget] = useState<GradeRecord | null>(null);
  const [newScore, setNewScore] = useState('');
  const [newGrade, setNewGrade] = useState('');
  const [correctionReason, setCorrectionReason] = useState('');

  const correctMutation = useMutation({
    mutationFn: () =>
      gradeRecordsApi.correct(correctTarget!.id, {
        total_score: newScore,
        letter_grade: newGrade,
        reason: correctionReason,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['grade-records'] });
      setCorrectTarget(null);
    },
    meta: { toast: { success: 'Grade corrected.' } },
  });

  if (isLoading) return <TableSkeleton rows={4} cols={5} />;

  return (
    <>
      <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
        <table className="w-full">
          <thead className="bg-neutral-50 border-b border-neutral-200">
            <tr>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Student</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Course</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Score</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Grade</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">State</th>
              {canGrade && <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {records.map((rec) => (
              <tr key={rec.id} className="hover:bg-neutral-50 transition-colors">
                <td className="px-4 py-3 text-sm text-neutral-900">{rec.student_name}</td>
                <td className="px-4 py-3 text-sm text-neutral-700">{rec.course_code}</td>
                <td className="px-4 py-3 text-sm text-neutral-700">{rec.total_score}%</td>
                <td className="px-4 py-3 text-sm font-semibold text-primary-700">{rec.letter_grade || '—'}</td>
                <td className="px-4 py-3 text-sm">
                  <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${
                    rec.state === 'published' ? 'bg-green-50 text-green-700' :
                    rec.state === 'draft' ? 'bg-neutral-100 text-neutral-600' :
                    rec.state === 'corrected' ? 'bg-yellow-50 text-yellow-700' :
                    'bg-neutral-100 text-neutral-600'
                  }`}>{rec.state}</span>
                </td>
                {canGrade && (
                  <td className="px-4 py-3 text-sm">
                    <div className="flex items-center gap-2">
                      {rec.state === 'draft' && (
                        <button
                          onClick={() => publishMutation.mutate(rec.id)}
                          className="text-xs text-green-600 hover:text-green-700 font-medium"
                        >
                          Publish
                        </button>
                      )}
                      {rec.state === 'published' && (
                        <button
                          onClick={() => {
                            setCorrectTarget(rec);
                            setNewScore(rec.total_score);
                            setNewGrade(rec.letter_grade);
                            setCorrectionReason('');
                          }}
                          className="text-xs text-primary-600 hover:text-primary-700 font-medium"
                        >
                          Correct
                        </button>
                      )}
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {records.length === 0 && (
          <div className="p-8 text-center text-neutral-500">No grade records. Use calculate to generate grades.</div>
        )}
      </div>

      {/* Correct Grade Modal */}
      <Modal
        open={!!correctTarget}
        onClose={() => setCorrectTarget(null)}
        title="Correct Grade"
      >
        <div className="space-y-4">
          <p className="text-sm text-neutral-500">
            Correcting grade for <strong>{correctTarget?.student_name}</strong>
          </p>
          <div className="grid grid-cols-2 gap-4">
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">New Score (%)</span>
              <input className="input mt-1" value={newScore} onChange={(e) => setNewScore(e.target.value)} />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">New Letter Grade</span>
              <input className="input mt-1" value={newGrade} onChange={(e) => setNewGrade(e.target.value)} />
            </label>
          </div>
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Reason *</span>
            <input
              className="input mt-1"
              value={correctionReason}
              onChange={(e) => setCorrectionReason(e.target.value)}
              placeholder="Why is this being corrected?"
            />
          </label>
          {correctMutation.isError && (
            <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
              Correction failed. Try again.
            </div>
          )}
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
            <button
              onClick={() => setCorrectTarget(null)}
              className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={() => correctMutation.mutate()}
              disabled={!correctionReason || correctMutation.isPending}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {correctMutation.isPending ? 'Saving...' : 'Submit Correction'}
            </button>
          </div>
        </div>
      </Modal>
    </>
  );
}

// ── Assessment Components List ───────────────────────────────────

function ComponentsList({
  offeringId,
  components,
  canGrade,
}: {
  offeringId: number;
  components: any[];
  canGrade: boolean;
}) {
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState('');
  const [maxScore, setMaxScore] = useState('100');
  const [weight, setWeight] = useState('0');
  const [order, setOrder] = useState(1);
  const queryClient = useQueryClient();

  // Actually use the components API properly
  const compCreateMutation = useMutation({
    mutationFn: () =>
      componentsApi.create({
        course_offering: offeringId,
        name,
        max_score: maxScore,
        weight,
        order,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['assessment-components', String(offeringId)] });
      setShowForm(false);
      setName('');
    },
  });

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold text-neutral-900">Assessment Components</h2>
        {canGrade && (
          <button
            onClick={() => setShowForm(true)}
            className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
          >
            + Add Component
          </button>
        )}
      </div>

      {components.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No assessment components. Add components to define how grades are calculated.
        </div>
      ) : (
        <div className="space-y-2">
          {components.map((comp) => (
            <div key={comp.id} className="bg-white border border-neutral-200 rounded-lg px-4 py-3 flex items-center justify-between">
              <div>
                <span className="text-sm font-medium text-neutral-900">{comp.order}. {comp.name}</span>
                <span className="text-xs text-neutral-500 ml-3">
                  Max: {comp.max_score} · Weight: {comp.weight}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={showForm} onClose={() => setShowForm(false)} title="Add Assessment Component">
        <div className="space-y-4">
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Name *</span>
            <input className="input mt-1" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Midterm Exam" />
          </label>
          <div className="grid grid-cols-3 gap-4">
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">Max Score</span>
              <input className="input mt-1" type="number" value={maxScore} onChange={(e) => setMaxScore(e.target.value)} />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">Weight</span>
              <input className="input mt-1" type="number" step="0.01" value={weight} onChange={(e) => setWeight(e.target.value)} />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">Order</span>
              <input className="input mt-1" type="number" min={1} value={order} onChange={(e) => setOrder(Number(e.target.value))} />
            </label>
          </div>
          {compCreateMutation.isError && (
            <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
              Failed to create component.
            </div>
          )}
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
            <button
              onClick={() => setShowForm(false)}
              className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={() => compCreateMutation.mutate()}
              disabled={!name || compCreateMutation.isPending}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {compCreateMutation.isPending ? 'Creating...' : 'Create Component'}
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
