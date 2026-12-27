import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { assessmentsApi, attemptsApi } from '@/api/assessment';
import { useToast } from '@/hooks/useToast';
import type {
  Assessment,
  AttemptLayoutSlot,
  AttemptReviewQuestion,
  AttemptWithGrading,
  RenderedQuestion,
} from '@/types/assessment';
import { QuestionAnswerInput, isAnswered } from './QuestionAnswerInput';

/**
 * Student test-taking + review (P0b).
 *
 * Flow: instructions / access code -> start attempt (or resume the given
 * attemptId, incl. staff preview attempts) -> one question at a time with
 * a navigation grid, flagging, debounced autosave via page-save, and a
 * countdown from the layout deadline that auto-submits at zero -> submit
 * confirmation -> receipt + score + review exactly as far as the review
 * payload's options expose it (grade / correctness / feedback / correct
 * answers are only rendered when present).
 */

export interface TestTakingProps {
  assessment: Assessment;
  /** Resume (or preview) an attempt that has already been started. */
  attemptId?: number | null;
  isPreview?: boolean;
  onClose: () => void;
}

type Phase = 'intro' | 'taking' | 'submitted';
type SaveState = 'idle' | 'unsaved' | 'saving' | 'saved' | 'error';
type AnswerMap = Record<number, Record<string, unknown> | null>;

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

