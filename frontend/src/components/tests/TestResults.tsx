import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  assessmentsApi,
  attemptsApi,
  manualMarkingsApi,
  type ParallelMarkingInfo,
} from '@/api/assessment';
import { unpackList } from '@/api/pagination';
import { Modal } from '@/components/Modal';
import { AssessmentStudentActivity } from '@/components/AssessmentStudentActivity';
import { useToast } from '@/hooks/useToast';
import type {
  Assessment,
  AssessmentAttempt,
  AttemptReviewQuestion,
  RenderedQuestion,
} from '@/types/assessment';

/**
 * Test results (staff): attempts table, regrade, per-attempt review with
 * manual grading for essay / passage-based (and any unscored) questions.
 * Question analysis lives in QuestionAnalysisPanel (its own tab panel);
 * the duplicate summary that used to sit here was removed (13a).
 *
 * P1: under blind/parallel grading the API masks student identity
 * (anonymous label) until grades are released — the release button
 * below posts them. Parallel-graded questions show both marks, the
 * discrepancy state, and the moderation action.
 *
 * `AttemptReviewPanel` is also exported for the student "view result"
 * surface in TestsTab (read-only: pass `canGrade={false}`).
 */

function errorDetail(error: unknown, fallback: string): string {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data && typeof data === 'object') {
    const record = data as Record<string, unknown>;
    const detail = record.detail ?? Object.values(record)[0];
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail) && detail.length > 0) return String(detail[0]);
    if (detail && typeof detail === 'object') {
      const first = Object.values(detail as Record<string, unknown>)[0];
      if (typeof first === 'string') return first;
      if (Array.isArray(first) && first.length > 0) return String(first[0]);
    }
  }
  return fallback;
}

