import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { assessmentsApi, attemptsApi } from '@/api/assessment';
import { unpackList } from '@/api/pagination';
import { Modal } from '@/components/Modal';
import { useToast } from '@/hooks/useToast';
import type { Assessment, AssessmentAttempt } from '@/types/assessment';
import { QuestionBankManager } from './QuestionBankManager';
import { AiGenerateDrawer } from '@/components/ai/AiGenerateDrawer';
import { TestResults, AttemptReviewPanel } from './TestResults';
import { TestStructureBuilder } from './TestStructureBuilder';
import { TestTaking } from './TestTaking';
import { PeerReviewPanel } from './PeerReviewPanel';
import { AccommodationsPanel } from './AccommodationsPanel';
import { QuestionAnalysisPanel } from './QuestionAnalysisPanel';
import { ClassConversationPanel } from '@/components/ClassConversationPanel';

/**
 * The Tests tab (Moodle mod/quiz).
 *
 * Staff author tests, build their structure (specific questions + random
 * pool draws), publish/close them, preview as a student, manage question
 * banks and open results/manual grading. Students see published tests,
 * their attempts used, and start/resume or review a submitted attempt.
 * Question-bank management and test taking are sibling components mounted
 * by contract; this tab owns the list, the staff form and the student
 * entry points.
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

function formatDate(value: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function toLocalInput(value: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}`
  );
}

function trimNum(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  return Number.isNaN(number) ? String(value) : String(number);
}

interface TakingState {
  assessment: Assessment;
  attemptId: number | null;
  isPreview: boolean;
}

export function TestsTab({
  offeringId,
  courseId,
  isStaff,
}: {
  offeringId: number;
  courseId: number;
  isStaff: boolean;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [showNew, setShowNew] = useState(false);
  const [editing, setEditing] = useState<Assessment | null>(null);
  const [structureFor, setStructureFor] = useState<Assessment | null>(null);
  const [resultsFor, setResultsFor] = useState<Assessment | null>(null);
  const [showBanks, setShowBanks] = useState(false);
  const [showAiGenerate, setShowAiGenerate] = useState(false);
  const [taking, setTaking] = useState<TakingState | null>(null);

  const listKey = ['tests', courseId, offeringId];
  const listQuery = useQuery({
    queryKey: listKey,
    queryFn: async () =>
      unpackList(
        (
          await assessmentsApi.list({
            course_offering_id: String(offeringId),
            page_size: '100',
          })
        ).data,
      ),
    enabled: !!offeringId,
  });
  const allTests = listQuery.data ?? [];
  const tests = isStaff
    ? allTests
    : allTests.filter((test) => test.status === 'published');
  const invalidate = () => queryClient.invalidateQueries({ queryKey: listKey });

  const fail = (error: unknown, fallback: string) =>
    toast(errorDetail(error, fallback), 'error');

  const createTest = useMutation({
    mutationFn: (values: TestFormValues) =>
      assessmentsApi.create({ course_offering: offeringId, ...toPayload(values) }),
    onSuccess: () => {
      setShowNew(false);
      invalidate();
      toast(t('tests.created', { defaultValue: 'Test created.' }), 'success');
    },
    onError: (error: unknown) =>
      fail(error, t('tests.createFailed', { defaultValue: 'Could not create the test.' })),
  });

  const updateTest = useMutation({
    mutationFn: ({ id, values }: { id: number; values: TestFormValues }) =>
      assessmentsApi.update(id, toPayload(values, true)),
    onSuccess: () => {
      setEditing(null);
      invalidate();
      toast(t('tests.saved', { defaultValue: 'Test saved.' }), 'success');
    },
    onError: (error: unknown) =>
      fail(error, t('tests.saveFailed', { defaultValue: 'Could not save the test.' })),
  });

  const publishTest = useMutation({
    mutationFn: (test: Assessment) => assessmentsApi.publish(test.id),
    onSuccess: () => {
      invalidate();
      toast(t('tests.publishedToast', { defaultValue: 'Test published.' }), 'success');
    },
    onError: (error: unknown) =>
      fail(error, t('tests.publishFailed', { defaultValue: 'Could not publish the test.' })),
  });

  const closeTest = useMutation({
    mutationFn: (test: Assessment) => assessmentsApi.close(test.id),
    onSuccess: () => {
      invalidate();
      toast(t('tests.closedToast', { defaultValue: 'Test closed.' }), 'success');
    },
    onError: (error: unknown) =>
      fail(error, t('tests.closeFailed', { defaultValue: 'Could not close the test.' })),
  });

  const reopenTest = useMutation({
    mutationFn: (test: Assessment) =>
      assessmentsApi.update(test.id, { status: 'draft' }),
    onSuccess: () => {
      invalidate();
      toast(
        t('tests.reopenedToast', { defaultValue: 'Test moved back to draft.' }),
        'success',
      );
    },
    onError: (error: unknown) =>
      fail(error, t('tests.reopenFailed', { defaultValue: 'Could not reopen the test.' })),
  });

  const deleteTest = useMutation({
    mutationFn: (test: Assessment) => assessmentsApi.delete(test.id),
    onSuccess: () => {
      invalidate();
      toast(t('tests.deleted', { defaultValue: 'Test deleted.' }), 'success');
    },
    onError: (error: unknown) =>
      fail(error, t('tests.deleteFailed', { defaultValue: 'Could not delete the test.' })),
  });

  const previewTest = useMutation({
    mutationFn: (test: Assessment) => assessmentsApi.previewAttempt(test.id),
    onSuccess: (response, test) =>
      setTaking({ assessment: test, attemptId: response.data.id, isPreview: true }),
    onError: (error: unknown) =>
      fail(
        error,
        t('tests.previewFailed', {
          defaultValue: 'Could not start a preview. Add questions to the structure first.',
        }),
      ),
  });

  if (!offeringId) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <p className="text-sm text-neutral-600">
          {t('tests.noOffering', {
            defaultValue: 'This course has no offering to show tests for.',
          })}
        </p>
      </div>
    );
  }

  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-neutral-900">
          {t('tests.title', { defaultValue: 'Tests' })}
        </h2>
        {isStaff ? (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setShowBanks(true)}
              className="rounded border border-neutral-300 px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('tests.questionBanks', { defaultValue: 'Question banks' })}
            </button>
            <button
              type="button"
              onClick={() => setShowAiGenerate(true)}
              className="rounded border border-indigo-300 px-3 py-1.5 text-xs font-medium text-indigo-700 hover:bg-indigo-50"
            >
              {t('aiGenerate.button')}
            </button>
            <button
              type="button"
              onClick={() => {
                setEditing(null);
                setShowNew((open) => !open);
              }}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('tests.newTest', { defaultValue: 'New test' })}
            </button>
          </div>
        ) : null}
      </header>

      {isStaff && showNew ? (
        <TestForm
          heading={t('tests.newTest', { defaultValue: 'New test' })}
          pending={createTest.isPending}
          onCancel={() => setShowNew(false)}
          onSubmit={(values) => createTest.mutate(values)}
        />
      ) : null}

      {listQuery.isLoading ? (
        <p className="text-sm text-neutral-500">
          {t('tests.loading', { defaultValue: 'Loading tests…' })}
        </p>
      ) : listQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error')}</p>
      ) : tests.length === 0 ? (
        <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
          <h3 className="text-sm font-semibold text-neutral-800">
            {t('tests.emptyTitle', { defaultValue: 'No tests yet' })}
          </h3>
          <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
            {isStaff
              ? t('tests.emptyStaffBody', {
                  defaultValue:
                    'Create a test, add questions to its structure, then publish it for students.',
                })
              : t('tests.emptyStudentBody', {
                  defaultValue: 'No tests are open for this section.',
                })}
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {tests.map((test) =>
            editing?.id === test.id ? (
              <TestForm
                key={test.id}
                heading={t('tests.editTest', { defaultValue: 'Edit test' })}
                initial={formValuesFrom(test)}
                isEdit
                pending={updateTest.isPending}
                onCancel={() => setEditing(null)}
                onSubmit={(values) => updateTest.mutate({ id: test.id, values })}
              />
            ) : (
              <TestCard
                key={test.id}
                test={test}
                offeringId={offeringId}
                isStaff={isStaff}
                onSettingsSaved={invalidate}
                busy={
                  publishTest.isPending ||
                  closeTest.isPending ||
                  reopenTest.isPending ||
                  deleteTest.isPending ||
                  previewTest.isPending
                }
                onEdit={() => {
                  setShowNew(false);
                  setEditing(test);
                }}
                onPublish={() => publishTest.mutate(test)}
                onClose={() => closeTest.mutate(test)}
                onReopen={() => reopenTest.mutate(test)}
                onDelete={() => {
                  if (
                    window.confirm(
                      t('tests.confirmDelete', {
                        title: test.title,
                        defaultValue:
                          'Delete “{{title}}”? Its structure and attempts will be removed.',
                      }),
                    )
                  ) {
                    deleteTest.mutate(test);
                  }
                }}
                onStructure={() => setStructureFor(test)}
                onResults={() => setResultsFor(test)}
                onPreview={() => previewTest.mutate(test)}
                onTake={(attemptId) =>
                  setTaking({ assessment: test, attemptId, isPreview: false })
                }
              />
            ),
          )}
        </div>
      )}

      {isStaff && structureFor ? (
        <TestStructureBuilder
          assessment={structureFor}
          onClose={() => {
            setStructureFor(null);
            invalidate();
          }}
        />
      ) : null}

      {isStaff && resultsFor ? (
        <TestResults
          assessment={resultsFor}
          onClose={() => {
            setResultsFor(null);
            invalidate();
          }}
        />
      ) : null}

      {isStaff && showBanks ? (
        <Modal
          open
          wide
          onClose={() => setShowBanks(false)}
          title={t('tests.questionBanks', { defaultValue: 'Question banks' })}
        >
          <QuestionBankManager onClose={() => setShowBanks(false)} offeringId={offeringId} />
        </Modal>
      ) : null}

      {isStaff && showAiGenerate ? (
        <AiGenerateDrawer
          open
          mode="assessment"
          initialOfferingId={offeringId}
          onClose={() => setShowAiGenerate(false)}
        />
      ) : null}

      {taking ? (
        <TestTaking
          assessment={taking.assessment}
          attemptId={taking.attemptId}
          isPreview={taking.isPreview}
          onClose={() => {
            setTaking(null);
            invalidate();
            queryClient.invalidateQueries({ queryKey: ['test-my-attempts'] });
          }}
        />
      ) : null}
    </section>
  );
}

// ── Staff create/edit form ───────────────────────────────────────────

interface TestFormValues {
  title: string;
  description: string;
  instructions: string;
  timeLimit: string;
  maxAttempts: string;
  cooldown: string;
  deadline: string;
  passingScorePct: string;
  showResultsAfter: boolean;
  showCorrectAnswers: boolean;
  shuffleQuestions: boolean;
  shuffleOptions: boolean;
  accessCode: string;
  clearAccessCode: boolean;
  navigationMode: Assessment['navigation_mode'];
  anonymousGrading: 'none' | 'blind' | 'double';
  classConversations: boolean;
}

const BLANK_FORM: TestFormValues = {
  title: '',
  description: '',
  instructions: '',
  timeLimit: '',
  maxAttempts: '1',
  cooldown: '0',
  deadline: '',
  passingScorePct: '70',
  showResultsAfter: true,
  showCorrectAnswers: false,
  shuffleQuestions: false,
  shuffleOptions: false,
  accessCode: '',
  clearAccessCode: false,
  navigationMode: 'free',
  anonymousGrading: 'none',
  classConversations: false,
};

function formValuesFrom(test: Assessment): TestFormValues {
  return {
    title: test.title,
    description: test.description ?? '',
    instructions: test.instructions ?? '',
    timeLimit:
      test.time_limit_minutes === null ? '' : String(test.time_limit_minutes),
    maxAttempts: String(test.max_attempts),
    cooldown: String(test.cooldown_minutes),
    deadline: toLocalInput(test.deadline),
    passingScorePct: trimNum(test.passing_score_pct),
    showResultsAfter: test.show_results_after,
    showCorrectAnswers: test.show_correct_answers,
    shuffleQuestions: test.shuffle_questions,
    shuffleOptions: test.shuffle_options,
    // Write-only: never echoed back. Blank on edit = leave unchanged.
    accessCode: '',
    clearAccessCode: false,
    navigationMode: test.navigation_mode,
    anonymousGrading: test.anonymous_grading ?? 'none',
    classConversations: !!test.class_conversations_enabled,
  };
}

function toPayload(values: TestFormValues, isEdit = false): Partial<Assessment> {
  const payload: Partial<Assessment> = {
    title: values.title.trim(),
    description: values.description.trim(),
    instructions: values.instructions.trim(),
    time_limit_minutes:
      values.timeLimit.trim() === '' ? null : Number(values.timeLimit),
    max_attempts: Number(values.maxAttempts),
    cooldown_minutes: Number(values.cooldown),
    deadline: values.deadline ? new Date(values.deadline).toISOString() : null,
    passing_score_pct: values.passingScorePct,
    show_results_after: values.showResultsAfter,
    show_correct_answers: values.showCorrectAnswers,
    shuffle_questions: values.shuffleQuestions,
    shuffle_options: values.shuffleOptions,
    navigation_mode: values.navigationMode,
    anonymous_grading: values.anonymousGrading,
    class_conversations_enabled: values.classConversations,
  };
  if (values.accessCode.trim() !== '') {
    payload.access_code = values.accessCode.trim();
  } else if (!isEdit || values.clearAccessCode) {
    // '' clears the code; on edit only send it when staff asked to clear.
    payload.access_code = '';
  }
  return payload;
}

function TestForm({
  heading,
  initial,
  isEdit = false,
  pending,
  onCancel,
  onSubmit,
}: {
  heading: string;
  initial?: TestFormValues;
  isEdit?: boolean;
  pending: boolean;
  onCancel: () => void;
  onSubmit: (values: TestFormValues) => void;
}) {
  const { t } = useTranslation();
  const [form, setForm] = useState<TestFormValues>(initial ?? BLANK_FORM);
  const update = (patch: Partial<TestFormValues>) =>
    setForm((current) => ({ ...current, ...patch }));

  const timeLimit = Number(form.timeLimit);
  const maxAttempts = Number(form.maxAttempts);
  const cooldown = Number(form.cooldown);
  const passing = Number(form.passingScorePct);
  const canSubmit =
    form.title.trim().length > 0 &&
    (form.timeLimit.trim() === '' ||
      (Number.isInteger(timeLimit) && timeLimit > 0)) &&
    Number.isInteger(maxAttempts) &&
    maxAttempts >= 0 &&
    Number.isInteger(cooldown) &&
    cooldown >= 0 &&
    !Number.isNaN(passing) &&
    passing >= 0 &&
    passing <= 100;

  const checkboxes: Array<{
    key: 'showResultsAfter' | 'showCorrectAnswers' | 'shuffleQuestions' | 'shuffleOptions';
    label: string;
  }> = [
    {
      key: 'showResultsAfter',
      label: t('tests.showResultsAfter', {
        defaultValue: 'Show results after submission',
      }),
    },
    {
      key: 'showCorrectAnswers',
      label: t('tests.showCorrectAnswers', {
        defaultValue: 'Show correct answers in review',
      }),
    },
    {
      key: 'shuffleQuestions',
      label: t('tests.shuffleQuestions', { defaultValue: 'Shuffle questions' }),
    },
    {
      key: 'shuffleOptions',
      label: t('tests.shuffleOptions', { defaultValue: 'Shuffle answer options' }),
    },
  ];

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSubmit) onSubmit(form);
      }}
    >
      <h3 className="text-sm font-semibold text-neutral-800">{heading}</h3>
      <label className="block text-xs text-neutral-600">
        {t('tests.titleLabel', { defaultValue: 'Title' })}
        <input
          value={form.title}
          onChange={(event) => update({ title: event.target.value })}
          required
          maxLength={255}
          className="input mt-1 w-full text-sm"
        />
      </label>
      <label className="block text-xs text-neutral-600">
        {t('tests.descriptionLabel', { defaultValue: 'Description' })}
        <textarea
          value={form.description}
          onChange={(event) => update({ description: event.target.value })}
          rows={2}
          className="input mt-1 w-full text-sm"
        />
      </label>
      <label className="block text-xs text-neutral-600">
        {t('tests.instructionsLabel', {
          defaultValue: 'Instructions for students',
        })}
        <textarea
          value={form.instructions}
          onChange={(event) => update({ instructions: event.target.value })}
          rows={3}
          className="input mt-1 w-full text-sm"
        />
      </label>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label className="block text-xs text-neutral-600">
          {t('tests.timeLimitLabel', {
            defaultValue: 'Time limit in minutes (blank = none)',
          })}
          <input
            type="number"
            min="1"
            step="1"
            value={form.timeLimit}
            onChange={(event) => update({ timeLimit: event.target.value })}
            className="input mt-1 w-full text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('tests.deadlineLabel', { defaultValue: 'Deadline (optional)' })}
          <input
            type="datetime-local"
            value={form.deadline}
            onChange={(event) => update({ deadline: event.target.value })}
            className="input mt-1 w-full text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('tests.maxAttemptsLabel', {
            defaultValue: 'Maximum attempts (0 = unlimited)',
          })}
          <input
            type="number"
            min="0"
            step="1"
            value={form.maxAttempts}
            onChange={(event) => update({ maxAttempts: event.target.value })}
            required
            className="input mt-1 w-full text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('tests.cooldownLabel', {
            defaultValue: 'Cooldown between attempts (minutes)',
          })}
          <input
            type="number"
            min="0"
            step="1"
            value={form.cooldown}
            onChange={(event) => update({ cooldown: event.target.value })}
            required
            className="input mt-1 w-full text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('tests.passingScoreLabel', { defaultValue: 'Pass mark (%)' })}
          <input
            type="number"
            min="0"
            max="100"
            step="any"
            value={form.passingScorePct}
            onChange={(event) => update({ passingScorePct: event.target.value })}
            required
            className="input mt-1 w-full text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('tests.navigationLabel', { defaultValue: 'Navigation' })}
          <select
            value={form.navigationMode}
            onChange={(event) =>
              update({
                navigationMode: event.target.value as Assessment['navigation_mode'],
              })
            }
            className="input mt-1 w-full text-sm"
          >
            <option value="free">
              {t('tests.navigationFree', {
                defaultValue: 'Free — move between questions',
              })}
            </option>
            <option value="linear">
              {t('tests.navigationLinear', {
                defaultValue: 'Linear — answer in order, no going back',
              })}
            </option>
            <option value="section_locked">
              {t('tests.navigationSectionLocked', {
                defaultValue: 'Section locked',
              })}
            </option>
          </select>
        </label>
        <label className="block text-xs text-neutral-600">
          {isEdit
            ? t('tests.accessCodeEditLabel', {
                defaultValue: 'Access code (blank = keep current)',
              })
            : t('tests.accessCodeLabel', {
                defaultValue: 'Access code (optional)',
              })}
          <input
            value={form.accessCode}
            onChange={(event) => update({ accessCode: event.target.value })}
            autoComplete="off"
            className="input mt-1 w-full text-sm"
          />
        </label>
        {isEdit ? (
          <label className="flex items-end gap-2 pb-1 text-xs text-neutral-700">
            <input
              type="checkbox"
              checked={form.clearAccessCode}
              onChange={(event) =>
                update({ clearAccessCode: event.target.checked })
              }
            />
            {t('tests.clearAccessCode', {
              defaultValue: 'Remove the access code',
            })}
          </label>
        ) : null}
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label className="block text-xs text-neutral-600">
          {t('tests.anonymousGradingLabel', { defaultValue: 'Anonymous grading' })}
          <select
            value={form.anonymousGrading}
            disabled={form.classConversations}
            onChange={(event) =>
              update({
                anonymousGrading: event.target
                  .value as TestFormValues['anonymousGrading'],
              })
            }
            className="input mt-1 w-full text-sm"
          >
            <option value="none">
              {t('tests.anonymousNone', { defaultValue: 'Off' })}
            </option>
            <option value="blind">
              {t('tests.anonymousBlind', { defaultValue: 'Blind (single grader)' })}
            </option>
            <option value="double">
              {t('tests.anonymousDouble', {
                defaultValue: 'Parallel (two graders)',
              })}
            </option>
          </select>
        </label>
        <label className="flex items-end gap-2 pb-1 text-xs text-neutral-700">
          <input
            type="checkbox"
            checked={form.classConversations}
            disabled={form.anonymousGrading !== 'none'}
            onChange={(event) =>
              update({ classConversations: event.target.checked })
            }
          />
          {t('tests.classConversationsLabel', {
            defaultValue: 'Class conversations',
          })}
        </label>
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {checkboxes.map(({ key, label }) => (
          <label key={key} className="flex items-center gap-2 text-xs text-neutral-700">
            <input
              type="checkbox"
              checked={form[key]}
              onChange={(event) => update({ [key]: event.target.checked })}
            />
            {label}
          </label>
        ))}
      </div>

      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={pending || !canSubmit}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {pending
            ? t('common.saving')
            : t('tests.save', { defaultValue: 'Save test' })}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          {t('common.cancel')}
        </button>
      </div>
    </form>
  );
}

// ── Test card ────────────────────────────────────────────────────────

function statusBadge(status: Assessment['status']): string {
  if (status === 'published') return 'bg-emerald-100 text-emerald-800';
  if (status === 'closed') return 'bg-red-100 text-red-800';
  return 'bg-neutral-200 text-neutral-700';
}

function TestCard({
  test,
  offeringId,
  isStaff,
  onSettingsSaved,
  busy,
  onEdit,
  onPublish,
  onClose,
  onReopen,
  onDelete,
  onStructure,
  onResults,
  onPreview,
  onTake,
}: {
  test: Assessment;
  offeringId: number;
  isStaff: boolean;
  onSettingsSaved: () => void;
  busy: boolean;
  onEdit: () => void;
  onPublish: () => void;
  onClose: () => void;
  onReopen: () => void;
  onDelete: () => void;
  onStructure: () => void;
  onResults: () => void;
  onPreview: () => void;
  onTake: (attemptId: number | null) => void;
}) {
  const { t } = useTranslation();
  const [panel, setPanel] = useState<
    'peer' | 'accommodations' | 'analysis' | null
  >(null);
  const togglePanel = (next: 'peer' | 'accommodations' | 'analysis') =>
    setPanel((current) => (current === next ? null : next));
  const deadlinePassed =
    !!test.deadline && new Date(test.deadline).getTime() < Date.now();

  return (
    <article className="rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-neutral-900">{test.title}</h3>
          {test.description ? (
            <p className="mt-1 whitespace-pre-wrap text-xs text-neutral-600">
              {test.description}
            </p>
          ) : null}
          {test.instructions ? (
            <p className="mt-1 whitespace-pre-wrap rounded bg-neutral-50 p-2 text-xs text-neutral-600">
              {test.instructions}
            </p>
          ) : null}
          <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-neutral-500">
            {isStaff ? (
              <span className={`rounded px-1.5 py-0.5 ${statusBadge(test.status)}`}>
                {test.status}
              </span>
            ) : null}
            <span>
              {test.time_limit_minutes === null
                ? t('tests.noTimeLimit', { defaultValue: 'No time limit' })
                : t('tests.minutes', {
                    count: test.time_limit_minutes,
                    defaultValue: '{{count}} minutes',
                  })}
            </span>
            <span>
              {test.max_attempts === 0
                ? t('tests.unlimitedAttempts', {
                    defaultValue: 'Unlimited attempts',
                  })
                : t('tests.attemptsAllowed', {
                    count: test.max_attempts,
                    defaultValue: '{{count}} attempt(s) allowed',
                  })}
            </span>
            {test.cooldown_minutes > 0 ? (
              <span>
                {t('tests.cooldown', {
                  count: test.cooldown_minutes,
                  defaultValue: '{{count}} min cooldown',
                })}
              </span>
            ) : null}
            <span>
              {t('tests.passingScore', {
                pct: trimNum(test.passing_score_pct),
                defaultValue: 'Pass mark {{pct}}%',
              })}
            </span>
            {Number(test.total_points) > 0 ? (
              <span>
                {t('tests.totalPoints', {
                  points: trimNum(test.total_points),
                  defaultValue: '{{points}} point(s)',
                })}
              </span>
            ) : null}
            {test.requires_access_code ? (
              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
                {t('tests.accessCodeRequired', {
                  defaultValue: 'Access code required',
                })}
              </span>
            ) : null}
            {test.deadline ? (
              <span className={deadlinePassed ? 'font-medium text-danger-700' : undefined}>
                {t('tests.deadline', {
                  date: formatDate(test.deadline),
                  defaultValue: 'Deadline {{date}}',
                })}
              </span>
            ) : null}
          </p>
        </div>

        {isStaff ? (
          <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-2">
            <button
              type="button"
              onClick={onStructure}
              className="rounded bg-primary-700 px-2 py-1 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('tests.structure', { defaultValue: 'Structure' })}
            </button>
            <button
              type="button"
              onClick={onResults}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('tests.results', { defaultValue: 'Results' })}
            </button>
            <button
              type="button"
              onClick={() => togglePanel('peer')}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('tests.peerReview', { defaultValue: 'Peer review' })}
            </button>
            <button
              type="button"
              onClick={() => togglePanel('accommodations')}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('tests.accommodations', { defaultValue: 'Accommodations' })}
            </button>
            <button
              type="button"
              onClick={() => togglePanel('analysis')}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('tests.questionAnalysis', {
                defaultValue: 'Question analysis',
              })}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onPreview}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
            >
              {t('tests.previewAsStudent', {
                defaultValue: 'Preview as student',
              })}
            </button>
            <button
              type="button"
              onClick={onEdit}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('common.edit', { defaultValue: 'Edit' })}
            </button>
            {test.status === 'draft' ? (
              <button
                type="button"
                disabled={busy}
                onClick={onPublish}
                className="rounded bg-success-600 px-2 py-1 text-xs font-medium text-white hover:bg-success-700 disabled:opacity-50"
              >
                {t('tests.publish', { defaultValue: 'Publish' })}
              </button>
            ) : null}
            {test.status === 'published' ? (
              <button
                type="button"
                disabled={busy}
                onClick={onClose}
                className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
              >
                {t('tests.close', { defaultValue: 'Close' })}
              </button>
            ) : null}
            {test.status !== 'draft' ? (
              <button
                type="button"
                disabled={busy}
                onClick={onReopen}
                className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
              >
                {t('tests.backToDraft', { defaultValue: 'Back to draft' })}
              </button>
            ) : null}
            <button
              type="button"
              disabled={busy}
              onClick={onDelete}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-danger-700 hover:bg-red-50 disabled:opacity-50"
            >
              {t('common.delete', { defaultValue: 'Delete' })}
            </button>
          </div>
        ) : null}
      </header>

      {!isStaff ? <StudentPanel test={test} onTake={onTake} /> : null}
      {isStaff && panel === 'peer' ? (
        <PeerReviewPanel
          assessmentId={test.id}
          isStaff
          peerReviewEnabled={!!test.peer_review_enabled}
          peerReviewCount={test.peer_review_count ?? 1}
          onSettingsSaved={onSettingsSaved}
        />
      ) : null}
      {isStaff && panel === 'accommodations' ? (
        <AccommodationsPanel
          assessmentId={test.id}
          offeringId={offeringId}
          isStaff
        />
      ) : null}
      {isStaff && panel === 'analysis' ? (
        <QuestionAnalysisPanel assessmentId={test.id} />
      ) : null}
      {!isStaff && test.peer_review_enabled ? (
        <PeerReviewPanel
          assessmentId={test.id}
          isStaff={false}
          peerReviewEnabled
          peerReviewCount={test.peer_review_count ?? 1}
        />
      ) : null}
      {!isStaff ? (
        <AccommodationsPanel
          assessmentId={test.id}
          offeringId={offeringId}
          isStaff={false}
        />
      ) : null}
      {test.class_conversations_enabled ? (
        <ClassConversationPanel assessmentId={test.id} isStaff={isStaff} />
      ) : null}
    </article>
  );
}

// ── Student entry points ─────────────────────────────────────────────

function StudentPanel({
  test,
  onTake,
}: {
  test: Assessment;
  onTake: (attemptId: number | null) => void;
}) {
  const { t } = useTranslation();
  const [reviewAttempt, setReviewAttempt] = useState<AssessmentAttempt | null>(null);

  // The backend scopes students to their own attempts.
  const attemptsQuery = useQuery({
    queryKey: ['test-my-attempts', test.id],
    queryFn: async () =>
      unpackList(
        (
          await attemptsApi.list({
            assessment_id: String(test.id),
            page_size: '100',
          })
        ).data,
      ).filter((attempt) => !attempt.is_preview),
  });
  const attempts = attemptsQuery.data ?? [];
  const inProgress = attempts.find((attempt) => attempt.status === 'in_progress');
  const finished = attempts.filter(
    (attempt) =>
      attempt.status === 'submitted' || attempt.status === 'timed_out',
  );
  const attemptsUsed = finished.length;
  const exhausted =
    test.max_attempts > 0 && attemptsUsed >= test.max_attempts && !inProgress;
  const deadlinePassed =
    !!test.deadline && new Date(test.deadline).getTime() < Date.now();
  const best = finished.reduce<number | null>((acc, attempt) => {
    const pct = attempt.percentage === null ? null : Number(attempt.percentage);
    if (pct === null || Number.isNaN(pct)) return acc;
    return acc === null ? pct : Math.max(acc, pct);
  }, null);

  if (attemptsQuery.isLoading) {
    return (
      <p className="mt-3 text-xs text-neutral-500">
        {t('tests.loadingAttempts', { defaultValue: 'Loading attempts…' })}
      </p>
    );
  }
  if (attemptsQuery.isError) {
    return <p className="mt-3 text-xs text-danger-700">{t('common.error')}</p>;
  }

  return (
    <div className="mt-3 space-y-3">
      <p className="flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded bg-neutral-200 px-1.5 py-0.5 font-medium text-neutral-700">
          {test.max_attempts === 0
            ? t('tests.attemptsUsedUnlimited', {
                used: attemptsUsed,
                defaultValue: '{{used}} attempt(s) used',
              })
            : t('tests.attemptsUsed', {
                used: attemptsUsed,
                max: test.max_attempts,
                defaultValue: '{{used}} of {{max}} attempt(s) used',
              })}
        </span>
        {best !== null ? (
          <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-800">
            {t('tests.bestScore', {
              pct: trimNum(best),
              defaultValue: 'Best score {{pct}}%',
            })}
          </span>
        ) : null}
        {inProgress ? (
          <span className="rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-800">
            {t('tests.attemptInProgress', {
              count: inProgress.attempt_number,
              defaultValue: 'Attempt {{count}} in progress',
            })}
          </span>
        ) : null}
      </p>

      <div className="flex flex-wrap items-center gap-2">
        {inProgress ? (
          <button
            type="button"
            onClick={() => onTake(inProgress.id)}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
          >
            {t('tests.resumeAttempt', { defaultValue: 'Resume attempt' })}
          </button>
        ) : exhausted ? (
          <p className="text-xs text-neutral-600">
            {t('tests.attemptsExhausted', {
              defaultValue: 'You have used all of your attempts for this test.',
            })}
          </p>
        ) : deadlinePassed ? (
          <p className="text-xs text-neutral-600">
            {t('tests.deadlinePassed', {
              defaultValue: 'The deadline for this test has passed.',
            })}
          </p>
        ) : (
          <button
            type="button"
            onClick={() => onTake(null)}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
          >
            {attemptsUsed > 0
              ? t('tests.startNewAttempt', { defaultValue: 'Start new attempt' })
              : t('tests.startAttempt', { defaultValue: 'Start test' })}
          </button>
        )}
      </div>

      {finished.length > 0 ? (
        <div>
          <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
            {t('tests.attemptHistory', { defaultValue: 'Attempt history' })}
          </p>
          <ul className="mt-1 space-y-1">
            {finished.map((attempt) => (
              <li
                key={attempt.id}
                className="flex flex-wrap items-center gap-2 text-xs text-neutral-600"
              >
                <span>
                  {t('tests.attempt', {
                    count: attempt.attempt_number,
                    defaultValue: 'Attempt {{count}}',
                  })}
                </span>
                <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px]">
                  {attempt.status}
                </span>
                {attempt.percentage !== null ? (
                  <span>
                    {trimNum(attempt.total_score)} · {trimNum(attempt.percentage)}%
                  </span>
                ) : (
                  <span>
                    {t('tests.pendingManual', {
                      defaultValue: 'Awaiting manual grading',
                    })}
                  </span>
                )}
                {attempt.passed !== null ? (
                  <span
                    className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${
                      attempt.passed
                        ? 'bg-emerald-100 text-emerald-800'
                        : 'bg-red-100 text-red-800'
                    }`}
                  >
                    {attempt.passed
                      ? t('tests.pass', { defaultValue: 'Pass' })
                      : t('tests.fail', { defaultValue: 'Fail' })}
                  </span>
                ) : null}
                {attempt.submitted_at ? (
                  <span>{formatDate(attempt.submitted_at)}</span>
                ) : null}
                {test.show_results_after ? (
                  <button
                    type="button"
                    onClick={() => setReviewAttempt(attempt)}
                    className="rounded border border-neutral-300 px-2 py-0.5 text-xs text-neutral-700 hover:bg-neutral-100"
                  >
                    {t('tests.viewResult', { defaultValue: 'View result' })}
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {reviewAttempt ? (
        <Modal
          open
          wide
          onClose={() => setReviewAttempt(null)}
          title={t('tests.resultTitle', {
            title: test.title,
            count: reviewAttempt.attempt_number,
            defaultValue: '{{title}} — attempt {{count}}',
          })}
        >
          <AttemptReviewPanel attemptId={reviewAttempt.id} />
        </Modal>
      ) : null}
    </div>
  );
}
