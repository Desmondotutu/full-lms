import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import client from '@/api/client';
import { unpackList, type PaginatedResponse } from '@/api/pagination';
import { levelPoints, rubricsApi, type Rubric } from '@/api/rubrics';
import { Modal } from '@/components/Modal';
import { OriginalityBadge } from './OriginalityBadge';
import { useToast } from '@/hooks/useToast';

/**
 * Instructor grading panel for one assignment: submissions list
 * (blind-aware), submission viewer, score + feedback form, rubric grid
 * when the assignment has a rubric, and grade release.
 *
 * Assignment API calls are defined locally (typed) rather than imported
 * from "@/api/assignments" so this component does not depend on the
 * sibling workstream's file landing first:
 *   GET  /api/assignments/{id}/submissions/
 *   POST /api/assignments/{id}/grade/  {submission, raw_grade,
 *        feedback_comment, rubric_scores?, release?}
 *   GET  /api/assignment-grades/?assignment={id}  (this assignment's grades)
 *   POST /api/assignment-grades/{id}/release/
 *   POST /api/assignment-grades/{id}/feedback-files/  (multipart "file")
 * raw_grade is always sent (computed from the rubric when used) because
 * the current backend requires it; rubric_scores rides along for the
 * contract backend.
 */

interface AssignmentFile {
  id: number;
  kind?: string;
  filename: string;
  content_type?: string;
  size?: number;
  download_url: string;
  created_at?: string;
}

interface AssignmentGrade {
  id: number;
  assignment: number;
  submission: number;
  student: number | null;
  student_name: string | null;
  raw_grade: number | string;
  final_grade: number | string;
  feedback_comment: string;
  feedback_attachments?: AssignmentFile[];
  workflow_state: string;
  marked_at?: string | null;
  released_at?: string | null;
  rubric_scores?: RubricScore[] | null;
}

interface AssignmentSubmission {
  id: number;
  assignment: number;
  student: number | null;
  student_name: string | null;
  anonymous_id?: string | null;
  attempt_number: number;
  status: string;
  is_latest?: boolean;
  text_content?: string;
  files?: unknown;
  attachments?: AssignmentFile[];
  submitted_at: string | null;
  is_late?: boolean;
  /** Present when the backend embeds the existing grade (P0a contract). */
  grade?: AssignmentGrade | null;
  grades?: AssignmentGrade[];
}

interface RubricScore {
  criterion_id: number;
  level_label: string;
  points: number;
}

const gradingApi = {
  listSubmissions(assignmentId: number) {
    return client.get<AssignmentSubmission[]>(
      `/assignments/${assignmentId}/submissions/`,
    );
  },
  /** This assignment's grades, following DRF pagination (25/page). The
   * server-side ?assignment= filter scopes the list (13b). */
  async listGrades(assignmentId: number): Promise<AssignmentGrade[]> {
    const grades: AssignmentGrade[] = [];
    let url: string | null = `/assignment-grades/?assignment=${assignmentId}`;
    for (let page = 0; url && page < 40; page += 1) {
      const response: { data: PaginatedResponse<AssignmentGrade> | AssignmentGrade[] } =
        await client.get(url);
      grades.push(...unpackList(response.data));
      url = Array.isArray(response.data) ? null : response.data.next;
    }
    return grades;
  },
  grade(
    assignmentId: number,
    payload: {
      submission: number;
      raw_grade: number;
      feedback_comment: string;
      rubric_scores?: RubricScore[];
      release?: boolean;
    },
  ) {
    return client.post<AssignmentGrade[]>(
      `/assignments/${assignmentId}/grade/`,
      payload,
    );
  },
  releaseGrade(gradeId: number) {
    return client.post<AssignmentGrade>(`/assignment-grades/${gradeId}/release/`, {});
  },
  uploadFeedbackFile(gradeId: number, file: File) {
    const form = new FormData();
    form.append('file', file);
    return client.post<AssignmentFile>(
      `/assignment-grades/${gradeId}/feedback-files/`,
      form,
    );
  },
};