function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `attempt-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

function formatRemaining(totalSeconds: number): string {
  const clamped = Math.max(0, totalSeconds);
  const hours = Math.floor(clamped / 3600);
  const minutes = Math.floor((clamped % 3600) / 60);
  const seconds = clamped % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return hours > 0
    ? `${hours}:${pad(minutes)}:${pad(seconds)}`
    : `${pad(minutes)}:${pad(seconds)}`;
}

function trimNumber(value: string | null | undefined): string | null {
  if (value === null || value === undefined || value === '') return null;
  const number = Number(value);
  return Number.isNaN(number) ? value : String(number);
}

/** Readable lines for a correct-answer payload, resolving ids to text. */
function correctAnswerLines(
  question: RenderedQuestion,
  correctAnswer: Record<string, unknown> | null,
  answerRows: Array<{ answer: string; fraction: string; feedback: string }>,
): string[] {
  const content = question.content ?? {};
  const textById = new Map<string, string>();
  for (const key of ['options', 'items', 'left_items', 'right_items']) {
    const raw = content[key];
    if (!Array.isArray(raw)) continue;
    for (const entry of raw) {
      if (entry && typeof entry === 'object') {
        const record = entry as Record<string, unknown>;
        if (
          (typeof record.id === 'string' || typeof record.id === 'number') &&
          typeof record.text === 'string'
        ) {
          textById.set(String(record.id), record.text);
        }
      }
    }
  }
  const label = (id: unknown): string =>
    typeof id === 'string' || typeof id === 'number'
      ? (textById.get(String(id)) ?? String(id))
      : '';

  if (correctAnswer && Object.keys(correctAnswer).length > 0) {
    if (correctAnswer.selected_option_id !== undefined) {
      return [label(correctAnswer.selected_option_id)].filter(Boolean);
    }
    if (Array.isArray(correctAnswer.selected_option_ids)) {
      return correctAnswer.selected_option_ids.map(label).filter(Boolean);
    }
    if (typeof correctAnswer.answer === 'boolean') {
      return [correctAnswer.answer ? 'True' : 'False'];
    }
    if (Array.isArray(correctAnswer.ordered_item_ids)) {
      return correctAnswer.ordered_item_ids.map(
        (id, index) => `${index + 1}. ${label(id)}`,
      );
    }
    if (Array.isArray(correctAnswer.pairs)) {
      return correctAnswer.pairs.flatMap((entry) => {
        if (!entry || typeof entry !== 'object') return [];
        const pair = entry as Record<string, unknown>;
        return [`${label(pair.left_id)} → ${label(pair.right_id)}`];
      });
    }
    if (Array.isArray(correctAnswer.answers)) {
      return correctAnswer.answers.flatMap((entry) => {
        if (!entry || typeof entry !== 'object') return [];
        const blank = entry as Record<string, unknown>;
        const index =
          typeof blank.blank_index === 'number' ? blank.blank_index + 1 : '?';
        return [`${index}. ${typeof blank.text === 'string' ? blank.text : ''}`];
      });
    }
    if (typeof correctAnswer.text === 'string' && correctAnswer.text) {
      return [correctAnswer.text];
    }
    return Object.entries(correctAnswer).map(
      ([key, entry]) => `${key}: ${typeof entry === 'string' ? entry : JSON.stringify(entry)}`,
    );
  }

  // Fall back to answer rows carrying credit (fraction > 0).
  return answerRows
    .filter((row) => Number(row.fraction) > 0)
    .map((row) => (row.feedback ? `${row.answer} — ${row.feedback}` : row.answer));
}

export function TestTaking({
  assessment,
  attemptId: attemptIdProp = null,
  isPreview = false,
  onClose,
}: TestTakingProps) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [attemptId, setAttemptId] = useState<number | null>(attemptIdProp);
  const [phase, setPhase] = useState<Phase>(attemptIdProp ? 'taking' : 'intro');
  const [accessCode, setAccessCode] = useState('');
  const [startError, setStartError] = useState<string | null>(null);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [answers, setAnswers] = useState<AnswerMap>({});
  const [flags, setFlags] = useState<Record<number, boolean>>({});
  const [saveState, setSaveState] = useState<SaveState>('idle');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitResult, setSubmitResult] = useState<AttemptWithGrading | null>(null);
  const [remainingSeconds, setRemainingSeconds] = useState<number | null>(null);
  const [initializedFor, setInitializedFor] = useState<number | null>(null);

  const answersRef = useRef<AnswerMap>({});
  const slotsRef = useRef<AttemptLayoutSlot[]>([]);
  const dirtyRef = useRef<Set<number>>(new Set());
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const submittingRef = useRef(false);
  const autoSubmittedRef = useRef(false);

  const layoutQuery = useQuery({
    queryKey: ['attempt-layout', attemptId],
    queryFn: async () => (await attemptsApi.layout(attemptId as number)).data,
    enabled: attemptId !== null && phase !== 'submitted',
  });
  const layout = layoutQuery.data;

  const slots = useMemo<AttemptLayoutSlot[]>(
    () => (layout ? layout.pages.flatMap((page) => page.slots) : []),
    [layout],
  );
  useEffect(() => {
    slotsRef.current = slots;
  }, [slots]);

  const effectivePreview = isPreview || Boolean(layout?.is_preview) || Boolean(submitResult?.is_preview);

  // Seed answers/flags from the layout once per attempt (resume support);
  // an already-submitted attempt goes straight to the receipt/review.
  useEffect(() => {
    if (!layout || attemptId === null || initializedFor === attemptId) return;
    const seededAnswers: AnswerMap = {};
    const seededFlags: Record<number, boolean> = {};
    for (const slot of layout.pages.flatMap((page) => page.slots)) {
      seededAnswers[slot.slot_number] = slot.answer_data ?? null;
      seededFlags[slot.slot_number] = Boolean(slot.flagged);
    }
    answersRef.current = seededAnswers;
    setAnswers(seededAnswers);
    setFlags(seededFlags);
    setCurrentIndex(0);
    dirtyRef.current.clear();
    setInitializedFor(attemptId);
    if (layout.status !== 'in_progress') {
      setPhase('submitted');
    }
  }, [layout, attemptId, initializedFor]);

  const flushSaves = useCallback(
    async (forceSlots: number[] = []): Promise<boolean> => {
      if (attemptId === null) return true;
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }
      const targets = new Set<number>([...dirtyRef.current, ...forceSlots]);
      const byPage = new Map<number, Array<{ slot_number: number; answer_data: Record<string, unknown>; action: 'save' }>>();
      for (const slotNumber of targets) {
        const answer = answersRef.current[slotNumber];
        // Never persist an untouched question (e.g. ordering presented
        // order) just because the student navigated past it.
        if (!answer && !dirtyRef.current.has(slotNumber)) continue;
        const slot = slotsRef.current.find((entry) => entry.slot_number === slotNumber);
        const page = slot?.page ?? 1;
        const rows = byPage.get(page) ?? [];
        rows.push({ slot_number: slotNumber, answer_data: answer ?? {}, action: 'save' });
        byPage.set(page, rows);
      }
      if (byPage.size === 0) return true;

      setSaveState('saving');
      try {
        await Promise.all(
          [...byPage.entries()].map(([page, rows]) =>
            attemptsApi.pageSave(attemptId, page, {
              idempotency_key: newIdempotencyKey(),
              answers: rows,
            }),
          ),
        );
        for (const rows of byPage.values()) {
          for (const row of rows) dirtyRef.current.delete(row.slot_number);
        }
        setSaveState(dirtyRef.current.size > 0 ? 'unsaved' : 'saved');
        return true;
      } catch {
        setSaveState('error');
        return false;
      }
    },
    [attemptId],
  );

  const scheduleAutosave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      void flushSaves();
    }, 1500);
  }, [flushSaves]);

  useEffect(
    () => () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    },
    [],
  );

  const doSubmit = useCallback(
    async (auto = false) => {
      if (attemptId === null || submittingRef.current) return;
      submittingRef.current = true;
      setSubmitting(true);
      try {
        await flushSaves();
        const { data } = await attemptsApi.submit(attemptId, {
          idempotency_key: newIdempotencyKey(),
        });
        setSubmitResult(data);
        setConfirmOpen(false);
        setPhase('submitted');
        queryClient.invalidateQueries({ queryKey: ['attempts'] });
        queryClient.invalidateQueries({
          queryKey: ['test-my-attempts', assessment.id],
        });
        queryClient.invalidateQueries({ queryKey: ['receipts'] });
        toast(
          auto
            ? t('tests.timeExpiredSubmitted', {
                defaultValue: 'Time expired — your attempt was submitted automatically.',
              })
            : t('tests.submitted', { defaultValue: 'Attempt submitted.' }),
          'success',
        );
      } catch (error) {
        toast(
          errorDetail(
            error,
            t('tests.submitFailed', { defaultValue: 'Could not submit your attempt.' }),
          ),
          'error',
        );
      } finally {
        submittingRef.current = false;
        setSubmitting(false);
      }
    },
    [attemptId, assessment.id, flushSaves, queryClient, t, toast],
  );

  const doSubmitRef = useRef(doSubmit);
  doSubmitRef.current = doSubmit;

  // Countdown from the layout deadline; auto-submit at zero.
  useEffect(() => {
    if (phase !== 'taking' || !layout?.deadline_at || initializedFor !== attemptId) {
      return undefined;
    }
    const deadline = new Date(layout.deadline_at).getTime();
    if (Number.isNaN(deadline)) return undefined;
    const tick = () => {
      const remaining = Math.ceil((deadline - Date.now()) / 1000);
      setRemainingSeconds(remaining);
      if (remaining <= 0 && !autoSubmittedRef.current) {
        autoSubmittedRef.current = true;
        void doSubmitRef.current(true);
      }
    };
    tick();
    const interval = setInterval(tick, 1000);
    return () => clearInterval(interval);
  }, [phase, layout?.deadline_at, initializedFor, attemptId]);

  const startMutation = useMutation({
    mutationFn: async () => {
      if (isPreview) {
        // Staff preview: flagged attempt, excluded from reports.
        return (await assessmentsApi.previewAttempt(assessment.id)).data;
      }
      return (
        await attemptsApi.start({
          assessment_id: assessment.id,
          ...(accessCode.trim() ? { access_code: accessCode.trim() } : {}),
        })
      ).data;
    },
    onSuccess: (attempt) => {
      setStartError(null);
      setAttemptId(attempt.id);
      setPhase('taking');
    },
    onError: (error: unknown) => {
      setStartError(
        errorDetail(
          error,
          t('tests.startFailed', { defaultValue: 'Could not start this test.' }),
        ),
      );
    },
  });

  const attemptQuery = useQuery({
    queryKey: ['attempt', attemptId],
    queryFn: async () => (await attemptsApi.get(attemptId as number)).data,
    enabled: attemptId !== null && phase === 'submitted',
  });
  const reviewQuery = useQuery({
    queryKey: ['attempt-review', attemptId],
    queryFn: async () => (await attemptsApi.review(attemptId as number)).data,
    enabled: attemptId !== null && phase === 'submitted',
    retry: false,
  });

  const answerableSlots = slots.filter(
    (slot) => slot.question.question_type !== 'informationitem',
  );
  const answeredCount = answerableSlots.filter((slot) =>
    isAnswered(slot.question, answers[slot.slot_number] ?? null),
  ).length;
  const unansweredSlots = answerableSlots.filter(
    (slot) => !isAnswered(slot.question, answers[slot.slot_number] ?? null),
  );
  const flaggedCount = slots.filter((slot) => flags[slot.slot_number]).length;
  const currentSlot = slots[Math.min(currentIndex, Math.max(slots.length - 1, 0))];

  const handleAnswer = (slot: AttemptLayoutSlot, value: Record<string, unknown>) => {
    const next = { ...answersRef.current, [slot.slot_number]: value };
    answersRef.current = next;
    setAnswers(next);
    dirtyRef.current.add(slot.slot_number);
    setSaveState('unsaved');
    scheduleAutosave();
  };

  const navigateTo = async (index: number) => {
    if (index < 0 || index >= slots.length || index === currentIndex) {
      setConfirmOpen(false);
      return;
    }
    // Save on navigation too (in addition to the debounce).
    await flushSaves(currentSlot ? [currentSlot.slot_number] : []);
    setConfirmOpen(false);
    setCurrentIndex(index);
  };

  const toggleFlag = async (slot: AttemptLayoutSlot) => {
    if (attemptId === null) return;
    const next = !flags[slot.slot_number];
    setFlags((prev) => ({ ...prev, [slot.slot_number]: next }));
    try {
      await attemptsApi.pageSave(attemptId, slot.page, {
        idempotency_key: newIdempotencyKey(),
        answers: [
          {
            slot_number: slot.slot_number,
            answer_data: { flagged: next },
            action: 'flag',
          },
        ],
      });
    } catch (error) {
      setFlags((prev) => ({ ...prev, [slot.slot_number]: !next }));
      toast(
        errorDetail(
          error,
          t('tests.flagFailed', { defaultValue: 'Could not update the flag.' }),
        ),
        'error',
      );
    }
  };

  const handleStart = () => {
    if (!isPreview && assessment.requires_access_code && !accessCode.trim()) {
      setStartError(
        t('tests.accessCodeRequired', { defaultValue: 'Enter the access code to start.' }),
      );
      return;
    }
    setStartError(null);
    startMutation.mutate();
  };

  const handleSaveAndExit = async () => {
    const saved = await flushSaves(currentSlot ? [currentSlot.slot_number] : []);
    if (!saved) {
      toast(
        t('tests.saveFailedStay', {
          defaultValue: 'Your answers could not be saved. Check your connection and try again.',
        }),
        'error',
      );
      return;
    }
    onClose();
  };

  const previewBanner = effectivePreview ? (
    <div className="rounded-lg border border-warning-600 bg-warning-50 px-4 py-2.5 text-sm font-medium text-warning-700">
      {t('tests.previewBanner', { defaultValue: 'Preview — not recorded' })}
    </div>
  ) : null;

  const header = (
    <header className="flex flex-wrap items-start justify-between gap-3">
      <h2 className="text-base font-semibold text-neutral-900">{assessment.title}</h2>
      {phase === 'taking' ? (
        <button
          type="button"
          onClick={() => void handleSaveAndExit()}
          className="rounded border border-neutral-300 px-3 py-1.5 text-xs font-medium text-neutral-700 hover:bg-neutral-50"
        >
          {t('tests.saveAndExit', { defaultValue: 'Save & exit' })}
        </button>
      ) : (
        <button
          type="button"
          onClick={onClose}
          className="rounded border border-neutral-300 px-3 py-1.5 text-xs font-medium text-neutral-700 hover:bg-neutral-50"
        >
          {t('common.close', { defaultValue: 'Close' })}
        </button>
      )}
    </header>
  );

  // ── Intro ────────────────────────────────────────────────────────────────
  if (phase === 'intro') {
    return (
      <section className="space-y-4">
        {previewBanner}
        {header}
        <form
          className="space-y-4 rounded-lg border border-neutral-200 bg-white p-5"
          onSubmit={(event) => {
            event.preventDefault();
            handleStart();
          }}
        >
          {assessment.instructions ? (
            <div className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-800">
              {assessment.instructions}
            </div>
          ) : assessment.description ? (
            <div className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-800">
              {assessment.description}
            </div>
          ) : null}

          <dl className="grid gap-3 text-sm sm:grid-cols-3">
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
                {t('tests.timeLimit', { defaultValue: 'Time limit' })}
              </dt>
              <dd className="mt-0.5 text-neutral-900">
                {assessment.effective_time_limit_minutes ??
                assessment.time_limit_minutes
                  ? t('tests.minutes', {
                      defaultValue: '{{count}} minutes',
                      count:
                        assessment.effective_time_limit_minutes ??
                        assessment.time_limit_minutes ??
                        0,
                    })
                  : t('tests.noTimeLimit', { defaultValue: 'No time limit' })}
                {assessment.effective_time_limit_minutes &&
                assessment.time_limit_minutes &&
                assessment.effective_time_limit_minutes !==
                  assessment.time_limit_minutes ? (
                  <span className="block text-xs text-neutral-500">
                    {t('tests.accommodatedTime', {
                      defaultValue:
                        'Includes your accommodation (standard {{count}} minutes)',
                      count: assessment.time_limit_minutes,
                    })}
                  </span>
                ) : null}
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
                {t('tests.maxAttempts', { defaultValue: 'Attempts allowed' })}
              </dt>
              <dd className="mt-0.5 text-neutral-900">{assessment.max_attempts}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-neutral-500">
                {t('tests.results', { defaultValue: 'Results' })}
              </dt>
              <dd className="mt-0.5 text-neutral-900">
                {assessment.show_results_after
                  ? t('tests.resultsAfterSubmit', {
                      defaultValue: 'Shown after you submit',
                    })
                  : t('tests.resultsReleasedLater', {
                      defaultValue: 'Released by your instructor',
                    })}
              </dd>
            </div>
          </dl>

          {assessment.requires_access_code && !isPreview ? (
            <div className="max-w-xs space-y-1">
              <label
                htmlFor="test-access-code"
                className="text-xs font-medium text-neutral-700"
              >
                {t('tests.accessCode', { defaultValue: 'Access code' })}
              </label>
              <input
                id="test-access-code"
                type="text"
                value={accessCode}
                onChange={(event) => setAccessCode(event.target.value)}
                autoComplete="off"
                className="input"
              />
            </div>
          ) : null}

          {startError ? (
            <p role="alert" className="rounded-lg bg-danger-50 px-3 py-2 text-sm text-danger-700">
              {startError}
            </p>
          ) : null}

          <button
            type="submit"
            disabled={startMutation.isPending}
            className="rounded bg-primary-700 px-4 py-2 text-sm font-medium text-white hover:bg-primary-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {startMutation.isPending
              ? t('tests.starting', { defaultValue: 'Starting…' })
              : t('tests.startTest', { defaultValue: 'Start test' })}
          </button>
        </form>
      </section>
    );
  }

  // ── Submitted: receipt + score + review ─────────────────────────────────
  if (phase === 'submitted') {
    const result = submitResult ?? attemptQuery.data ?? null;
    const review = reviewQuery.data;
    const grading = submitResult?.grading;
    const receipt = result?.receipt ?? null;
    const totalScore = trimNumber(
      review?.grade?.total_score ?? grading?.total_score ?? result?.total_score,
    );
    const percentage = trimNumber(
      review?.grade?.percentage ?? grading?.percentage ?? result?.percentage,
    );
    const passed = review?.grade?.passed ?? grading?.passed ?? result?.passed ?? null;
    const pendingManual = grading?.pending_manual ?? 0;

    const correctBySlot = new Map(
      (review?.correct_answers ?? []).map((entry) => [entry.slot_number, entry]),
    );
    const feedbackBySlot = new Map(
      (review?.general_feedback ?? []).map((entry) => [entry.slot_number, entry.feedback]),
    );

    return (
      <section className="space-y-4">
        {previewBanner}
        {header}

        <div className="space-y-3 rounded-lg border border-neutral-200 bg-white p-5">
          <h3 className="text-sm font-semibold text-neutral-900">
            {t('tests.submissionReceived', { defaultValue: 'Submission received' })}
          </h3>
          {receipt ? (
            <p className="text-sm text-neutral-700">
              {t('tests.confirmationNumber', { defaultValue: 'Confirmation number' })}:{' '}
              <span className="font-mono font-semibold text-neutral-900">
                {receipt.receipt_id}
              </span>
              {receipt.total_questions ? (
                <span className="text-neutral-500">
                  {' · '}
                  {t('tests.answeredOfTotal', {
                    defaultValue: '{{answered}} of {{total}} questions answered',
                    answered: receipt.questions_answered,
                    total: receipt.total_questions,
                  })}
                </span>
              ) : null}
            </p>
          ) : attemptQuery.isLoading ? (
            <p className="text-sm text-neutral-500">
              {t('tests.loadingReceipt', { defaultValue: 'Loading your receipt…' })}
            </p>
          ) : null}

          {totalScore !== null || percentage !== null || passed !== null ? (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              {totalScore !== null ? (
                <span className="text-neutral-800">
                  {t('tests.score', { defaultValue: 'Score' })}:{' '}
                  <strong className="text-neutral-900">{totalScore}</strong>
                </span>
              ) : null}
              {percentage !== null ? (
                <span className="text-neutral-800">
                  {t('tests.percentage', { defaultValue: 'Percentage' })}:{' '}
                  <strong className="text-neutral-900">{percentage}%</strong>
                </span>
              ) : null}
              {passed !== null ? (
                <span
                  className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                    passed
                      ? 'bg-success-50 text-success-700'
                      : 'bg-danger-50 text-danger-700'
                  }`}
                >
                  {passed
                    ? t('tests.passed', { defaultValue: 'Passed' })
                    : t('tests.notPassed', { defaultValue: 'Not passed' })}
                </span>
              ) : null}
            </div>
          ) : (
            <p className="text-sm text-neutral-600">
              {t('tests.resultNotAvailableYet', {
                defaultValue: 'Your result is not available yet.',
              })}
            </p>
          )}

          {pendingManual > 0 ? (
            <p className="rounded-lg bg-warning-50 px-3 py-2 text-sm text-warning-700">
              {pendingManual === 1
                ? t('tests.pendingManualOne', {
                    defaultValue: '1 question awaiting marking — your final score may change.',
                  })
                : t('tests.pendingManual', {
                    defaultValue:
                      '{{count}} questions awaiting marking — your final score may change.',
                    count: pendingManual,
                  })}
            </p>
          ) : null}
        </div>

        {review?.overall_feedback && review.overall_feedback.length > 0 ? (
          <div className="space-y-2 rounded-lg border border-neutral-200 bg-white p-5">
            <h3 className="text-sm font-semibold text-neutral-900">
              {t('tests.overallFeedback', { defaultValue: 'Overall feedback' })}
            </h3>
            {review.overall_feedback.map((entry, index) => (
              <p key={`overall-${index}`} className="whitespace-pre-wrap text-sm text-neutral-800">
                {entry.feedback}
              </p>
            ))}
          </div>
        ) : null}

        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-neutral-900">
            {t('tests.review', { defaultValue: 'Review' })}
          </h3>
          {reviewQuery.isLoading ? (
            <p className="text-sm text-neutral-500">
              {t('tests.loadingReview', { defaultValue: 'Loading review…' })}
            </p>
          ) : reviewQuery.isError ? (
            <p className="rounded-lg border border-neutral-200 bg-white p-4 text-sm text-neutral-600">
              {t('tests.reviewNotAvailable', {
                defaultValue:
                  'A detailed review is not available for this attempt right now.',
              })}
            </p>
          ) : !review?.questions || review.questions.length === 0 ? (
            <p className="rounded-lg border border-neutral-200 bg-white p-4 text-sm text-neutral-600">
              {t('tests.reviewNotAvailable', {
                defaultValue:
                  'A detailed review is not available for this attempt right now.',
              })}
            </p>
          ) : (
            review.questions.map((entry: AttemptReviewQuestion, index: number) => {
              const correctEntry = correctBySlot.get(entry.slot_number);
              const correctLines = correctEntry
                ? correctAnswerLines(
                    entry.question,
                    correctEntry.correct_answer,
                    correctEntry.answers ?? [],
                  )
                : [];
              const feedback = entry.feedback || feedbackBySlot.get(entry.slot_number);
              const score = trimNumber(entry.score);
              return (
                <article
                  key={entry.slot_number}
                  className="space-y-3 rounded-lg border border-neutral-200 bg-white p-5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="text-sm font-semibold text-neutral-900">
                      {t('tests.questionNumber', {
                        defaultValue: 'Question {{count}}',
                        count: index + 1,
                      })}
                    </h4>
                    <div className="flex items-center gap-2 text-xs">
                      {score !== null ? (
                        <span className="text-neutral-600">
                          {score} / {trimNumber(entry.max_mark) ?? entry.max_mark}
                        </span>
                      ) : null}
                      {score === null ? (
                        <span className="rounded-full bg-warning-50 px-2 py-0.5 font-semibold text-warning-700">
                          {t('tests.awaitingMarking', {
                            defaultValue: 'Awaiting marking',
                          })}
                        </span>
                      ) : entry.correct !== undefined &&
                        entry.correct !== null ? (
                        <span
                          className={`rounded-full px-2 py-0.5 font-semibold ${
                            entry.correct
                              ? 'bg-success-50 text-success-700'
                              : 'bg-danger-50 text-danger-700'
                          }`}
                        >
                          {entry.correct
                            ? t('tests.correct', { defaultValue: 'Correct' })
                            : t('tests.incorrect', { defaultValue: 'Incorrect' })}
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <QuestionAnswerInput
                    question={entry.question}
                    value={entry.answer_data ?? null}
                    onChange={() => undefined}
                    disabled
                  />

                  {correctLines.length > 0 ? (
                    <div className="rounded-lg bg-success-50 px-3 py-2 text-sm text-success-700">
                      <p className="font-semibold">
                        {t('tests.correctAnswer', { defaultValue: 'Correct answer' })}
                      </p>
                      <ul className="mt-1 space-y-0.5">
                        {correctLines.map((line, lineIndex) => (
                          <li key={`correct-${lineIndex}`} className="whitespace-pre-wrap">
                            {line}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}

                  {feedback ? (
                    <div className="rounded-lg bg-neutral-50 px-3 py-2 text-sm text-neutral-800">
                      <p className="font-semibold">
                        {t('tests.feedback', { defaultValue: 'Feedback' })}
                      </p>
                      <p className="mt-1 whitespace-pre-wrap">{feedback}</p>
                    </div>
                  ) : null}
                </article>
              );
            })
          )}
        </div>

        <button
          type="button"
          onClick={onClose}
          className="rounded bg-primary-700 px-4 py-2 text-sm font-medium text-white hover:bg-primary-800"
        >
          {t('common.close', { defaultValue: 'Close' })}
        </button>
      </section>
    );
  }

  // ── Taking ───────────────────────────────────────────────────────────────
  if (layoutQuery.isLoading || (attemptId !== null && initializedFor !== attemptId && !layoutQuery.isError)) {
    return (
      <section className="space-y-4">
        {previewBanner}
        {header}
        <p className="text-sm text-neutral-500">
          {t('tests.loadingTest', { defaultValue: 'Loading test…' })}
        </p>
      </section>
    );
  }

  if (layoutQuery.isError || !layout) {
    return (
      <section className="space-y-4">
        {previewBanner}
        {header}
        <div className="space-y-3 rounded-lg border border-neutral-200 bg-white p-5">
          <p className="text-sm text-danger-700">
            {errorDetail(
              layoutQuery.error,
              t('tests.loadFailed', { defaultValue: 'Could not load this test.' }),
            )}
          </p>
          <button
            type="button"
            onClick={() => void layoutQuery.refetch()}
            className="rounded border border-neutral-300 px-3 py-1.5 text-xs font-medium text-neutral-700 hover:bg-neutral-50"
          >
            {t('common.retry', { defaultValue: 'Retry' })}
          </button>
        </div>
      </section>
    );
  }

  if (slots.length === 0 || !currentSlot) {
    return (
      <section className="space-y-4">
        {previewBanner}
        {header}
        <p className="rounded-lg border border-neutral-200 bg-white p-5 text-sm text-neutral-600">
          {t('tests.noQuestions', { defaultValue: 'This test has no questions yet.' })}
        </p>
      </section>
    );
  }

  const timeWarning = remainingSeconds !== null && remainingSeconds < 300;
  const timeCritical = remainingSeconds !== null && remainingSeconds < 60;
  const saveLabel =
    saveState === 'saving'
      ? t('tests.saving', { defaultValue: 'Saving…' })
      : saveState === 'saved'
        ? t('tests.saved', { defaultValue: 'Saved' })
        : saveState === 'error'
          ? t('tests.saveFailed', { defaultValue: 'Save failed — will retry' })
          : saveState === 'unsaved'
            ? t('tests.unsavedChanges', { defaultValue: 'Unsaved changes' })
            : '';

  return (
    <section className="space-y-4">
      {previewBanner}
      {header}

      <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
        <p className="text-neutral-700">
          {t('tests.questionOf', {
            defaultValue: 'Question {{current}} of {{total}}',
            current: currentIndex + 1,
            total: slots.length,
          })}
          <span className="text-neutral-500">
            {' · '}
            {t('tests.answeredCount', {
              defaultValue: '{{answered}} of {{total}} answered',
              answered: answeredCount,
              total: answerableSlots.length,
            })}
          </span>
        </p>
        <div className="flex items-center gap-3">
          <span
            aria-live="polite"
            className={`text-xs ${saveState === 'error' ? 'font-medium text-danger-700' : 'text-neutral-500'}`}
          >
            {saveLabel}
          </span>
          {remainingSeconds !== null ? (
            <span
              aria-live={timeWarning ? 'polite' : undefined}
              className={`rounded px-2.5 py-1 font-mono text-sm font-semibold ${
                timeCritical
                  ? 'bg-danger-50 text-danger-700'
                  : timeWarning
                    ? 'bg-warning-50 text-warning-700'
                    : 'bg-neutral-100 text-neutral-800'
              }`}
            >
              {formatRemaining(remainingSeconds)}
              {timeWarning ? (
                <span className="ml-2 font-sans text-xs font-medium">
                  {t('tests.timeRunningOut', { defaultValue: 'Time running out' })}
                </span>
              ) : null}
            </span>
          ) : null}
        </div>
      </div>

      <div
        className="h-1.5 overflow-hidden rounded-full bg-neutral-100"
        role="progressbar"
        aria-valuenow={answeredCount}
        aria-valuemin={0}
        aria-valuemax={answerableSlots.length}
      >
        <div
          className="h-full bg-primary-600 transition-all"
          style={{
            width: `${
              answerableSlots.length > 0
                ? Math.round((answeredCount / answerableSlots.length) * 100)
                : 0
            }%`,
          }}
        />
      </div>

      <nav
        aria-label={t('tests.questionNavigation', { defaultValue: 'Question navigation' })}
        className="flex flex-wrap gap-1.5"
      >
        {slots.map((slot, index) => {
          const isInfo = slot.question.question_type === 'informationitem';
          const answered =
            !isInfo && isAnswered(slot.question, answers[slot.slot_number] ?? null);
          const flagged = Boolean(flags[slot.slot_number]);
          const isCurrent = index === currentIndex;
          return (
            <button
              key={slot.slot_number}
              type="button"
              onClick={() => void navigateTo(index)}
              aria-current={isCurrent ? 'true' : undefined}
              aria-label={[
                t('tests.questionNumber', {
                  defaultValue: 'Question {{count}}',
                  count: index + 1,
                }),
                isInfo
                  ? t('tests.information', { defaultValue: 'information' })
                  : answered
                    ? t('tests.answered', { defaultValue: 'answered' })
                    : t('tests.unanswered', { defaultValue: 'unanswered' }),
                flagged ? t('tests.flagged', { defaultValue: 'flagged' }) : '',
              ]
                .filter(Boolean)
                .join(', ')}
              className={`relative flex h-9 w-9 items-center justify-center rounded text-xs font-semibold ${
                isCurrent
                  ? 'bg-primary-700 text-white ring-2 ring-primary-600 ring-offset-1'
                  : answered
                    ? 'bg-primary-50 text-primary-700 hover:bg-primary-100'
                    : isInfo
                      ? 'border border-dashed border-neutral-300 bg-white text-neutral-500 hover:bg-neutral-50'
                      : 'border border-neutral-300 bg-white text-neutral-700 hover:bg-neutral-50'
              }`}
            >
              {index + 1}
              {flagged ? (
                <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full bg-warning-600 ring-2 ring-white" />
              ) : null}
            </button>
          );
        })}
      </nav>

      <article className="space-y-4 rounded-lg border border-neutral-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs font-medium uppercase tracking-wide text-neutral-500">
            {t('tests.questionNumber', {
              defaultValue: 'Question {{count}}',
              count: currentIndex + 1,
            })}
            {currentSlot.question.question_type !== 'informationitem' ? (
              <span className="normal-case tracking-normal">
                {' · '}
                {t('tests.marks', {
                  defaultValue: '{{count}} marks',
                  count: trimNumber(currentSlot.max_mark) ?? currentSlot.max_mark,
                })}
              </span>
            ) : null}
          </p>
          <button
            type="button"
            onClick={() => void toggleFlag(currentSlot)}
            aria-pressed={Boolean(flags[currentSlot.slot_number])}
            className={`rounded border px-3 py-1.5 text-xs font-medium ${
              flags[currentSlot.slot_number]
                ? 'border-warning-600 bg-warning-50 text-warning-700'
                : 'border-neutral-300 text-neutral-700 hover:bg-neutral-50'
            }`}
          >
            {flags[currentSlot.slot_number]
              ? t('tests.unflagQuestion', { defaultValue: 'Flagged — tap to unflag' })
              : t('tests.flagQuestion', { defaultValue: 'Flag for review' })}
          </button>
        </div>

        <QuestionAnswerInput
          key={currentSlot.slot_number}
          question={currentSlot.question}
          value={answers[currentSlot.slot_number] ?? null}
          onChange={(value) => handleAnswer(currentSlot, value)}
          disabled={submitting}
        />

        {currentSlot.question.hints && currentSlot.question.hints.length > 0 ? (
          <details className="text-sm">
            <summary className="cursor-pointer text-xs font-medium text-primary-700">
              {t('tests.hints', { defaultValue: 'Hints' })}
            </summary>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-neutral-700">
              {[...currentSlot.question.hints]
                .sort((a, b) => a.order - b.order)
                .map((hint) => (
                  <li key={hint.order} className="whitespace-pre-wrap">
                    {hint.text}
                  </li>
                ))}
            </ul>
          </details>
        ) : null}
      </article>

      <footer className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          disabled={currentIndex === 0}
          onClick={() => void navigateTo(currentIndex - 1)}
          className="rounded border border-neutral-300 px-4 py-2 text-sm font-medium text-neutral-700 hover:bg-neutral-50 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t('common.previous', { defaultValue: 'Previous' })}
        </button>
        <div className="flex gap-2">
          {currentIndex < slots.length - 1 ? (
            <button
              type="button"
              onClick={() => void navigateTo(currentIndex + 1)}
              className="rounded border border-primary-600 px-4 py-2 text-sm font-medium text-primary-700 hover:bg-primary-50"
            >
              {t('common.next', { defaultValue: 'Next' })}
            </button>
          ) : null}
          <button
            type="button"
            disabled={submitting}
            onClick={async () => {
              await flushSaves([currentSlot.slot_number]);
              setConfirmOpen(true);
            }}
            className="rounded bg-primary-700 px-4 py-2 text-sm font-medium text-white hover:bg-primary-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {t('tests.submitTest', { defaultValue: 'Submit test' })}
          </button>
        </div>
      </footer>

      {confirmOpen ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-neutral-900/50 p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-label={t('tests.confirmSubmitTitle', { defaultValue: 'Submit this test?' })}
            className="w-full max-w-md space-y-4 rounded-lg bg-white p-5 shadow-lg"
          >
            <h3 className="text-sm font-semibold text-neutral-900">
              {t('tests.confirmSubmitTitle', { defaultValue: 'Submit this test?' })}
            </h3>
            <ul className="space-y-1 text-sm text-neutral-700">
              <li>
                {t('tests.answeredCount', {
                  defaultValue: '{{answered}} of {{total}} answered',
                  answered: answeredCount,
                  total: answerableSlots.length,
                })}
              </li>
              <li className={unansweredSlots.length > 0 ? 'font-medium text-warning-700' : ''}>
                {unansweredSlots.length === 1
                  ? t('tests.unansweredOne', { defaultValue: '1 question unanswered' })
                  : t('tests.unansweredCount', {
                      defaultValue: '{{count}} questions unanswered',
                      count: unansweredSlots.length,
                    })}
              </li>
              {flaggedCount > 0 ? (
                <li>
                  {flaggedCount === 1
                    ? t('tests.flaggedOne', { defaultValue: '1 question flagged for review' })
                    : t('tests.flaggedCount', {
                        defaultValue: '{{count}} questions flagged for review',
                        count: flaggedCount,
                      })}
                </li>
              ) : null}
            </ul>

            {unansweredSlots.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {unansweredSlots.map((slot) => {
                  const index = slots.findIndex(
                    (entry) => entry.slot_number === slot.slot_number,
                  );
                  return (
                    <button
                      key={slot.slot_number}
                      type="button"
                      onClick={() => void navigateTo(index)}
                      className="rounded border border-warning-600 bg-warning-50 px-2.5 py-1 text-xs font-medium text-warning-700 hover:bg-warning-50"
                    >
                      {t('tests.goToQuestion', {
                        defaultValue: 'Question {{count}}',
                        count: index + 1,
                      })}
                    </button>
                  );
                })}
              </div>
            ) : null}

            <p className="text-xs text-neutral-500">
              {t('tests.submitWarning', {
                defaultValue: 'Once submitted, you cannot change your answers.',
              })}
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={submitting}
                onClick={() => setConfirmOpen(false)}
                className="rounded border border-neutral-300 px-4 py-2 text-sm font-medium text-neutral-700 hover:bg-neutral-50 disabled:opacity-60"
              >
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void doSubmit(false)}
                className="rounded bg-primary-700 px-4 py-2 text-sm font-medium text-white hover:bg-primary-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting
                  ? t('tests.submitting', { defaultValue: 'Submitting…' })
                  : t('tests.confirmSubmit', { defaultValue: 'Submit attempt' })}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}

export default TestTaking;
