import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  collaborationApi,
  type Conversation,
  type GradingParticipant,
} from '@/api/collaboration';
import { useToast } from '@/hooks/useToast';

/**
 * Grading panel for a graded discussion/journal (P1, audit E8/E9).
 *
 * Two audiences, one panel, and the API decides which payload each gets:
 *
 * - **Teaching staff** (`can_grade`): set/change/clear points possible
 *   and gradebook weight, then grade each participant with feedback.
 *   The first grade creates the gradebook column server-side; clearing
 *   points removes it again.
 * - **Students**: their own grade and feedback only. In a group journal
 *   the posts are shared but the marks are not — this panel never
 *   receives a classmate's grade to render.
 *
 * Ungraded blog/wiki/class conversations render nothing; an ungraded
 * discussion/journal renders only the staff "make it graded" form.
 */

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: string } } })
    ?.response?.data?.detail;
  return detail ?? fallback;
}

export function ConversationGradingPanel({
  conversation,
  onChanged,
}: {
  conversation: Conversation;
  /** Called after points/grades change, so lists can refresh badges. */
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const gradeableKind =
    conversation.kind === 'discussion' || conversation.kind === 'journal';
  const staff = !!conversation.can_grade;

  const gradesQuery = useQuery({
    queryKey: ['conversation-grades', conversation.id],
    queryFn: async () =>
      (await collaborationApi.getConversationGrades(conversation.id)).data,
    enabled: gradeableKind && (!!conversation.is_graded || staff),
  });

  const invalidate = () => {
    queryClient.invalidateQueries({
      queryKey: ['conversation-grades', conversation.id],
    });
    queryClient.invalidateQueries({ queryKey: ['course-discussions'] });
    queryClient.invalidateQueries({ queryKey: ['conversations'] });
    queryClient.invalidateQueries({ queryKey: ['conversation', conversation.id] });
    onChanged?.();
  };

  const configure = useMutation({
    mutationFn: (data: { points_possible: string | null; grade_weight?: string | null }) =>
      collaborationApi.configureGrading(conversation.id, data),
    onSuccess: () => {
      invalidate();
      toast(
        t('courseDiscussions.gradingSaved', { defaultValue: 'Grading settings saved.' }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(errorDetail(error, t('common.error')), 'error'),
  });

  if (!gradeableKind) return null;
  if (!conversation.is_graded && !staff) return null;

  const data = gradesQuery.data;
  // Fresh query state wins over the (possibly stale) conversation prop,
  // e.g. right after staff make an ungraded thread graded.
  const isGraded = data?.is_graded ?? conversation.is_graded;
  const points = data?.points_possible ?? conversation.points_possible ?? null;
  const myGrade = data?.my_grade ?? conversation.my_grade ?? null;

  return (
    <section className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3">
      <header className="flex flex-wrap items-center gap-2">
        <h5 className="text-xs font-semibold text-neutral-800">
          {t('courseDiscussions.grading', { defaultValue: 'Grading' })}
        </h5>
        {points ? (
          <span className="rounded bg-blue-100 px-2 py-0.5 text-xs text-blue-800">
            {t('courseDiscussions.gradedPoints', {
              defaultValue: 'Graded · {{points}} points',
              points,
            })}
            {data?.grade_weight
              ? ` · ${t('courseDiscussions.gradeWeightValue', {
                  defaultValue: '{{weight}}% of grade',
                  weight: data.grade_weight,
                })}`
              : ''}
          </span>
        ) : (
          <span className="rounded bg-neutral-200 px-2 py-0.5 text-xs text-neutral-700">
            {t('courseDiscussions.ungraded', { defaultValue: 'Ungraded' })}
          </span>
        )}
        {conversation.group_name ? (
          <span className="rounded bg-purple-100 px-2 py-0.5 text-xs text-purple-800">
            {t('courseDiscussions.groupJournal', {
              defaultValue: 'Group journal · {{group}}',
              group: conversation.group_name,
            })}
          </span>
        ) : null}
      </header>

      {!staff && myGrade ? (
        <div className="rounded border border-neutral-200 bg-white p-3">
          <p className="text-sm font-medium text-neutral-900">
            {myGrade.score !== null
              ? t('courseDiscussions.yourGrade', {
                  defaultValue: 'Your grade: {{score}} / {{points}}',
                  score: myGrade.score,
                  points: points ?? '',
                })
              : t('courseDiscussions.feedbackOnly', {
                  defaultValue: 'Instructor feedback (not graded yet)',
                })}
          </p>
          {myGrade.feedback ? (
            <p className="mt-1 whitespace-pre-wrap text-sm text-neutral-700">
              {myGrade.feedback}
            </p>
          ) : null}
          {myGrade.graded_by_name ? (
            <p className="mt-1 text-xs text-neutral-500">
              {t('courseDiscussions.gradedBy', {
                defaultValue: 'Graded by {{name}}',
                name: myGrade.graded_by_name,
              })}
            </p>
          ) : null}
        </div>
      ) : null}
      {!staff && !myGrade && isGraded ? (
        <p className="text-xs text-neutral-500">
          {t('courseDiscussions.notGradedYet', {
            defaultValue: 'Not graded yet.',
          })}
        </p>
      ) : null}

      {staff ? (
        <>
          <ConfigureForm
            key={`${points ?? ''}-${data?.grade_weight ?? ''}`}
            points={points}
            weight={data?.grade_weight ?? conversation.grade_weight ?? null}
            pending={configure.isPending}
            onSubmit={(values) => configure.mutate(values)}
          />
          {isGraded ? (
            gradesQuery.isLoading ? (
              <p className="text-sm text-neutral-500">
                {t('courseDiscussions.loading')}
              </p>
            ) : (data?.participants ?? []).length === 0 ? (
              <p className="text-xs text-neutral-500">
                {t('courseDiscussions.noGradeableStudents', {
                  defaultValue: 'No students to grade yet.',
                })}
              </p>
            ) : (
              <ul className="divide-y divide-neutral-200 rounded border border-neutral-200 bg-white">
                {(data?.participants ?? []).map((participant) => (
                  <ParticipantRow
                    key={`${participant.student_id}-${participant.grade?.graded_at ?? ''}-${participant.grade?.score ?? ''}`}
                    conversationId={conversation.id}
                    participant={participant}
                    points={points}
                    onSaved={invalidate}
                  />
                ))}
              </ul>
            )
          ) : null}
        </>
      ) : null}
    </section>
  );
}

function ConfigureForm({
  points,
  weight,
  pending,
  onSubmit,
}: {
  points: string | null;
  weight: string | null;
  pending: boolean;
  onSubmit: (values: { points_possible: string | null; grade_weight?: string | null }) => void;
}) {
  const { t } = useTranslation();
  const [pointsValue, setPointsValue] = useState(points ?? '');
  const [weightValue, setWeightValue] = useState(weight ?? '');

  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({
          points_possible: pointsValue.trim() || null,
          grade_weight: weightValue.trim() || null,
        });
      }}
    >
      <label className="text-xs text-neutral-600">
        {t('courseDiscussions.pointsPossible', { defaultValue: 'Points possible' })}
        <input
          value={pointsValue}
          onChange={(event) => setPointsValue(event.target.value)}
          inputMode="decimal"
          placeholder={t('courseDiscussions.ungradedHint', {
            defaultValue: 'Blank = ungraded',
          })}
          className="mt-1 block w-32 rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <label className="text-xs text-neutral-600">
        {t('courseDiscussions.gradeWeight', {
          defaultValue: 'Gradebook weight %',
        })}
        <input
          value={weightValue}
          onChange={(event) => setWeightValue(event.target.value)}
          inputMode="decimal"
          placeholder={t('courseDiscussions.gradeWeightHint', {
            defaultValue: 'Defaults to points',
          })}
          className="mt-1 block w-32 rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <button
        type="submit"
        disabled={pending}
        className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
      >
        {pending
          ? t('common.saving')
          : t('courseDiscussions.saveGrading', { defaultValue: 'Save grading' })}
      </button>
      {points ? (
        <p className="w-full text-xs text-neutral-500">
          {t('courseDiscussions.clearPointsHint', {
            defaultValue:
              'Clearing points makes this ungraded and removes its gradebook column; grades and feedback are kept.',
          })}
        </p>
      ) : null}
    </form>
  );
}

function ParticipantRow({
  conversationId,
  participant,
  points,
  onSaved,
}: {
  conversationId: number;
  participant: GradingParticipant;
  points: string | null;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [score, setScore] = useState(participant.grade?.score ?? '');
  const [feedback, setFeedback] = useState(participant.grade?.feedback ?? '');

  const save = useMutation({
    mutationFn: () =>
      collaborationApi.gradeParticipant(conversationId, {
        student_id: participant.student_id,
        score: score.trim() || null,
        feedback: feedback.trim(),
      }),
    onSuccess: () => {
      onSaved();
      toast(
        t('courseDiscussions.gradeSaved', { defaultValue: 'Grade saved.' }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(errorDetail(error, t('common.error')), 'error'),
  });

  return (
    <li className="space-y-2 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-medium text-neutral-900">
          {participant.student_name}
        </span>
        <span className="text-xs text-neutral-500">
          {t('courseDiscussions.postCount', {
            defaultValue: '{{count}} post(s)',
            count: participant.post_count,
          })}
          {participant.grade?.score !== null && participant.grade
            ? ` · ${t('courseDiscussions.currentGrade', {
                defaultValue: 'graded {{score}}',
                score: participant.grade.score ?? '',
              })}`
            : ''}
        </span>
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-xs text-neutral-600">
          {t('courseDiscussions.score', { defaultValue: 'Score' })}
          {points ? ` / ${points}` : ''}
          <input
            value={score}
            onChange={(event) => setScore(event.target.value)}
            inputMode="decimal"
            placeholder={t('courseDiscussions.clearScoreHint', {
              defaultValue: 'Blank clears',
            })}
            className="mt-1 block w-28 rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="min-w-48 flex-1 text-xs text-neutral-600">
          {t('courseDiscussions.feedback', { defaultValue: 'Feedback' })}
          <input
            value={feedback}
            onChange={(event) => setFeedback(event.target.value)}
            className="mt-1 block w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <button
          type="button"
          disabled={save.isPending}
          onClick={() => save.mutate()}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {save.isPending
            ? t('common.saving')
            : t('courseDiscussions.saveGrade', { defaultValue: 'Save grade' })}
        </button>
      </div>
    </li>
  );
}