function errorDetail(error: unknown, fallback: string): string {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data && typeof data === 'object') {
    const detail = (data as { detail?: unknown }).detail;
    if (typeof detail === 'string') return detail;
    const first = Object.values(data as Record<string, unknown>)[0];
    if (typeof first === 'string') return first;
    if (Array.isArray(first) && first.length > 0) return String(first[0]);
  }
  return fallback;
}

function formatDate(value: string | null | undefined): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function displayName(
  submission: AssignmentSubmission,
  blindMarking: boolean,
): string {
  // Blind-first: never render a name the payload may have leaked
  // while blind marking is on.
  if (blindMarking) return submission.anonymous_id ?? `Anon #${submission.id}`;
  if (submission.student_name) return submission.student_name;
  return 'Student';
}

export default function AssignmentGrading({
  assignment,
  onClose,
}: {
  assignment: {
    id: number;
    title: string;
    max_grade: number | string;
    blind_marking?: boolean;
    rubric?: { id: number; title: string } | null;
  };
  onClose: () => void;
}) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const maxGrade = Number(assignment.max_grade) || 0;
  const blind = Boolean(assignment.blind_marking);

  const submissionsKey = ['assignment-submissions', assignment.id];
  const gradesKey = ['assignment-grades', assignment.id];

  const submissionsQuery = useQuery({
    queryKey: submissionsKey,
    queryFn: async () =>
      unpackList((await gradingApi.listSubmissions(assignment.id)).data),
  });
  const gradesQuery = useQuery({
    queryKey: gradesKey,
    queryFn: async () => gradingApi.listGrades(assignment.id),
  });
  const rubricQuery = useQuery({
    queryKey: ['rubric', assignment.rubric?.id],
    queryFn: async () =>
      (await rubricsApi.get(assignment.rubric?.id as number)).data,
    enabled: assignment.rubric != null,
  });
  const rubric: Rubric | undefined = rubricQuery.data;

  const submissions = useMemo(
    () => submissionsQuery.data ?? [],
    [submissionsQuery.data],
  );
  const gradeBySubmission = useMemo(() => {
    const map = new Map<number, AssignmentGrade>();
    for (const grade of gradesQuery.data ?? []) map.set(grade.submission, grade);
    for (const submission of submissions) {
      const embedded = submission.grade ?? submission.grades?.[0];
      if (embedded) map.set(submission.id, embedded);
    }
    return map;
  }, [gradesQuery.data, submissions]);

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const selected =
    submissions.find((row) => row.id === selectedId) ?? submissions[0] ?? null;
  const selectedGrade = selected ? gradeBySubmission.get(selected.id) : undefined;

  const [score, setScore] = useState('');
  const [feedback, setFeedback] = useState('');
  const [releaseNow, setReleaseNow] = useState(false);
  const [feedbackFile, setFeedbackFile] = useState<File | null>(null);
  const [picks, setPicks] = useState<Record<number, RubricScore>>({});
  const [formForId, setFormForId] = useState<number | null>(null);

  // Prefill the form whenever the selected submission (or its grade) changes.
  useEffect(() => {
    if (!selected || formForId === selected.id) return;
    setFormForId(selected.id);
    setScore(selectedGrade ? String(selectedGrade.raw_grade) : '');
    setFeedback(selectedGrade?.feedback_comment ?? '');
    setReleaseNow(false);
    setFeedbackFile(null);
    const initial: Record<number, RubricScore> = {};
    for (const row of selectedGrade?.rubric_scores ?? []) {
      initial[row.criterion_id] = row;
    }
    setPicks(initial);
  }, [selected, selectedGrade, formForId]);

  const rubricTotal = Object.values(picks).reduce((sum, row) => sum + row.points, 0);
  const pickLevel = (criterionId: number, label: string, points: number) => {
    const next = { ...picks, [criterionId]: { criterion_id: criterionId, level_label: label, points } };
    setPicks(next);
    setScore(String(Object.values(next).reduce((sum, row) => sum + row.points, 0)));
  };

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: submissionsKey });
    queryClient.invalidateQueries({ queryKey: gradesKey });
  };

  const gradeMutation = useMutation({
    mutationFn: async () => {
      if (!selected) throw new Error('No submission selected.');
      const rubricScores = Object.values(picks);
      const grades = (
        await gradingApi.grade(assignment.id, {
          submission: selected.id,
          raw_grade: Number(score),
          feedback_comment: feedback.trim(),
          ...(rubricScores.length > 0 ? { rubric_scores: rubricScores } : {}),
          release: releaseNow,
        })
      ).data;
      const grade = grades[0];
      if (feedbackFile && grade) {
        await gradingApi.uploadFeedbackFile(grade.id, feedbackFile);
      }
      return grade;
    },
    onSuccess: () => {
      setFormForId(null);
      invalidate();
      toast(releaseNow ? 'Grade saved and released.' : 'Grade saved.', 'success');
    },
    onError: (error: unknown) =>
      toast(errorDetail(error, 'Could not save the grade.'), 'error'),
  });

  const releaseMutation = useMutation({
    mutationFn: async (gradeIds: number[]) => {
      for (const gradeId of gradeIds) {
        await gradingApi.releaseGrade(gradeId);
      }
      return gradeIds.length;
    },
    onSuccess: (count) => {
      setFormForId(null);
      invalidate();
      toast(count === 1 ? 'Grade released.' : `${count} grades released.`, 'success');
    },
    onError: (error: unknown) =>
      toast(errorDetail(error, 'Could not release grades.'), 'error'),
  });

  const unreleased = [...gradeBySubmission.values()].filter(
    (grade) => grade.workflow_state !== 'released',
  );
  const scoreValue = Number(score);
  const scoreValid =
    score.trim() !== '' &&
    Number.isFinite(scoreValue) &&
    scoreValue >= 0 &&
    (maxGrade === 0 || scoreValue <= maxGrade);

  return (
    <Modal open onClose={onClose} title={`Grade: ${assignment.title}`} wide>
      <div className="space-y-3">
        <p className="flex flex-wrap items-center gap-2 text-xs text-neutral-600">
          <span>Max grade: {assignment.max_grade}</span>
          {blind ? (
            <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
              Blind marking — student names hidden until release
            </span>
          ) : null}
          {assignment.rubric ? <span>Rubric: {assignment.rubric.title}</span> : null}
          <span className="ml-auto">
            <button
              type="button"
              disabled={unreleased.length === 0 || releaseMutation.isPending}
              onClick={() => releaseMutation.mutate(unreleased.map((grade) => grade.id))}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {releaseMutation.isPending
                ? 'Releasing…'
                : `Release grades (${unreleased.length})`}
            </button>
          </span>
        </p>

        {submissionsQuery.isLoading ? (
          <p className="text-sm text-neutral-500">Loading submissions…</p>
        ) : submissionsQuery.isError ? (
          <p className="text-sm text-danger-700">
            {errorDetail(submissionsQuery.error, 'Could not load submissions.')}
          </p>
        ) : submissions.length === 0 ? (
          <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
            <h3 className="text-sm font-semibold text-neutral-800">No submissions yet</h3>
            <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
              Student submissions for this assignment will appear here for grading.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-[240px_1fr]">
            <ul className="max-h-[60vh] space-y-1 overflow-y-auto">
              {submissions.map((submission) => {
                const grade = gradeBySubmission.get(submission.id);
                const active = selected?.id === submission.id;
                return (
                  <li key={submission.id}>
                    <button
                      type="button"
                      onClick={() => setSelectedId(submission.id)}
                      className={`w-full rounded border px-2 py-1.5 text-left ${
                        active
                          ? 'border-primary-600 bg-primary-50'
                          : 'border-neutral-200 bg-white hover:bg-neutral-50'
                      }`}
                    >
                      <span className="block truncate text-sm font-medium text-neutral-900">
                        {displayName(submission, blind)}
                      </span>
                      <span className="mt-0.5 flex flex-wrap items-center gap-1 text-[11px] text-neutral-500">
                        <span>
                          Attempt {submission.attempt_number} · {submission.status}
                        </span>
                        {submission.is_late ? (
                          <span className="rounded bg-amber-100 px-1 py-0.5 text-amber-800">
                            Late
                          </span>
                        ) : null}
                        {grade ? (
                          <span
                            className={`rounded px-1 py-0.5 ${
                              grade.workflow_state === 'released'
                                ? 'bg-emerald-100 text-emerald-800'
                                : 'bg-neutral-200 text-neutral-700'
                            }`}
                          >
                            {grade.final_grade}/{assignment.max_grade} · {grade.workflow_state}
                          </span>
                        ) : (
                          <span className="rounded bg-neutral-100 px-1 py-0.5 text-neutral-600">
                            Ungraded
                          </span>
                        )}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>

            {selected ? (
              <div className="min-w-0 space-y-3">
                <section className="rounded border border-neutral-200 bg-white p-3">
                  <h3 className="text-sm font-semibold text-neutral-900">
                    {displayName(selected, blind)}
                  </h3>
                  <p className="mt-0.5 text-[11px] text-neutral-500">
                    Attempt {selected.attempt_number} · {selected.status}
                    {selected.submitted_at
                      ? ` · Submitted ${formatDate(selected.submitted_at)}`
                      : ''}
                    {selectedGrade
                      ? ` · Graded ${selectedGrade.final_grade}/${assignment.max_grade} (${selectedGrade.workflow_state})`
                      : ' · Not graded yet'}
                  </p>
                  <div className="mt-2">
                    <OriginalityBadge submissionId={selected.id} canCheck />
                  </div>
                  {selected.text_content ? (
                    <p className="mt-2 whitespace-pre-wrap text-sm text-neutral-800">
                      {selected.text_content}
                    </p>
                  ) : (
                    <p className="mt-2 text-sm text-neutral-500">No text submitted.</p>
                  )}
                  {(selected.attachments ?? []).length > 0 ? (
                    <ul className="mt-2 space-y-1">
                      {(selected.attachments ?? []).map((file) => (
                        <li key={file.id} className="text-xs">
                          <a
                            href={file.download_url}
                            className="text-primary-700 hover:underline"
                          >
                            {file.filename}
                          </a>
                          {file.size ? (
                            <span className="text-neutral-500">
                              {' '}
                              ({Math.max(1, Math.round(file.size / 1024))} KB)
                            </span>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </section>

                {assignment.rubric ? (
                  rubricQuery.isLoading ? (
                    <p className="text-sm text-neutral-500">Loading rubric…</p>
                  ) : rubricQuery.isError || !rubric ? (
                    <p className="text-sm text-danger-700">
                      Could not load the rubric; grade by score below.
                    </p>
                  ) : (
                    <section className="space-y-2 rounded border border-neutral-200 bg-white p-3">
                      <h4 className="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold text-neutral-800">
                        {rubric.title}
                        <span className="rounded bg-neutral-200 px-1.5 py-0.5 text-[11px] font-medium text-neutral-700">
                          Rubric total: {rubricTotal} / {rubric.total_max_score}
                        </span>
                      </h4>
                      {[...rubric.criteria]
                        .sort((a, b) => a.sort_order - b.sort_order)
                        .map((criterion) => (
                          <div
                            key={criterion.id}
                            className="rounded border border-neutral-200 p-2"
                          >
                            <p className="text-xs font-medium text-neutral-800">
                              {criterion.name}{' '}
                              <span className="font-normal text-neutral-500">
                                (max {criterion.max_score})
                              </span>
                            </p>
                            {criterion.description ? (
                              <p className="mt-0.5 text-[11px] text-neutral-500">
                                {criterion.description}
                              </p>
                            ) : null}
                            <div className="mt-1.5 flex flex-wrap gap-1.5">
                              {(criterion.levels ?? []).map((level, levelIndex) => {
                                const points = levelPoints(level);
                                const picked =
                                  picks[criterion.id]?.level_label === level.label &&
                                  picks[criterion.id]?.points === points;
                                return (
                                  <button
                                    key={levelIndex}
                                    type="button"
                                    title={level.description || undefined}
                                    onClick={() =>
                                      pickLevel(criterion.id, level.label, points)
                                    }
                                    className={`rounded border px-2 py-1 text-left text-xs ${
                                      picked
                                        ? 'border-primary-600 bg-primary-700 text-white'
                                        : 'border-neutral-300 bg-white text-neutral-700 hover:bg-neutral-50'
                                    }`}
                                  >
                                    <span className="font-medium">{level.label}</span>{' '}
                                    <span className={picked ? 'text-white/80' : 'text-neutral-500'}>
                                      {points} pts
                                    </span>
                                    {level.description ? (
                                      <span
                                        className={`block max-w-[220px] text-[11px] ${
                                          picked ? 'text-white/80' : 'text-neutral-500'
                                        }`}
                                      >
                                        {level.description}
                                      </span>
                                    ) : null}
                                  </button>
                                );
                              })}
                            </div>
                          </div>
                        ))}
                    </section>
                  )
                ) : null}

                <form
                  className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (scoreValid) gradeMutation.mutate();
                  }}
                >
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <label className="block text-xs text-neutral-600">
                      Score (out of {assignment.max_grade}) *
                      <input
                        type="number"
                        step="any"
                        min="0"
                        max={maxGrade || undefined}
                        value={score}
                        onChange={(event) => setScore(event.target.value)}
                        required
                        className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                      />
                    </label>
                    <label className="block text-xs text-neutral-600">
                      Feedback file (optional)
                      <input
                        type="file"
                        onChange={(event) =>
                          setFeedbackFile(event.target.files?.[0] ?? null)
                        }
                        className="mt-1 w-full rounded border border-neutral-300 bg-white px-2 py-1 text-sm"
                      />
                    </label>
                  </div>
                  {score.trim() !== '' && !scoreValid ? (
                    <p className="text-xs text-danger-700">
                      Enter a score between 0 and {assignment.max_grade}.
                    </p>
                  ) : null}
                  <label className="block text-xs text-neutral-600">
                    Feedback comment
                    <textarea
                      value={feedback}
                      onChange={(event) => setFeedback(event.target.value)}
                      rows={3}
                      className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                    />
                  </label>
                  {(selectedGrade?.feedback_attachments ?? []).length > 0 ? (
                    <ul className="space-y-1">
                      {(selectedGrade?.feedback_attachments ?? []).map((file) => (
                        <li key={file.id} className="text-xs">
                          <a
                            href={file.download_url}
                            className="text-primary-700 hover:underline"
                          >
                            {file.filename}
                          </a>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  <label className="flex items-center gap-2 text-xs text-neutral-700">
                    <input
                      type="checkbox"
                      checked={releaseNow}
                      onChange={(event) => setReleaseNow(event.target.checked)}
                    />
                    Release this grade to the student immediately
                  </label>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="submit"
                      disabled={!scoreValid || gradeMutation.isPending}
                      className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
                    >
                      {gradeMutation.isPending
                        ? 'Saving…'
                        : selectedGrade
                          ? 'Update grade'
                          : 'Save grade'}
                    </button>
                    {selectedGrade && selectedGrade.workflow_state !== 'released' ? (
                      <button
                        type="button"
                        disabled={releaseMutation.isPending}
                        onClick={() => releaseMutation.mutate([selectedGrade.id])}
                        className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
                      >
                        Release this grade
                      </button>
                    ) : null}
                    <button
                      type="button"
                      onClick={onClose}
                      className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
                    >
                      Close
                    </button>
                  </div>
                </form>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </Modal>
  );
}