function formatDate(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function trimNum(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  return Number.isNaN(number) ? String(value) : String(number);
}

type AttemptRow = AssessmentAttempt & {
  answers_count?: number;
  anonymous?: boolean;
};

type AssessmentWithRelease = Assessment & {
  grades_released_at?: string | null;
};

const MANUAL_TYPES = new Set(['essay', 'passage_based']);

export function TestResults({
  assessment,
  onClose,
}: {
  assessment: Assessment;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const attemptsKey = ['test-attempts', assessment.id];
  const attemptsQuery = useQuery({
    queryKey: attemptsKey,
    queryFn: async () =>
      unpackList(
        (
          await attemptsApi.list({
            assessment_id: String(assessment.id),
            page_size: '200',
          })
        ).data,
      ) as AttemptRow[],
  });
  const attempts = attemptsQuery.data ?? [];

  const anonymousMode = assessment.anonymous_grading ?? 'none';
  const [releasedAt, setReleasedAt] = useState<string | null>(
    (assessment as AssessmentWithRelease).grades_released_at ?? null,
  );

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: attemptsKey });
    queryClient.invalidateQueries({
      queryKey: ['test-question-analysis', assessment.id],
    });
  };

  const regradeAll = useMutation({
    mutationFn: () => assessmentsApi.regrade(assessment.id),
    onSuccess: (response) => {
      invalidate();
      queryClient.invalidateQueries({ queryKey: ['test-attempt-review'] });
      toast(
        t('tests.regraded', {
          count: response.data.attempts,
          defaultValue: 'Regraded {{count}} attempt(s).',
        }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('tests.regradeFailed', { defaultValue: 'Could not regrade.' }),
        ),
        'error',
      ),
  });

  const releaseGrades = useMutation({
    mutationFn: () => assessmentsApi.releaseGrades(assessment.id),
    onSuccess: (response) => {
      setReleasedAt(response.data.grades_released_at);
      invalidate();
      toast(
        t('tests.gradesReleased', {
          defaultValue: 'Grades released — student identities are now visible.',
        }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('tests.releaseFailed', {
            defaultValue: 'Could not release grades.',
          }),
        ),
        'error',
      ),
  });

  const regradeOne = useMutation({
    mutationFn: (attemptId: number) => attemptsApi.regrade(attemptId),
    onSuccess: (_data, attemptId) => {
      invalidate();
      queryClient.invalidateQueries({
        queryKey: ['test-attempt-review', attemptId],
      });
      toast(t('tests.regradedOne', { defaultValue: 'Attempt regraded.' }), 'success');
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('tests.regradeFailed', { defaultValue: 'Could not regrade.' }),
        ),
        'error',
      ),
  });

  return (
    <Modal
      open
      onClose={onClose}
      wide
      title={t('tests.resultsTitle', {
        title: assessment.title,
        defaultValue: 'Results — {{title}}',
      })}
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs text-neutral-500">
            {t('tests.attemptCount', {
              count: attempts.length,
              defaultValue: '{{count}} attempt(s)',
            })}
            {' · '}
            {t('tests.passingScore', {
              pct: trimNum(assessment.passing_score_pct),
              defaultValue: 'Pass mark {{pct}}%',
            })}
            {anonymousMode !== 'none' ? (
              <>
                {' · '}
                <span className="rounded bg-violet-100 px-1.5 py-0.5 font-medium text-violet-800">
                  {anonymousMode === 'double'
                    ? t('tests.parallelGrading', {
                        defaultValue: 'Parallel grading',
                      })
                    : t('tests.anonymousGrading', {
                        defaultValue: 'Anonymous grading',
                      })}
                </span>{' '}
                {releasedAt
                  ? t('tests.gradesReleasedAt', {
                      date: formatDate(releasedAt),
                      defaultValue: 'Grades released {{date}}',
                    })
                  : t('tests.identitiesHidden', {
                      defaultValue:
                        'Student identities are hidden until grades are released.',
                    })}
              </>
            ) : null}
          </p>
          <span className="flex flex-wrap items-center gap-2">
            {anonymousMode !== 'none' && !releasedAt ? (
              <button
                type="button"
                disabled={releaseGrades.isPending}
                onClick={() => releaseGrades.mutate()}
                className="rounded bg-violet-700 px-2 py-1 text-xs font-medium text-white hover:bg-violet-800 disabled:opacity-50"
              >
                {releaseGrades.isPending
                  ? t('common.saving')
                  : t('tests.releaseGrades', {
                      defaultValue: 'Release grades',
                    })}
              </button>
            ) : null}
            <button
              type="button"
              disabled={regradeAll.isPending || attempts.length === 0}
              onClick={() => regradeAll.mutate()}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
            >
              {regradeAll.isPending
                ? t('common.saving')
                : t('tests.regradeAll', { defaultValue: 'Regrade all' })}
            </button>
          </span>
        </div>

        {attemptsQuery.isLoading ? (
          <p className="text-sm text-neutral-500">
            {t('tests.loadingAttempts', { defaultValue: 'Loading attempts…' })}
          </p>
        ) : attemptsQuery.isError ? (
          <p className="text-sm text-danger-700">{t('common.error')}</p>
        ) : attempts.length === 0 ? (
          <p className="rounded border border-neutral-200 bg-neutral-50 p-4 text-center text-sm text-neutral-500">
            {t('tests.noAttempts', { defaultValue: 'No attempts yet.' })}
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-neutral-200 text-neutral-500">
                  <th className="py-1.5 pe-2 font-medium">
                    {t('tests.student', { defaultValue: 'Student' })}
                  </th>
                  <th className="py-1.5 pe-2 font-medium">#</th>
                  <th className="py-1.5 pe-2 font-medium">
                    {t('tests.status', { defaultValue: 'Status' })}
                  </th>
                  <th className="py-1.5 pe-2 font-medium">
                    {t('tests.score', { defaultValue: 'Score' })}
                  </th>
                  <th className="py-1.5 pe-2 font-medium">%</th>
                  <th className="py-1.5 pe-2 font-medium">
                    {t('tests.passed', { defaultValue: 'Passed' })}
                  </th>
                  <th className="py-1.5 pe-2 font-medium">
                    {t('tests.submittedAt', { defaultValue: 'Submitted' })}
                  </th>
                  <th className="py-1.5 font-medium" />
                </tr>
              </thead>
              <tbody>
                {attempts.map((attempt) => (
                  <AttemptRows
                    key={attempt.id}
                    attempt={attempt}
                    expanded={expandedId === attempt.id}
                    regrading={regradeOne.isPending}
                    onToggle={() =>
                      setExpandedId((current) =>
                        current === attempt.id ? null : attempt.id,
                      )
                    }
                    onRegrade={() => regradeOne.mutate(attempt.id)}
                    onGraded={invalidate}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
        <AssessmentStudentActivity assessmentId={assessment.id} />
      </div>
    </Modal>
  );
}

function AttemptRows({
  attempt,
  expanded,
  regrading,
  onToggle,
  onRegrade,
  onGraded,
}: {
  attempt: AttemptRow;
  expanded: boolean;
  regrading: boolean;
  onToggle: () => void;
  onRegrade: () => void;
  onGraded: () => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      <tr className="border-b border-neutral-100 align-top">
        <td className="py-1.5 pe-2 font-medium text-neutral-800">
          {attempt.student_name ?? `#${attempt.student}`}
          {attempt.anonymous ? (
            <span className="ms-1 rounded bg-violet-100 px-1 py-0.5 text-[10px] text-violet-700">
              {t('tests.anonymousBadge', { defaultValue: 'Anonymous' })}
            </span>
          ) : null}
          {attempt.is_preview ? (
            <span className="ms-1 rounded bg-neutral-200 px-1 py-0.5 text-[10px] text-neutral-600">
              {t('tests.previewBadge', { defaultValue: 'Preview' })}
            </span>
          ) : null}
        </td>
        <td className="py-1.5 pe-2">{attempt.attempt_number}</td>
        <td className="py-1.5 pe-2">
          <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px] text-neutral-700">
            {attempt.status}
          </span>
          {typeof attempt.answers_count === 'number' ? (
            <span className="ms-1 text-neutral-500">
              {t('tests.answersCount', {
                count: attempt.answers_count,
                defaultValue: '{{count}} answered',
              })}
            </span>
          ) : null}
        </td>
        <td className="py-1.5 pe-2">{trimNum(attempt.total_score)}</td>
        <td className="py-1.5 pe-2">
          {attempt.percentage === null ? '—' : `${trimNum(attempt.percentage)}%`}
        </td>
        <td className="py-1.5 pe-2">
          {attempt.passed === null ? (
            '—'
          ) : attempt.passed ? (
            <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[11px] font-medium text-emerald-800">
              {t('tests.pass', { defaultValue: 'Pass' })}
            </span>
          ) : (
            <span className="rounded bg-red-100 px-1.5 py-0.5 text-[11px] font-medium text-red-800">
              {t('tests.fail', { defaultValue: 'Fail' })}
            </span>
          )}
        </td>
        <td className="py-1.5 pe-2 text-neutral-500">
          {formatDate(attempt.submitted_at)}
        </td>
        <td className="whitespace-nowrap py-1.5 text-end">
          <button
            type="button"
            onClick={onToggle}
            className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
          >
            {expanded
              ? t('tests.hideReview', { defaultValue: 'Hide' })
              : t('tests.review', { defaultValue: 'Review / grade' })}
          </button>
          <button
            type="button"
            disabled={regrading}
            onClick={onRegrade}
            className="ms-1 rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
          >
            {t('tests.regrade', { defaultValue: 'Regrade' })}
          </button>
        </td>
      </tr>
      {expanded ? (
        <tr className="border-b border-neutral-100">
          <td colSpan={8} className="bg-neutral-50 px-3 py-3">
            <AttemptReviewPanel attemptId={attempt.id} canGrade onGraded={onGraded} />
          </td>
        </tr>
      ) : null}
    </>
  );
}

// ── Per-attempt review (+ manual grading) ────────────────────────────

export function AttemptReviewPanel({
  attemptId,
  canGrade = false,
  onGraded,
}: {
  attemptId: number;
  canGrade?: boolean;
  onGraded?: () => void;
}) {
  const { t } = useTranslation();
  const reviewQuery = useQuery({
    queryKey: ['test-attempt-review', attemptId],
    queryFn: async () => (await attemptsApi.review(attemptId)).data,
  });
  const review = reviewQuery.data;

  if (reviewQuery.isLoading) {
    return (
      <p className="text-xs text-neutral-500">
        {t('tests.loadingReview', { defaultValue: 'Loading review…' })}
      </p>
    );
  }
  if (reviewQuery.isError || !review) {
    return <p className="text-xs text-danger-700">{t('common.error')}</p>;
  }

  const questions = review.questions ?? [];
  const grade = review.grade;

  return (
    <div className="space-y-3">
      {grade ? (
        <p className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded bg-neutral-200 px-1.5 py-0.5 font-medium text-neutral-800">
            {t('tests.gradeSummary', {
              score: trimNum(grade.total_score),
              pct:
                grade.percentage === null ? '—' : `${trimNum(grade.percentage)}%`,
              defaultValue: 'Score {{score}} · {{pct}}',
            })}
          </span>
          {grade.passed === null ? (
            <span className="text-neutral-500">
              {t('tests.pendingManual', {
                defaultValue: 'Awaiting manual grading',
              })}
            </span>
          ) : grade.passed ? (
            <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-800">
              {t('tests.pass', { defaultValue: 'Pass' })}
            </span>
          ) : (
            <span className="rounded bg-red-100 px-1.5 py-0.5 font-medium text-red-800">
              {t('tests.fail', { defaultValue: 'Fail' })}
            </span>
          )}
        </p>
      ) : null}

      {questions.length === 0 ? (
        <p className="text-xs text-neutral-500">
          {t('tests.reviewUnavailable', {
            defaultValue: 'No per-question review is available for this attempt.',
          })}
        </p>
      ) : (
        questions.map((row) => (
          <ReviewQuestion
            key={row.slot_number}
            attemptId={attemptId}
            row={row}
            canGrade={canGrade}
            onGraded={onGraded}
          />
        ))
      )}

      {review.overall_feedback && review.overall_feedback.length > 0 ? (
        <div className="rounded border border-neutral-200 bg-white p-2">
          {review.overall_feedback.map((entry, index) => (
            <p key={index} className="whitespace-pre-wrap text-xs text-neutral-700">
              {entry.feedback}
            </p>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function ReviewQuestion({
  attemptId,
  row,
  canGrade,
  onGraded,
}: {
  attemptId: number;
  row: AttemptReviewQuestion;
  canGrade: boolean;
  onGraded?: () => void;
}) {
  const { t } = useTranslation();
  const needsManual =
    MANUAL_TYPES.has(row.question.question_type) || row.score === null;
  // Human label for the engine state — the raw code ("gradedright")
  // rendered uppercase ran together as "GRADEDRIGHT" next to the
  // feedback text. Unknown states fall back to the raw value.
  const stateLabel = row.state
    ? t(`tests.state${row.state.charAt(0).toUpperCase()}${row.state.slice(1)}`, {
        defaultValue: row.state,
      })
    : null;
  const answerLines = describeAnswer(row.question, row.answer_data ?? null);
  // P1 (E20): parallel-grading state rides along in the review payload
  // for staff; absent for students and non-parallel assessments.
  const parallel = (
    row as AttemptReviewQuestion & { parallel?: ParallelMarkingInfo | null }
  ).parallel;

  return (
    <article className="rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
            {t('tests.questionNumber', {
              count: row.slot_number,
              defaultValue: 'Question {{count}}',
            })}
            {' · '}
            {row.question.question_type}
            {stateLabel ? ` · ${stateLabel}` : ''}
          </p>
          <p className="mt-1 whitespace-pre-wrap text-sm text-neutral-800">
            {row.question.stem}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {row.correct === true ? (
            <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[11px] font-medium text-emerald-800">
              {t('tests.correct', { defaultValue: 'Correct' })}
            </span>
          ) : row.correct === false && row.score !== null ? (
            <span className="rounded bg-red-100 px-1.5 py-0.5 text-[11px] font-medium text-red-800">
              {t('tests.incorrect', { defaultValue: 'Incorrect' })}
            </span>
          ) : row.score === null ? (
            <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[11px] font-medium text-amber-800">
              {t('tests.unscored', { defaultValue: 'Unscored' })}
            </span>
          ) : null}
          <span className="text-xs font-medium text-neutral-700">
            {trimNum(row.score)} / {trimNum(row.max_mark)}
          </span>
        </div>
      </header>

      <div className="mt-2 rounded bg-neutral-50 p-2">
        <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
          {t('tests.studentAnswer', { defaultValue: 'Student answer' })}
        </p>
        {answerLines.length === 0 ? (
          <p className="mt-1 text-xs italic text-neutral-500">
            {t('tests.noAnswer', { defaultValue: 'No answer given.' })}
          </p>
        ) : (
          answerLines.map((line, index) => (
            <p
              key={index}
              className="mt-1 whitespace-pre-wrap text-xs text-neutral-800"
            >
              {line}
            </p>
          ))
        )}
      </div>

      {row.feedback ? (
        <div className="mt-2 rounded bg-neutral-50 p-2">
          <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
            {t('tests.feedback', { defaultValue: 'Feedback' })}
          </p>
          <p className="mt-1 whitespace-pre-wrap text-xs text-neutral-700">
            {row.feedback}
          </p>
        </div>
      ) : null}

      {canGrade && parallel ? (
        <ParallelMarkingPanel
          attemptId={attemptId}
          row={row}
          parallel={parallel}
          onGraded={onGraded}
        />
      ) : null}

      {canGrade && needsManual ? (
        <ManualGradeForm
          key={`${row.slot_number}-${row.score ?? 'none'}`}
          attemptId={attemptId}
          row={row}
          onGraded={onGraded}
        />
      ) : null}
    </article>
  );
}

/**
 * Parallel grading (E20): both graders' marks, discrepancy state, and
 * — when the spread exceeded tolerance — the moderator's final-score
 * action. The other grader's mark stays hidden until both exist
 * (the API enforces that; this renders what it sends).
 */
function ParallelMarkingPanel({
  attemptId,
  row,
  parallel,
  onGraded,
}: {
  attemptId: number;
  row: AttemptReviewQuestion;
  parallel: ParallelMarkingInfo;
  onGraded?: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const maxMark = Number(row.max_mark);
  const [finalScore, setFinalScore] = useState('');
  const finalNumber = Number(finalScore);
  const finalValid =
    finalScore.trim() !== '' &&
    !Number.isNaN(finalNumber) &&
    finalNumber >= 0 &&
    (Number.isNaN(maxMark) || finalNumber <= maxMark);
  const markingId = parallel.markings[0]?.id;

  const moderate = useMutation({
    mutationFn: () =>
      manualMarkingsApi.moderate(markingId as number, {
        final_score: String(finalNumber),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ['test-attempt-review', attemptId],
      });
      onGraded?.();
      toast(
        t('tests.moderationSaved', {
          defaultValue: 'Moderation decision saved.',
        }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('tests.moderationFailed', {
            defaultValue: 'Could not save the moderation decision.',
          }),
        ),
        'error',
      ),
  });

  const statusLabel = {
    awaiting_second: t('tests.awaitingSecondGrader', {
      defaultValue: 'Awaiting the second grader',
    }),
    reconciled_average: t('tests.reconciledAverage', {
      defaultValue: 'Reconciled — average of both marks',
    }),
    moderation_required: t('tests.moderationRequired', {
      defaultValue: 'Discrepancy — moderation required',
    }),
    moderated: t('tests.moderated', {
      defaultValue: 'Moderated — final score set by moderator',
    }),
    not_applicable: '',
  }[parallel.reconciliation_status];

  return (
    <div className="mt-2 rounded border border-violet-200 bg-violet-50 p-2">
      <p className="flex flex-wrap items-center gap-2 text-[11px] font-medium uppercase tracking-wide text-violet-800">
        {t('tests.parallelGrading', { defaultValue: 'Parallel grading' })}
        {statusLabel ? (
          <span className="rounded bg-white px-1.5 py-0.5 normal-case tracking-normal text-violet-700">
            {statusLabel}
          </span>
        ) : null}
        {parallel.discrepancy_flagged ? (
          <span className="rounded bg-red-100 px-1.5 py-0.5 normal-case tracking-normal text-red-800">
            {t('tests.discrepancy', { defaultValue: 'Discrepancy' })}
          </span>
        ) : null}
      </p>
      {parallel.assigned_graders.length > 0 ? (
        <p className="mt-1 text-xs text-neutral-600">
          {parallel.assigned_graders
            .map(
              (grader) =>
                `${grader.role === 'primary' ? '1st' : '2nd'}: ${grader.grader_name}`,
            )
            .join(' · ')}
        </p>
      ) : null}
      <ul className="mt-1 space-y-0.5 text-xs text-neutral-800">
        {parallel.markings.map((marking) => (
          <li key={marking.id} className="flex flex-wrap gap-2">
            <span className="font-medium">
              {marking.is_secondary
                ? t('tests.secondaryMark', { defaultValue: 'Secondary' })
                : t('tests.primaryMark', { defaultValue: 'Primary' })}
              {marking.marker_name ? ` — ${marking.marker_name}` : ''}
            </span>
            <span>
              {marking.score === null
                ? t('tests.markHidden', {
                    defaultValue: 'hidden until both marks are in',
                  })
                : `${trimNum(marking.score)} / ${trimNum(marking.max_score)}`}
            </span>
          </li>
        ))}
        {parallel.markings.length === 0 ? (
          <li className="text-neutral-500">
            {t('tests.noMarksYet', { defaultValue: 'No marks yet.' })}
          </li>
        ) : null}
      </ul>
      {parallel.final_score !== null ? (
        <p className="mt-1 text-xs font-medium text-neutral-800">
          {t('tests.finalScore', {
            score: trimNum(parallel.final_score),
            max: trimNum(row.max_mark),
            defaultValue: 'Final: {{score}} / {{max}}',
          })}
        </p>
      ) : null}
      {parallel.reconciliation_status === 'moderation_required' &&
      markingId !== undefined ? (
        <form
          className="mt-2 flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (finalValid) moderate.mutate();
          }}
        >
          <label className="block text-xs text-neutral-600">
            {t('tests.moderatorFinalScore', {
              max: trimNum(row.max_mark),
              defaultValue: 'Moderator final score (out of {{max}})',
            })}
            <input
              type="number"
              min="0"
              max={Number.isNaN(maxMark) ? undefined : maxMark}
              step="any"
              value={finalScore}
              onChange={(event) => setFinalScore(event.target.value)}
              className="input mt-1 w-24 text-sm"
            />
          </label>
          <button
            type="submit"
            disabled={!finalValid || moderate.isPending}
            className="rounded bg-violet-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-violet-800 disabled:opacity-50"
          >
            {moderate.isPending
              ? t('common.saving')
              : t('tests.moderate', { defaultValue: 'Set final score' })}
          </button>
        </form>
      ) : null}
    </div>
  );
}

function ManualGradeForm({
  attemptId,
  row,
  onGraded,
}: {
  attemptId: number;
  row: AttemptReviewQuestion;
  onGraded?: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const maxMark = Number(row.max_mark);
  const [points, setPoints] = useState(
    row.score === null ? '' : trimNum(row.score),
  );
  const [comment, setComment] = useState('');

  const pointsNumber = Number(points);
  const valid =
    points.trim() !== '' &&
    !Number.isNaN(pointsNumber) &&
    pointsNumber >= 0 &&
    (Number.isNaN(maxMark) || pointsNumber <= maxMark);

  const grade = useMutation({
    mutationFn: () =>
      attemptsApi.manualGrade(attemptId, {
        slot_number: row.slot_number,
        fraction: String(
          maxMark > 0 ? Math.min(1, Math.max(0, pointsNumber / maxMark)) : 0,
        ),
        comment: comment.trim() || undefined,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ['test-attempt-review', attemptId],
      });
      onGraded?.();
      toast(t('tests.gradeSaved', { defaultValue: 'Grade saved.' }), 'success');
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('tests.gradeFailed', { defaultValue: 'Could not save the grade.' }),
        ),
        'error',
      ),
  });

  return (
    <form
      className="mt-2 flex flex-wrap items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) grade.mutate();
      }}
    >
      <label className="block text-xs text-neutral-600">
        {t('tests.manualScore', {
          max: trimNum(row.max_mark),
          defaultValue: 'Score (out of {{max}})',
        })}
        <input
          type="number"
          min="0"
          max={Number.isNaN(maxMark) ? undefined : maxMark}
          step="any"
          value={points}
          onChange={(event) => setPoints(event.target.value)}
          className="input mt-1 w-24 text-sm"
        />
      </label>
      <label className="block min-w-48 flex-1 text-xs text-neutral-600">
        {t('tests.manualComment', { defaultValue: 'Comment (optional)' })}
        <input
          value={comment}
          onChange={(event) => setComment(event.target.value)}
          className="input mt-1 w-full text-sm"
        />
      </label>
      <button
        type="submit"
        disabled={!valid || grade.isPending}
        className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
      >
        {grade.isPending
          ? t('common.saving')
          : t('tests.saveGrade', { defaultValue: 'Save grade' })}
      </button>
    </form>
  );
}

// ── Readable answer rendering ────────────────────────────────────────

interface ContentItem {
  id: string;
  text: string;
}

function contentItems(content: Record<string, unknown>, key: string): ContentItem[] {
  const raw = content[key];
  if (!Array.isArray(raw)) return [];
  return raw
    .filter(
      (entry): entry is Record<string, unknown> =>
        !!entry && typeof entry === 'object',
    )
    .map((entry, index) => ({
      id: String(entry.id ?? index),
      text: String(entry.text ?? entry.answer ?? entry.label ?? ''),
    }));
}

function textFor(items: ContentItem[], id: unknown): string {
  const match = items.find((item) => item.id === String(id));
  return match && match.text ? match.text : String(id);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

/**
 * Render a student's answer_data readably, resolving option/item ids
 * against the sanitized question content. Unknown shapes fall back to a
 * flattened key/value listing so nothing is silently hidden.
 */
export function describeAnswer(
  question: RenderedQuestion,
  answerData: Record<string, unknown> | null,
): string[] {
  if (!answerData || Object.keys(answerData).length === 0) return [];
  const content = question.content ?? {};
  const options = contentItems(content, 'options');
  const lines: string[] = [];

  if (answerData.selected_option_id !== undefined && answerData.selected_option_id !== null) {
    lines.push(textFor(options, answerData.selected_option_id));
  }
  if (Array.isArray(answerData.selected_option_ids)) {
    for (const id of answerData.selected_option_ids) {
      lines.push(`• ${textFor(options, id)}`);
    }
  }
  if (answerData.answer !== undefined && answerData.answer !== null) {
    const raw = answerData.answer;
    lines.push(
      typeof raw === 'boolean'
        ? raw
          ? 'True'
          : 'False'
        : options.length > 0
          ? textFor(options, raw)
          : String(raw),
    );
  }
  for (const key of ['text', 'essay_text', 'response', 'answer_text']) {
    const value = answerData[key];
    if (typeof value === 'string' && value.trim()) lines.push(value);
  }
  if (Array.isArray(answerData.answers)) {
    const entries = answerData.answers.filter(isRecord);
    entries
      .slice()
      .sort(
        (a, b) => Number(a.blank_index ?? 0) - Number(b.blank_index ?? 0),
      )
      .forEach((entry, index) => {
        const blank = Number(entry.blank_index ?? index) + 1;
        lines.push(`${blank}. ${String(entry.text ?? '')}`);
      });
  }
  if (Array.isArray(answerData.ordered_item_ids)) {
    const items = contentItems(content, 'items');
    answerData.ordered_item_ids.forEach((id, index) => {
      lines.push(`${index + 1}. ${textFor(items, id)}`);
    });
  }
  if (Array.isArray(answerData.pairs)) {
    const left = contentItems(content, 'left_items');
    const right = contentItems(content, 'right_items');
    for (const pair of answerData.pairs.filter(isRecord)) {
      lines.push(
        `${textFor(left, pair.left_id)} → ${textFor(right, pair.right_id)}`,
      );
    }
  }
  // Passage-based sub-answers and any other nested shape.
  for (const key of ['sub_answers', 'sub_questions']) {
    const raw = answerData[key];
    if (Array.isArray(raw)) {
      raw.forEach((entry, index) => {
        if (typeof entry === 'string' && entry.trim()) {
          lines.push(`${index + 1}. ${entry}`);
        } else if (isRecord(entry)) {
          const inner = describeAnswer(question, entry);
          lines.push(
            ...(inner.length > 0
              ? inner.map((line) => `${index + 1}. ${line}`)
              : []),
          );
        }
      });
    } else if (isRecord(raw)) {
      for (const [subKey, value] of Object.entries(raw)) {
        if (typeof value === 'string' && value.trim()) {
          lines.push(`${subKey}: ${value}`);
        } else if (isRecord(value)) {
          lines.push(...describeAnswer(question, value));
        }
      }
    }
  }

  if (lines.length > 0) return lines;

  // Fallback: flatten whatever was stored.
  for (const [key, value] of Object.entries(answerData)) {
    if (value === null || value === undefined || value === '') continue;
    lines.push(
      `${key}: ${typeof value === 'object' ? JSON.stringify(value) : String(value)}`,
    );
  }
  return lines;
}
