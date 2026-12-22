import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { assessmentsApi } from '@/api/assessment';
import { unpackList } from '@/api/pagination';
import { peerReviewApi, type PeerReviewListItem } from '@/api/peerReview';
import { rubricsApi } from '@/api/rubrics';
import { useToast } from '@/hooks/useToast';

/**
 * Peer review panel for one assessment (Blackboard parity row #32).
 *
 * Staff toggle peer review on the assessment, set how many classmates
 * each student reviews, distribute submitted attempts among reviewers
 * and watch completion. Students work their assigned (anonymized)
 * reviews — the payload never names the author or carries the answer
 * key — and read the anonymized feedback submitted on their own
 * attempt.
 *
 * Mounted by the coordinator (TestsTab/CourseDetail) with the
 * assessment's current peer-review settings as props; saving settings
 * PATCHes the assessment and calls `onSettingsSaved` so the parent can
 * refetch. Note the assessment *list* serializer does not carry
 * peer_review_enabled/count — source the props from the assessment
 * detail (assessmentsApi.get) or a refetch after save.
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

function trimNum(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  return Number.isNaN(number) ? String(value) : String(number);
}

function formatDate(value: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function statusBadge(status: string): string {
  if (status === 'submitted') return 'bg-emerald-100 text-emerald-800';
  if (status === 'in_progress') return 'bg-amber-100 text-amber-800';
  return 'bg-neutral-200 text-neutral-700';
}

export function PeerReviewPanel({
  assessmentId,
  isStaff,
  peerReviewEnabled,
  peerReviewCount,
  onSettingsSaved,
}: {
  assessmentId: number;
  isStaff: boolean;
  peerReviewEnabled: boolean;
  peerReviewCount: number;
  onSettingsSaved?: () => void;
}) {
  const { t } = useTranslation();

  return (
    <section className="space-y-4 rounded border border-neutral-200 bg-white p-3">
      <header>
        <h3 className="text-sm font-semibold text-neutral-900">
          {t('peerReview.title', { defaultValue: 'Peer review' })}
        </h3>
        <p className="mt-0.5 text-xs text-neutral-500">
          {isStaff
            ? t('peerReview.staffIntro', {
                defaultValue:
                  'Distribute submitted attempts among students for anonymized review.',
              })
            : t('peerReview.studentIntro', {
                defaultValue:
                  'Review your assigned classmates’ work anonymously, and read the feedback on your own submission.',
              })}
        </p>
      </header>

      {isStaff ? (
        <StaffPeerReview
          assessmentId={assessmentId}
          peerReviewEnabled={peerReviewEnabled}
          peerReviewCount={peerReviewCount}
          onSettingsSaved={onSettingsSaved}
        />
      ) : (
        <StudentPeerReview
          assessmentId={assessmentId}
          peerReviewEnabled={peerReviewEnabled}
        />
      )}
    </section>
  );
}

// ── Staff: settings, distribution, completion ────────────────────────

function StaffPeerReview({
  assessmentId,
  peerReviewEnabled,
  peerReviewCount,
  onSettingsSaved,
}: {
  assessmentId: number;
  peerReviewEnabled: boolean;
  peerReviewCount: number;
  onSettingsSaved?: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [enabled, setEnabled] = useState(peerReviewEnabled);
  const [count, setCount] = useState(String(peerReviewCount));
  // Last values known to be saved on the server. Tracked locally so the
  // form settles even if the parent does not refetch new props.
  const [saved, setSaved] = useState({
    enabled: peerReviewEnabled,
    count: peerReviewCount,
  });

  useEffect(() => {
    setEnabled(peerReviewEnabled);
    setCount(String(peerReviewCount));
    setSaved({ enabled: peerReviewEnabled, count: peerReviewCount });
  }, [peerReviewEnabled, peerReviewCount]);

  const countNumber = Number(count);
  const countValid =
    count.trim() !== '' && Number.isInteger(countNumber) && countNumber >= 1;
  const dirty = enabled !== saved.enabled || countNumber !== saved.count;

  const listKey = ['peer-reviews', 'staff-list', assessmentId];
  const listQuery = useQuery({
    queryKey: listKey,
    queryFn: async () => {
      // Backend paginates at 25 with no page_size override; walk pages
      // so the completion table is complete (capped at 500 rows).
      const rows: PeerReviewListItem[] = [];
      for (let page = 1; page <= 20; page += 1) {
        const data = (await peerReviewApi.list(assessmentId, page)).data;
        rows.push(...unpackList(data));
        if (Array.isArray(data) || !data.next) break;
      }
      return rows;
    },
  });
  const reviews = listQuery.data ?? [];
  const submittedCount = reviews.filter(
    (review) => review.status === 'submitted',
  ).length;

  const saveSettings = useMutation({
    mutationFn: () =>
      assessmentsApi.update(assessmentId, {
        peer_review_enabled: enabled,
        peer_review_count: countNumber,
      }),
    onSuccess: () => {
      setSaved({ enabled, count: countNumber });
      toast(
        t('peerReview.settingsSaved', {
          defaultValue: 'Peer review settings saved.',
        }),
        'success',
      );
      onSettingsSaved?.();
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('peerReview.settingsSaveFailed', {
            defaultValue: 'Could not save peer review settings.',
          }),
        ),
        'error',
      ),
  });

  const distribute = useMutation({
    mutationFn: () => peerReviewApi.distribute(assessmentId),
    onSuccess: (response) => {
      queryClient.invalidateQueries({ queryKey: listKey });
      toast(
        t('peerReview.distributed', {
          count: response.data.created,
          defaultValue: 'Distributed {{count}} new review assignment(s).',
        }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('peerReview.distributeFailed', {
            defaultValue: 'Could not distribute reviews.',
          }),
        ),
        'error',
      ),
  });

  return (
    <div className="space-y-4">
      <form
        className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (countValid && dirty) saveSettings.mutate();
        }}
      >
        <label className="flex items-center gap-2 text-xs text-neutral-700">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(event) => setEnabled(event.target.checked)}
          />
          {t('peerReview.enabledLabel', {
            defaultValue: 'Enable peer review for this assessment',
          })}
        </label>
        <label className="block max-w-xs text-xs text-neutral-600">
          {t('peerReview.countLabel', {
            defaultValue: 'Reviews each student completes',
          })}
          <input
            type="number"
            min="1"
            step="1"
            value={count}
            onChange={(event) => setCount(event.target.value)}
            required
            className="input mt-1 w-full text-sm"
          />
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="submit"
            disabled={saveSettings.isPending || !countValid || !dirty}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
          >
            {saveSettings.isPending
              ? t('common.saving')
              : t('peerReview.saveSettings', {
                  defaultValue: 'Save settings',
                })}
          </button>
          <button
            type="button"
            disabled={!saved.enabled || distribute.isPending}
            onClick={() => distribute.mutate()}
            className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
          >
            {distribute.isPending
              ? t('peerReview.distributing', {
                  defaultValue: 'Distributing…',
                })
              : t('peerReview.distribute', {
                  defaultValue: 'Distribute reviews',
                })}
          </button>
          {!saved.enabled ? (
            <span className="text-xs text-neutral-500">
              {t('peerReview.enableFirst', {
                defaultValue:
                  'Enable peer review and save before distributing.',
              })}
            </span>
          ) : dirty ? (
            <span className="text-xs text-neutral-500">
              {t('peerReview.unsavedHint', {
                defaultValue:
                  'Unsaved changes — distribution uses the saved settings.',
              })}
            </span>
          ) : null}
        </div>
      </form>

      <div className="space-y-2">
        <h4 className="text-xs font-semibold text-neutral-800">
          {t('peerReview.completionTitle', {
            defaultValue: 'Review completion',
          })}
          {reviews.length > 0 ? (
            <span className="ml-2 font-normal text-neutral-500">
              {t('peerReview.completionSummary', {
                submitted: submittedCount,
                total: reviews.length,
                defaultValue: '{{submitted}} of {{total}} submitted',
              })}
            </span>
          ) : null}
        </h4>
        {listQuery.isLoading ? (
          <p className="text-sm text-neutral-500">
            {t('peerReview.loadingReviews', {
              defaultValue: 'Loading reviews…',
            })}
          </p>
        ) : listQuery.isError ? (
          <p className="text-sm text-danger-700">{t('common.error')}</p>
        ) : reviews.length === 0 ? (
          <p className="text-sm text-neutral-500">
            {t('peerReview.noAssignments', {
              defaultValue:
                'No review assignments yet. Distribute reviews once students have submitted.',
            })}
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="text-neutral-500">
                  <th className="py-1 pr-3 font-medium">
                    {t('peerReview.reviewer', { defaultValue: 'Reviewer' })}
                  </th>
                  <th className="py-1 pr-3 font-medium">
                    {t('peerReview.reviewee', { defaultValue: 'Reviewee' })}
                  </th>
                  <th className="py-1 pr-3 font-medium">
                    {t('peerReview.status', { defaultValue: 'Status' })}
                  </th>
                  <th className="py-1 font-medium">
                    {t('peerReview.score', { defaultValue: 'Score' })}
                  </th>
                </tr>
              </thead>
              <tbody>
                {reviews.map((review) => (
                  <tr key={review.id} className="border-t border-neutral-100">
                    <td className="py-1.5 pr-3 text-neutral-800">
                      {review.reviewer_name || '—'}
                    </td>
                    <td className="py-1.5 pr-3 text-neutral-800">
                      {review.attempt_student_name ?? '—'}
                    </td>
                    <td className="py-1.5 pr-3">
                      <span
                        className={`rounded px-1.5 py-0.5 ${statusBadge(review.status)}`}
                      >
                        {review.status}
                      </span>
                    </td>
                    <td className="py-1.5 text-neutral-800">
                      {trimNum(review.score)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

// ── Student: assigned reviews + received feedback ────────────────────

function StudentPeerReview({
  assessmentId,
  peerReviewEnabled,
}: {
  assessmentId: number;
  peerReviewEnabled: boolean;
}) {
  const { t } = useTranslation();
  const [openReviewId, setOpenReviewId] = useState<number | null>(null);

  const myQuery = useQuery({
    queryKey: ['peer-reviews', 'my'],
    queryFn: async () => (await peerReviewApi.myReviews()).data,
  });
  const assigned = (myQuery.data ?? []).filter(
    (review) => review.assessment_id === assessmentId,
  );

  const receivedQuery = useQuery({
    queryKey: ['peer-reviews', 'received', assessmentId],
    queryFn: async () => (await peerReviewApi.received(assessmentId)).data,
  });
  const received = receivedQuery.data ?? [];

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <h4 className="text-xs font-semibold text-neutral-800">
          {t('peerReview.assignedTitle', {
            defaultValue: 'Reviews assigned to you',
          })}
        </h4>
        {myQuery.isLoading ? (
          <p className="text-sm text-neutral-500">
            {t('peerReview.loadingReviews', {
              defaultValue: 'Loading reviews…',
            })}
          </p>
        ) : myQuery.isError ? (
          <p className="text-sm text-danger-700">{t('common.error')}</p>
        ) : assigned.length === 0 ? (
          <p className="text-sm text-neutral-500">
            {peerReviewEnabled
              ? t('peerReview.noAssigned', {
                  defaultValue:
                    'No reviews assigned to you yet. Your instructor distributes them after submissions close.',
                })
              : t('peerReview.notEnabled', {
                  defaultValue: 'Peer review is not enabled for this assessment.',
                })}
          </p>
        ) : (
          <ul className="space-y-2">
            {assigned.map((review) => (
              <li
                key={review.review_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-neutral-200 bg-neutral-50 p-2"
              >
                <span className="flex flex-wrap items-center gap-2 text-xs text-neutral-700">
                  <span
                    className={`rounded px-1.5 py-0.5 ${statusBadge(review.status)}`}
                  >
                    {review.status}
                  </span>
                  <span>
                    {t('peerReview.anonymousSubmission', {
                      defaultValue: 'Anonymous submission',
                    })}
                  </span>
                  {review.submitted ? (
                    <span className="text-neutral-500">
                      {t('peerReview.yourScore', {
                        score: trimNum(review.my_score),
                        defaultValue: 'Your score: {{score}}',
                      })}
                    </span>
                  ) : null}
                </span>
                <button
                  type="button"
                  onClick={() =>
                    setOpenReviewId((current) =>
                      current === review.review_id ? null : review.review_id,
                    )
                  }
                  className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
                >
                  {openReviewId === review.review_id
                    ? t('common.close')
                    : review.submitted
                      ? t('peerReview.viewReview', {
                          defaultValue: 'View review',
                        })
                      : t('peerReview.openReview', {
                          defaultValue: 'Review submission',
                        })}
                </button>
              </li>
            ))}
          </ul>
        )}

        {openReviewId !== null ? (
          <ReviewDetail
            key={openReviewId}
            reviewId={openReviewId}
            onClose={() => setOpenReviewId(null)}
          />
        ) : null}
      </div>

      <div className="space-y-2">
        <h4 className="text-xs font-semibold text-neutral-800">
          {t('peerReview.receivedTitle', {
            defaultValue: 'Feedback on your submission',
          })}
        </h4>
        {receivedQuery.isLoading ? (
          <p className="text-sm text-neutral-500">
            {t('peerReview.loadingFeedback', {
              defaultValue: 'Loading feedback…',
            })}
          </p>
        ) : receivedQuery.isError ? (
          <p className="text-sm text-danger-700">{t('common.error')}</p>
        ) : received.length === 0 ? (
          <p className="text-sm text-neutral-500">
            {t('peerReview.noReceived', {
              defaultValue: 'No peer feedback received yet.',
            })}
          </p>
        ) : (
          <ul className="space-y-2">
            {received.map((review) => {
              const rubricEntries = Object.entries(review.rubric_scores ?? {});
              return (
                <li
                  key={review.review_id}
                  className="space-y-1 rounded border border-neutral-200 bg-neutral-50 p-3"
                >
                  <p className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
                    <span className="font-medium text-neutral-800">
                      {t('peerReview.receivedScore', {
                        score: trimNum(review.score),
                        defaultValue: 'Score: {{score}}',
                      })}
                    </span>
                    {review.submitted_at ? (
                      <span>{formatDate(review.submitted_at)}</span>
                    ) : null}
                  </p>
                  {rubricEntries.length > 0 ? (
                    <ul className="text-xs text-neutral-600">
                      {rubricEntries.map(([criterionId, score]) => (
                        <li key={criterionId}>
                          {t('peerReview.criterionScore', {
                            criterion: criterionId,
                            score: trimNum(score),
                            defaultValue: 'Criterion {{criterion}}: {{score}}',
                          })}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {review.comments ? (
                    <p className="whitespace-pre-wrap text-sm text-neutral-800">
                      {review.comments}
                    </p>
                  ) : (
                    <p className="text-xs text-neutral-500">
                      {t('peerReview.noComments', {
                        defaultValue: 'No comments left.',
                      })}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}

// ── One assigned review: anonymized paper + submit form ─────────────

function ReviewDetail({
  reviewId,
  onClose,
}: {
  reviewId: number;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const payloadKey = ['peer-reviews', 'payload', reviewId];
  const payloadQuery = useQuery({
    queryKey: payloadKey,
    queryFn: async () => (await peerReviewApi.payload(reviewId)).data,
  });
  const payload = payloadQuery.data;

  const rubricId = payload?.rubric_id ?? null;
  const rubricQuery = useQuery({
    queryKey: ['rubric', rubricId],
    queryFn: async () => (await rubricsApi.get(rubricId as number)).data,
    enabled: rubricId !== null,
  });
  const criteria = rubricQuery.data?.criteria ?? [];

  const [score, setScore] = useState('');
  const [comments, setComments] = useState('');
  const [rubricScores, setRubricScores] = useState<Record<number, string>>({});

  useEffect(() => {
    if (payload) {
      setScore(payload.my_score === null ? '' : trimNum(payload.my_score));
      setComments(payload.my_comments ?? '');
    }
    // Seed the form once per opened review; refetches after submit show
    // the read-only state instead of clobbering what was typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reviewId, payloadQuery.isSuccess]);

  const submit = useMutation({
    mutationFn: (data: {
      score?: string;
      rubric_scores?: Record<string, number>;
      comments?: string;
    }) => peerReviewApi.submit(reviewId, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['peer-reviews', 'my'] });
      queryClient.invalidateQueries({ queryKey: payloadKey });
      toast(
        t('peerReview.reviewSubmitted', {
          defaultValue: 'Review submitted. Thank you!',
        }),
        'success',
      );
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('peerReview.submitFailed', {
            defaultValue: 'Could not submit your review.',
          }),
        ),
        'error',
      ),
  });

  if (payloadQuery.isLoading) {
    return (
      <p className="text-sm text-neutral-500">
        {t('peerReview.loadingSubmission', {
          defaultValue: 'Loading submission…',
        })}
      </p>
    );
  }
  if (payloadQuery.isError || !payload) {
    return <p className="text-sm text-danger-700">{t('common.error')}</p>;
  }

  const answersByQuestion = new Map(
    payload.answers.map((answer) => [answer.question_version_id, answer]),
  );
  const totalPoints = payload.sections.reduce(
    (sum, section) =>
      sum +
      section.questions.reduce((sectionSum, question) => {
        const points = Number(question.points);
        return sectionSum + (Number.isNaN(points) ? 0 : points);
      }, 0),
    0,
  );

  const scoreNumber = Number(score);
  const scoreValid =
    score.trim() === '' || (!Number.isNaN(scoreNumber) && scoreNumber >= 0);
  const filledRubric = criteria
    .map((criterion) => ({
      criterion,
      raw: (rubricScores[criterion.id] ?? '').trim(),
    }))
    .filter((entry) => entry.raw !== '');
  const rubricValid = filledRubric.every((entry) => {
    const value = Number(entry.raw);
    return (
      !Number.isNaN(value) &&
      value >= 0 &&
      value <= Number(entry.criterion.max_score)
    );
  });
  const canSubmit =
    !payload.submitted &&
    scoreValid &&
    rubricValid &&
    (score.trim() !== '' || filledRubric.length > 0);

  const onSubmit = () => {
    if (!canSubmit) return;
    submit.mutate({
      ...(score.trim() !== '' ? { score: score.trim() } : {}),
      ...(filledRubric.length > 0
        ? {
            rubric_scores: Object.fromEntries(
              filledRubric.map((entry) => [
                String(entry.criterion.id),
                Number(entry.raw),
              ]),
            ),
          }
        : {}),
      comments: comments.trim(),
    });
  };

  // Cumulative question counts so numbering runs across sections.
  const sectionOffsets = payload.sections.map((_, index) =>
    payload.sections
      .slice(0, index)
      .reduce((sum, section) => sum + section.questions.length, 0),
  );

  return (
    <div className="space-y-4 rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className="text-sm font-semibold text-neutral-900">
            {payload.due_context ||
              t('peerReview.anonymousSubmission', {
                defaultValue: 'Anonymous submission',
              })}
          </h4>
          <p className="mt-0.5 text-xs text-neutral-500">
            {t('peerReview.anonymizedNote', {
              defaultValue:
                'The author’s identity is hidden. Judge the work on its merits.',
            })}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          {t('common.close')}
        </button>
      </header>

      {payload.sections.length === 0 ? (
        <p className="text-sm text-neutral-500">
          {t('peerReview.emptySubmission', {
            defaultValue: 'This submission has no readable content.',
          })}
        </p>
      ) : (
        payload.sections.map((section, sectionIndex) => (
          <div key={`section-${sectionIndex}`} className="space-y-3">
            {section.title ? (
              <h5 className="text-xs font-semibold text-neutral-800">
                {section.title}
              </h5>
            ) : null}
            {section.instructions ? (
              <p className="whitespace-pre-wrap rounded bg-neutral-50 p-2 text-xs text-neutral-600">
                {section.instructions}
              </p>
            ) : null}
            {section.questions.map((question, questionIndex) => {
              const questionId =
                typeof question.id === 'number' ? question.id : null;
              return (
                <PayloadQuestion
                  key={`question-${sectionIndex}-${questionIndex}`}
                  number={sectionOffsets[sectionIndex] + questionIndex + 1}
                  question={question}
                  answerData={
                    questionId !== null
                      ? (answersByQuestion.get(questionId)?.answer_data ?? null)
                      : null
                  }
                />
              );
            })}
          </div>
        ))
      )}

      {payload.submitted ? (
        <div className="space-y-1 rounded border border-emerald-200 bg-emerald-50 p-3">
          <p className="text-xs font-medium text-emerald-800">
            {t('peerReview.alreadySubmitted', {
              score: trimNum(payload.my_score),
              defaultValue: 'You submitted this review with a score of {{score}}.',
            })}
          </p>
          {payload.my_comments ? (
            <p className="whitespace-pre-wrap text-sm text-neutral-800">
              {payload.my_comments}
            </p>
          ) : null}
        </div>
      ) : (
        <form
          className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit();
          }}
        >
          <h5 className="text-xs font-semibold text-neutral-800">
            {t('peerReview.yourReview', { defaultValue: 'Your review' })}
          </h5>

          {rubricId !== null ? (
            rubricQuery.isLoading ? (
              <p className="text-sm text-neutral-500">
                {t('peerReview.loadingRubric', {
                  defaultValue: 'Loading rubric…',
                })}
              </p>
            ) : rubricQuery.isError ? (
              <p className="text-sm text-danger-700">{t('common.error')}</p>
            ) : (
              <div className="space-y-2">
                {criteria.map((criterion) => (
                  <label
                    key={criterion.id}
                    className="block text-xs text-neutral-600"
                  >
                    {criterion.name}
                    {criterion.description ? (
                      <span className="block text-neutral-500">
                        {criterion.description}
                      </span>
                    ) : null}
                    <span className="mt-1 flex items-center gap-2">
                      <input
                        type="number"
                        min="0"
                        max={String(criterion.max_score)}
                        step="any"
                        value={rubricScores[criterion.id] ?? ''}
                        onChange={(event) =>
                          setRubricScores((current) => ({
                            ...current,
                            [criterion.id]: event.target.value,
                          }))
                        }
                        className="input w-28 text-sm"
                      />
                      <span className="text-neutral-500">
                        {t('peerReview.outOf', {
                          max: trimNum(criterion.max_score),
                          defaultValue: 'out of {{max}}',
                        })}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            )
          ) : null}

          <label className="block max-w-xs text-xs text-neutral-600">
            {t('peerReview.scoreLabel', {
              defaultValue: 'Overall score',
            })}
            {totalPoints > 0 ? (
              <span className="text-neutral-500">
                {' '}
                (
                {t('peerReview.outOf', {
                  max: trimNum(totalPoints),
                  defaultValue: 'out of {{max}}',
                })}
                )
              </span>
            ) : null}
            <input
              type="number"
              min="0"
              step="any"
              value={score}
              onChange={(event) => setScore(event.target.value)}
              className="input mt-1 w-full text-sm"
            />
          </label>

          <label className="block text-xs text-neutral-600">
            {t('peerReview.commentsLabel', {
              defaultValue: 'Comments for your classmate',
            })}
            <textarea
              value={comments}
              onChange={(event) => setComments(event.target.value)}
              rows={4}
              className="input mt-1 w-full text-sm"
              placeholder={t('peerReview.commentsPlaceholder', {
                defaultValue:
                  'What worked well, and what could be improved?',
              })}
            />
          </label>

          {!canSubmit ? (
            <p className="text-xs text-neutral-500">
              {t('peerReview.scoreRequired', {
                defaultValue:
                  'Give an overall score or rubric scores to submit.',
              })}
            </p>
          ) : null}

          <button
            type="submit"
            disabled={!canSubmit || submit.isPending}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
          >
            {submit.isPending
              ? t('common.saving')
              : t('peerReview.submitReview', {
                  defaultValue: 'Submit review',
                })}
          </button>
        </form>
      )}
    </div>
  );
}

// ── Anonymized question + answer rendering ───────────────────────────
// Snapshot questions are untyped records ({id, stem, options, content,
// question_type, points}); answer_data shapes mirror QuestionAnswerInput.

type Id = string | number;

interface ChoiceItem {
  id: Id;
  text: string;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asId(value: unknown): Id | null {
  return typeof value === 'string' || typeof value === 'number' ? value : null;
}

function parseItems(value: unknown): ChoiceItem[] {
  if (!Array.isArray(value)) return [];
  const items: ChoiceItem[] = [];
  for (const entry of value) {
    const record = asRecord(entry);
    if (!record) continue;
    const id = asId(record.id);
    if (id === null) continue;
    items.push({ id, text: asString(record.text) || String(id) });
  }
  return items;
}

function parseIdList(value: unknown): Id[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (entry): entry is Id =>
      typeof entry === 'string' || typeof entry === 'number',
  );
}

function PayloadQuestion({
  number,
  question,
  answerData,
}: {
  number: number;
  question: Record<string, unknown>;
  answerData: Record<string, unknown> | null;
}) {
  const { t } = useTranslation();
  const content = asRecord(question.content) ?? {};
  const type = asString(question.question_type);

  const fillBlankStem = asString(content.stem_with_blanks);
  const stem =
    asString(content.stem) ||
    asString(content.prompt) ||
    asString(question.stem) ||
    fillBlankStem;
  const passage = asString(content.passage);
  const body = asString(content.body);
  const points = question.points;

  const options = parseItems(content.options).length
    ? parseItems(content.options)
    : parseItems(question.options);
  const selectedIds = new Set<string>();
  const single = asId(answerData?.selected_option_id);
  if (single !== null) selectedIds.add(String(single));
  for (const id of parseIdList(answerData?.selected_option_ids)) {
    selectedIds.add(String(id));
  }

  // Non-choice answers rendered as plain lines.
  const answerLines: string[] = [];
  if (answerData) {
    const text = asString(answerData.text);
    if (text.trim()) answerLines.push(text);
    if (typeof answerData.answer === 'boolean') {
      answerLines.push(
        answerData.answer
          ? t('tests.true', { defaultValue: 'True' })
          : t('tests.false', { defaultValue: 'False' }),
      );
    }
    if (Array.isArray(answerData.answers)) {
      for (const entry of answerData.answers) {
        const record = asRecord(entry);
        if (!record) continue;
        const blankText = asString(record.text);
        const index =
          typeof record.blank_index === 'number' ? record.blank_index + 1 : '?';
        answerLines.push(
          t('peerReview.blankAnswer', {
            number: index,
            text: blankText || '—',
            defaultValue: 'Blank {{number}}: {{text}}',
          }),
        );
      }
    }
    const ordered = parseIdList(answerData.ordered_item_ids);
    if (ordered.length > 0) {
      const items = new Map(
        parseItems(content.items).map((item) => [String(item.id), item.text]),
      );
      ordered.forEach((id, index) => {
        answerLines.push(`${index + 1}. ${items.get(String(id)) ?? String(id)}`);
      });
    }
    if (Array.isArray(answerData.pairs)) {
      const left = new Map(
        parseItems(content.left_items).map((item) => [
          String(item.id),
          item.text,
        ]),
      );
      const right = new Map(
        parseItems(content.right_items).map((item) => [
          String(item.id),
          item.text,
        ]),
      );
      for (const entry of answerData.pairs) {
        const record = asRecord(entry);
        if (!record) continue;
        const leftId = asId(record.left_id);
        const rightId = asId(record.right_id);
        if (leftId === null || rightId === null) continue;
        answerLines.push(
          `${left.get(String(leftId)) ?? String(leftId)} → ${right.get(String(rightId)) ?? String(rightId)}`,
        );
      }
    }
    if (options.length === 0 && selectedIds.size > 0) {
      answerLines.push([...selectedIds].join(', '));
    }
  }

  const hasAnswer = selectedIds.size > 0 || answerLines.length > 0;
  const displayStem =
    type === 'fill_blank' && fillBlankStem
      ? fillBlankStem.replace(/\{\{\d+\}\}/g, '_____')
      : stem;

  return (
    <article className="space-y-2 rounded border border-neutral-100 bg-neutral-50 p-3">
      <p className="flex flex-wrap items-baseline gap-2">
        <span className="text-xs font-semibold text-neutral-500">
          {t('peerReview.questionNumber', {
            number,
            defaultValue: 'Question {{number}}',
          })}
        </span>
        {points !== undefined && points !== null && points !== '' ? (
          <span className="text-[11px] text-neutral-500">
            {t('tests.totalPoints', {
              points: trimNum(points as string | number),
              defaultValue: '{{points}} point(s)',
            })}
          </span>
        ) : null}
      </p>
      {passage ? (
        <div className="whitespace-pre-wrap rounded border border-neutral-200 bg-white p-3 text-sm leading-relaxed text-neutral-800">
          {passage}
        </div>
      ) : null}
      {displayStem ? (
        <p className="whitespace-pre-wrap text-sm font-medium text-neutral-900">
          {displayStem}
        </p>
      ) : null}
      {body ? (
        <div className="whitespace-pre-wrap text-sm text-neutral-800">
          {body}
        </div>
      ) : null}

      {options.length > 0 ? (
        <ul className="space-y-1.5">
          {options.map((option) => {
            const selected = selectedIds.has(String(option.id));
            return (
              <li
                key={String(option.id)}
                className={`flex flex-wrap items-center gap-2 rounded border p-2 text-sm ${
                  selected
                    ? 'border-primary-600 bg-primary-50 text-neutral-900'
                    : 'border-neutral-200 bg-white text-neutral-700'
                }`}
              >
                <span className="whitespace-pre-wrap">{option.text}</span>
                {selected ? (
                  <span className="rounded bg-primary-700 px-1.5 py-0.5 text-[11px] font-medium text-white">
                    {t('peerReview.studentAnswer', {
                      defaultValue: 'Student’s answer',
                    })}
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}

      {answerLines.length > 0 ? (
        <div className="rounded border border-neutral-200 bg-white p-2">
          <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
            {t('peerReview.studentAnswer', {
              defaultValue: 'Student’s answer',
            })}
          </p>
          <p className="mt-1 whitespace-pre-wrap text-sm text-neutral-900">
            {answerLines.join('\n')}
          </p>
        </div>
      ) : null}

      {!hasAnswer && type !== 'informationitem' ? (
        <p className="text-xs italic text-neutral-500">
          {t('peerReview.noAnswer', { defaultValue: 'No answer given.' })}
        </p>
      ) : null}
    </article>
  );
}
