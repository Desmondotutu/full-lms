import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  assignmentsApi,
  type Assignment,
  type AssignmentGrade,
  type AssignmentSubmission,
  type SubmitResult,
} from '@/api/assignments';
import { unpackList } from '@/api/pagination';
import { useToast } from '@/hooks/useToast';
import AssignmentGrading from './AssignmentGrading';
import RubricBuilder from './RubricBuilder';
import ReceiptsPanel from './ReceiptsPanel';
import { ClassConversationPanel } from './ClassConversationPanel';

/**
 * The Assignments tab (Moodle mod/assign).
 *
 * Staff create/edit/publish assignments, attach a rubric and open the
 * grading screen; students see their submission state, submit text and/or
 * files, and get a confirmation receipt. Grading, rubric building and the
 * receipts list are sibling components mounted by contract; this tab owns
 * the list, the staff form and the student submission panel.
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

function isNotFound(error: unknown): boolean {
  return (error as { response?: { status?: number } })?.response?.status === 404;
}

function formatDate(value: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

/** ISO timestamp -> value for <input type="datetime-local"> (local time). */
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

function trimGrade(value: string | null): string {
  if (value === null) return '—';
  const number = Number(value);
  return Number.isNaN(number) ? value : String(number);
}

export function AssignmentsTab({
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
  const [editing, setEditing] = useState<Assignment | null>(null);
  const [grading, setGrading] = useState<Assignment | null>(null);
  const [rubricFor, setRubricFor] = useState<Assignment | null>(null);
  // Rubric titles saved through RubricBuilder, shown until the list payload
  // carries the attached rubric itself.
  const [rubricTitles, setRubricTitles] = useState<Record<number, { id: number; title: string }>>({});

  const listKey = ['assignments', courseId, offeringId];
  const listQuery = useQuery({
    queryKey: listKey,
    queryFn: async () =>
      unpackList((await assignmentsApi.list(offeringId)).data) as Assignment[],
    enabled: !!offeringId,
  });
  const assignments = listQuery.data ?? [];
  const invalidate = () => queryClient.invalidateQueries({ queryKey: listKey });

  const createAssignment = useMutation({
    mutationFn: (values: AssignmentFormValues) =>
      assignmentsApi.create({ offering: offeringId, ...toDraft(values) }),
    onSuccess: () => {
      setShowNew(false);
      invalidate();
      toast(t('assignments.created', { defaultValue: 'Assignment created.' }), 'success');
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(error, t('assignments.createFailed', { defaultValue: 'Could not create the assignment.' })),
        'error',
      ),
  });

  const updateAssignment = useMutation({
    mutationFn: ({ id, values }: { id: number; values: AssignmentFormValues }) =>
      assignmentsApi.update(id, toDraft(values)),
    onSuccess: () => {
      setEditing(null);
      invalidate();
      toast(t('assignments.saved', { defaultValue: 'Assignment saved.' }), 'success');
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(error, t('assignments.saveFailed', { defaultValue: 'Could not save the assignment.' })),
        'error',
      ),
  });

  const togglePublish = useMutation({
    mutationFn: (assignment: Assignment) =>
      assignmentsApi.update(assignment.id, { is_published: !assignment.is_published }),
    onSuccess: invalidate,
    onError: (error: unknown) => toast(errorDetail(error, t('common.error')), 'error'),
  });

  if (!offeringId) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <p className="text-sm text-neutral-600">
          {t('assignments.noOffering', {
            defaultValue: 'This course has no offering to show assignments for.',
          })}
        </p>
      </div>
    );
  }

  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-neutral-900">
          {t('assignments.title', { defaultValue: 'Assignments' })}
        </h2>
        {isStaff ? (
          <button
            type="button"
            onClick={() => {
              setEditing(null);
              setShowNew((open) => !open);
            }}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
          >
            {t('assignments.newAssignment', { defaultValue: 'New assignment' })}
          </button>
        ) : null}
      </header>

      {isStaff && showNew ? (
        <AssignmentForm
          heading={t('assignments.newAssignment', { defaultValue: 'New assignment' })}
          pending={createAssignment.isPending}
          onCancel={() => setShowNew(false)}
          onSubmit={(values) => createAssignment.mutate(values)}
        />
      ) : null}

      {listQuery.isLoading ? (
        <p className="text-sm text-neutral-500">
          {t('assignments.loading', { defaultValue: 'Loading assignments…' })}
        </p>
      ) : listQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error')}</p>
      ) : assignments.length === 0 ? (
        <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
          <h3 className="text-sm font-semibold text-neutral-800">
            {t('assignments.emptyTitle', { defaultValue: 'No assignments yet' })}
          </h3>
          <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
            {isStaff
              ? t('assignments.emptyStaffBody', {
                  defaultValue: 'Create an assignment for your class to submit work against.',
                })
              : t('assignments.emptyStudentBody', {
                  defaultValue: 'No assignments are open for this section.',
                })}
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {assignments.map((assignment) =>
            editing?.id === assignment.id ? (
              <AssignmentForm
                key={assignment.id}
                heading={t('assignments.editAssignment', { defaultValue: 'Edit assignment' })}
                initial={formValuesFrom(assignment)}
                pending={updateAssignment.isPending}
                onCancel={() => setEditing(null)}
                onSubmit={(values) =>
                  updateAssignment.mutate({ id: assignment.id, values })
                }
              />
            ) : (
              <AssignmentCard
                key={assignment.id}
                assignment={assignment}
                isStaff={isStaff}
                rubricTitle={
                  rubricTitles[assignment.id]?.title ?? assignment.rubric?.title ?? null
                }
                onEdit={() => {
                  setShowNew(false);
                  setEditing(assignment);
                }}
                onTogglePublish={() => togglePublish.mutate(assignment)}
                onRubric={() => setRubricFor(assignment)}
                onGrade={() => setGrading(assignment)}
              />
            ),
          )}
        </div>
      )}

      {isStaff && grading ? (
        <AssignmentGrading
          assignment={grading}
          onClose={() => {
            setGrading(null);
            invalidate();
          }}
        />
      ) : null}

      {isStaff && rubricFor ? (
        <RubricBuilder
          rubricId={rubricTitles[rubricFor.id]?.id ?? rubricFor.rubric?.id ?? rubricFor.rubric_id ?? null}
          assignmentId={rubricFor.id}
          onSaved={(rubric: { id: number; title: string }) => {
            setRubricTitles((current) => ({ ...current, [rubricFor.id]: rubric }));
            setRubricFor(null);
            invalidate();
            toast(t('assignments.rubricSaved', { defaultValue: 'Rubric saved.' }), 'success');
          }}
          onCancel={() => setRubricFor(null)}
        />
      ) : null}

      <ReceiptsPanel offeringId={offeringId} isStaff={isStaff} />
    </section>
  );
}

// ── Staff create/edit form ───────────────────────────────────────────

interface AssignmentFormValues {
  title: string;
  intro: string;
  dueAt: string;
  cutoffAt: string;
  maxGrade: string;
  passGrade: string;
  maxAttempts: string;
  blindMarking: boolean;
  originalityCheck: boolean;
  classConversations: boolean;
  isPublished: boolean;
}

const BLANK_FORM: AssignmentFormValues = {
  title: '',
  intro: '',
  dueAt: '',
  cutoffAt: '',
  maxGrade: '100',
  passGrade: '70', // TOE default pass mark (backend DEFAULT_PASS_MARK)
  maxAttempts: '1',
  blindMarking: false,
  originalityCheck: false,
  classConversations: false,
  isPublished: true,
};

function formValuesFrom(assignment: Assignment): AssignmentFormValues {
  return {
    title: assignment.title,
    intro: assignment.intro ?? '',
    dueAt: toLocalInput(assignment.due_at),
    cutoffAt: toLocalInput(assignment.cutoff_at),
    maxGrade: trimGrade(assignment.max_grade),
    passGrade: trimGrade(assignment.pass_grade),
    maxAttempts: String(assignment.max_attempts),
    blindMarking: assignment.blind_marking,
    originalityCheck: !!assignment.originality_check_enabled,
    classConversations: !!assignment.class_conversations_enabled,
    isPublished: assignment.is_published,
  };
}

function toDraft(values: AssignmentFormValues) {
  return {
    title: values.title.trim(),
    intro: values.intro.trim(),
    is_published: values.isPublished,
    due_at: values.dueAt ? new Date(values.dueAt).toISOString() : null,
    cutoff_at: values.cutoffAt ? new Date(values.cutoffAt).toISOString() : null,
    max_grade: values.maxGrade,
    pass_grade: values.passGrade,
    max_attempts: Number(values.maxAttempts),
    blind_marking: values.blindMarking,
    originality_check_enabled: values.originalityCheck,
    class_conversations_enabled: values.classConversations,
  };
}

function AssignmentForm({
  heading,
  initial,
  pending,
  onCancel,
  onSubmit,
}: {
  heading: string;
  initial?: AssignmentFormValues;
  pending: boolean;
  onCancel: () => void;
  onSubmit: (values: AssignmentFormValues) => void;
}) {
  const { t } = useTranslation();
  const [form, setForm] = useState<AssignmentFormValues>(initial ?? BLANK_FORM);
  const update = (patch: Partial<AssignmentFormValues>) =>
    setForm((current) => ({ ...current, ...patch }));

  const maxGrade = Number(form.maxGrade);
  const passGrade = Number(form.passGrade);
  const maxAttempts = Number(form.maxAttempts);
  const datesOutOfOrder =
    !!form.dueAt && !!form.cutoffAt && new Date(form.cutoffAt) < new Date(form.dueAt);
  const canSubmit =
    form.title.trim().length > 0 &&
    maxGrade > 0 &&
    passGrade >= 0 &&
    passGrade <= maxGrade &&
    Number.isInteger(maxAttempts) &&
    maxAttempts >= 0 &&
    !datesOutOfOrder;

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!canSubmit) return;
        onSubmit(form);
      }}
    >
      <h3 className="text-sm font-semibold text-neutral-800">{heading}</h3>
      <label className="block text-xs text-neutral-600">
        {t('assignments.titleLabel', { defaultValue: 'Title' })}
        <input
          value={form.title}
          onChange={(event) => update({ title: event.target.value })}
          required
          maxLength={255}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <label className="block text-xs text-neutral-600">
        {t('assignments.introLabel', { defaultValue: 'Instructions' })}
        <textarea
          value={form.intro}
          onChange={(event) => update({ intro: event.target.value })}
          rows={3}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label className="block text-xs text-neutral-600">
          {t('assignments.dueAtLabel', { defaultValue: 'Due date' })}
          <input
            type="datetime-local"
            value={form.dueAt}
            onChange={(event) => update({ dueAt: event.target.value })}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('assignments.cutoffAtLabel', { defaultValue: 'Cut-off date' })}
          <input
            type="datetime-local"
            value={form.cutoffAt}
            onChange={(event) => update({ cutoffAt: event.target.value })}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('assignments.maxGradeLabel', { defaultValue: 'Maximum grade' })}
          <input
            type="number"
            min="0"
            step="any"
            value={form.maxGrade}
            onChange={(event) => update({ maxGrade: event.target.value })}
            required
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('assignments.passGradeLabel', { defaultValue: 'Pass grade' })}
          <input
            type="number"
            min="0"
            step="any"
            value={form.passGrade}
            onChange={(event) => update({ passGrade: event.target.value })}
            required
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('assignments.maxAttemptsLabel', {
            defaultValue: 'Maximum attempts (0 = unlimited)',
          })}
          <input
            type="number"
            min="0"
            step="1"
            value={form.maxAttempts}
            onChange={(event) => update({ maxAttempts: event.target.value })}
            required
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
      </div>

      {datesOutOfOrder ? (
        <p className="text-xs text-danger-700">
          {t('assignments.cutoffBeforeDue', {
            defaultValue: 'Cut-off cannot be before the due date.',
          })}
        </p>
      ) : null}

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label className="flex items-center gap-2 text-xs text-neutral-700">
          <input
            type="checkbox"
            checked={form.blindMarking}
            disabled={form.classConversations}
            onChange={(event) => update({ blindMarking: event.target.checked })}
          />
          {t('assignments.blindMarkingLabel', { defaultValue: 'Blind marking' })}
        </label>
        <label className="flex items-center gap-2 text-xs text-neutral-700">
          <input
            type="checkbox"
            checked={form.classConversations}
            disabled={form.blindMarking}
            onChange={(event) =>
              update({ classConversations: event.target.checked })
            }
          />
          {t('assignments.classConversationsLabel', {
            defaultValue: 'Class conversations',
          })}
        </label>
        <label className="flex items-center gap-2 text-xs text-neutral-700">
          <input
            type="checkbox"
            checked={form.originalityCheck}
            onChange={(event) => update({ originalityCheck: event.target.checked })}
          />
          {t('assignments.originalityCheckLabel', {
            defaultValue: 'Originality check on submit',
          })}
        </label>
        <label className="flex items-center gap-2 text-xs text-neutral-700">
          <input
            type="checkbox"
            checked={form.isPublished}
            onChange={(event) => update({ isPublished: event.target.checked })}
          />
          {t('assignments.publishedLabel', { defaultValue: 'Published' })}
        </label>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={pending || !canSubmit}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {pending
            ? t('common.saving')
            : t('assignments.save', { defaultValue: 'Save assignment' })}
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

// ── Assignment card ──────────────────────────────────────────────────

function AssignmentCard({
  assignment,
  isStaff,
  rubricTitle,
  onEdit,
  onTogglePublish,
  onRubric,
  onGrade,
}: {
  assignment: Assignment;
  isStaff: boolean;
  rubricTitle: string | null;
  onEdit: () => void;
  onTogglePublish: () => void;
  onRubric: () => void;
  onGrade: () => void;
}) {
  const { t } = useTranslation();
  const overdue =
    !!assignment.due_at && new Date(assignment.due_at).getTime() < Date.now();

  return (
    <article className="rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-neutral-900">{assignment.title}</h3>
          {assignment.intro ? (
            <p className="mt-1 whitespace-pre-wrap text-xs text-neutral-600">
              {assignment.intro}
            </p>
          ) : null}
          <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-neutral-500">
            {isStaff ? (
              <span
                className={`rounded px-1.5 py-0.5 ${
                  assignment.is_published
                    ? 'bg-emerald-100 text-emerald-800'
                    : 'bg-neutral-200 text-neutral-700'
                }`}
              >
                {assignment.is_published
                  ? t('assignments.published', { defaultValue: 'Published' })
                  : t('assignments.draft', { defaultValue: 'Draft' })}
              </span>
            ) : null}
            {assignment.due_at ? (
              <span className={overdue ? 'font-medium text-danger-700' : undefined}>
                {t('assignments.dueAt', {
                  date: formatDate(assignment.due_at),
                  defaultValue: 'Due {{date}}',
                })}
              </span>
            ) : (
              <span>{t('assignments.noDueDate', { defaultValue: 'No due date' })}</span>
            )}
            {assignment.cutoff_at ? (
              <span>
                {t('assignments.cutoffAt', {
                  date: formatDate(assignment.cutoff_at),
                  defaultValue: 'Cut-off {{date}}',
                })}
              </span>
            ) : null}
            <span>
              {t('assignments.maxGrade', {
                grade: trimGrade(assignment.max_grade),
                defaultValue: 'Out of {{grade}}',
              })}
            </span>
            {assignment.max_attempts > 0 ? (
              <span>
                {t('assignments.attemptsAllowed', {
                  count: assignment.max_attempts,
                  defaultValue: '{{count}} attempt(s) allowed',
                })}
              </span>
            ) : null}
            {assignment.blind_marking ? (
              <span>{t('assignments.blindMarking', { defaultValue: 'Blind marking' })}</span>
            ) : null}
            {rubricTitle ? (
              <span>
                {t('assignments.rubric', {
                  title: rubricTitle,
                  defaultValue: 'Rubric: {{title}}',
                })}
              </span>
            ) : null}
          </p>
        </div>
        {isStaff ? (
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onGrade}
              className="rounded bg-primary-700 px-2 py-1 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('assignments.gradeSubmissions', { defaultValue: 'Grade submissions' })}
            </button>
            <button
              type="button"
              onClick={onRubric}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {rubricTitle
                ? t('assignments.editRubric', { defaultValue: 'Edit rubric' })
                : t('assignments.attachRubric', { defaultValue: 'Attach rubric' })}
            </button>
            <button
              type="button"
              onClick={onEdit}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('common.edit', { defaultValue: 'Edit' })}
            </button>
            <button
              type="button"
              onClick={onTogglePublish}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {assignment.is_published
                ? t('assignments.unpublish', { defaultValue: 'Unpublish' })
                : t('assignments.publish', { defaultValue: 'Publish' })}
            </button>
          </div>
        ) : null}
      </header>

      {!isStaff ? <StudentPanel assignment={assignment} /> : null}
      {assignment.class_conversations_enabled ? (
        <ClassConversationPanel assignmentId={assignment.id} isStaff={isStaff} />
      ) : null}
    </article>
  );
}

// ── Student submission panel ─────────────────────────────────────────

function StudentPanel({ assignment }: { assignment: Assignment }) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [confirmation, setConfirmation] = useState<SubmitResult | null>(null);

  const submissionKey = ['assignment-my-submission', assignment.id];
  const submissionQuery = useQuery({
    queryKey: submissionKey,
    queryFn: async (): Promise<AssignmentSubmission | null> => {
      try {
        return (await assignmentsApi.mySubmission(assignment.id)).data;
      } catch (error) {
        if (isNotFound(error)) return null;
        throw error;
      }
    },
  });
  const gradeQuery = useQuery({
    queryKey: ['assignment-my-grade', assignment.id],
    queryFn: async (): Promise<AssignmentGrade | null> => {
      try {
        return (await assignmentsApi.myGrade(assignment.id)).data;
      } catch (error) {
        if (isNotFound(error)) return null;
        throw error;
      }
    },
  });
  const historyQuery = useQuery({
    queryKey: ['assignment-my-submissions', assignment.id],
    queryFn: async () =>
      unpackList((await assignmentsApi.mySubmissions(assignment.id)).data) as AssignmentSubmission[],
  });

  const submission = submissionQuery.data ?? null;
  const grade = gradeQuery.data ?? null;
  const history = historyQuery.data ?? (submission ? [submission] : []);
  const submitted = submission?.status === 'submitted';
  const attemptsUsed = history.filter((row) => row.status === 'submitted').length;
  const cutoffPassed =
    !!assignment.cutoff_at && new Date(assignment.cutoff_at).getTime() < Date.now();
  const attemptsExhausted =
    assignment.max_attempts > 0 && attemptsUsed >= assignment.max_attempts && !submitted;

  const submit = useMutation({
    mutationFn: (payload: { text: string; files: File[]; statementAck: boolean }) =>
      assignmentsApi.submit(assignment.id, payload),
    onSuccess: (result) => {
      setConfirmation(result);
      queryClient.invalidateQueries({ queryKey: submissionKey });
      queryClient.invalidateQueries({ queryKey: ['assignment-my-submissions', assignment.id] });
      queryClient.invalidateQueries({ queryKey: ['assignment-my-grade', assignment.id] });
      queryClient.invalidateQueries({ queryKey: ['receipts'] });
      toast(t('assignments.submitted', { defaultValue: 'Submission received.' }), 'success');
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(error, t('assignments.submitFailed', { defaultValue: 'Could not submit your work.' })),
        'error',
      ),
  });

  if (submissionQuery.isLoading || gradeQuery.isLoading) {
    return (
      <p className="mt-3 text-xs text-neutral-500">
        {t('assignments.loadingSubmission', { defaultValue: 'Loading your submission…' })}
      </p>
    );
  }
  if (submissionQuery.isError || gradeQuery.isError) {
    return <p className="mt-3 text-xs text-danger-700">{t('common.error')}</p>;
  }

  return (
    <div className="mt-3 space-y-3">
      <p className="flex flex-wrap items-center gap-2 text-xs">
        {grade && grade.final_grade !== null ? (
          <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-800">
            {t('assignments.gradedScore', {
              score: trimGrade(grade.final_grade),
              max: trimGrade(assignment.max_grade),
              defaultValue: 'Graded: {{score}} / {{max}}',
            })}
          </span>
        ) : submitted ? (
          <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-medium text-emerald-800">
            {t('assignments.submittedAttempt', {
              count: submission.attempt_number,
              defaultValue: 'Submitted (attempt {{count}})',
            })}
            {submission.is_late
              ? ` · ${t('assignments.late', { defaultValue: 'Late' })}`
              : ''}
          </span>
        ) : submission ? (
          <span className="rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-800">
            {submission.status === 'reopened'
              ? t('assignments.reopened', { defaultValue: 'Reopened — submit again' })
              : t('assignments.draftSaved', { defaultValue: 'Draft in progress' })}
          </span>
        ) : (
          <span className="rounded bg-neutral-200 px-1.5 py-0.5 font-medium text-neutral-700">
            {t('assignments.notSubmitted', { defaultValue: 'Not submitted' })}
          </span>
        )}
        {submission?.submitted_at ? (
          <span className="text-neutral-500">
            {t('assignments.submittedAt', {
              date: formatDate(submission.submitted_at),
              defaultValue: 'Submitted {{date}}',
            })}
          </span>
        ) : null}
      </p>

      {grade?.feedback_comment ? (
        <div className="rounded border border-neutral-200 bg-neutral-50 p-2">
          <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
            {t('assignments.feedback', { defaultValue: 'Feedback' })}
          </p>
          <p className="mt-1 whitespace-pre-wrap text-xs text-neutral-700">
            {grade.feedback_comment}
          </p>
          {grade.feedback_attachments.length > 0 ? (
            <AttachmentList attachments={grade.feedback_attachments} />
          ) : null}
        </div>
      ) : null}

      {confirmation ? (
        <Confirmation result={confirmation} />
      ) : submitted && submission.receipt ? (
        <Confirmation result={{ submission, receipt: submission.receipt }} />
      ) : null}

      {submitted ? (
        <div className="space-y-2">
          {submission.text_content ? (
            <p className="whitespace-pre-wrap rounded border border-neutral-200 bg-neutral-50 p-2 text-xs text-neutral-700">
              {submission.text_content}
            </p>
          ) : null}
          {submission.attachments.length > 0 ? (
            <AttachmentList attachments={submission.attachments} />
          ) : null}
        </div>
      ) : cutoffPassed ? (
        <p className="text-xs text-neutral-600">
          {t('assignments.cutoffPassed', {
            defaultValue: 'The cut-off date has passed; submissions are closed.',
          })}
        </p>
      ) : attemptsExhausted ? (
        <p className="text-xs text-neutral-600">
          {t('assignments.attemptsExhausted', {
            defaultValue: 'You have used all of your submission attempts.',
          })}
        </p>
      ) : (
        <SubmitForm
          key={submission?.id ?? 'new'}
          assignment={assignment}
          initialText={submission?.text_content ?? ''}
          existingAttachments={submission?.attachments ?? []}
          pending={submit.isPending}
          onSubmit={(payload) => submit.mutate(payload)}
        />
      )}

      {history.length > 0 ? (
        <div>
          <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
            {t('assignments.attemptHistory', { defaultValue: 'Attempt history' })}
          </p>
          <ul className="mt-1 space-y-1">
            {history.map((row) => (
              <li
                key={row.id}
                className="flex flex-wrap items-center gap-2 text-xs text-neutral-600"
              >
                <span>
                  {t('assignments.attempt', {
                    count: row.attempt_number,
                    defaultValue: 'Attempt {{count}}',
                  })}
                </span>
                <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px]">
                  {row.status}
                </span>
                {row.submitted_at ? <span>{formatDate(row.submitted_at)}</span> : null}
                {row.is_late ? (
                  <span className="text-danger-700">
                    {t('assignments.late', { defaultValue: 'Late' })}
                  </span>
                ) : null}
                {row.attachments.length > 0 ? (
                  <span>
                    {t('assignments.fileCount', {
                      count: row.attachments.length,
                      defaultValue: '{{count}} file(s)',
                    })}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

function AttachmentList({
  attachments,
}: {
  attachments: AssignmentSubmission['attachments'];
}) {
  return (
    <ul className="mt-1 space-y-1">
      {attachments.map((file) => (
        <li key={file.id} className="text-xs">
          <a
            href={file.download_url}
            className="text-primary-700 hover:underline"
            download={file.filename}
          >
            {file.filename}
          </a>
          <span className="ml-1 text-neutral-500">
            ({Math.max(1, Math.round(file.size / 1024))} KB)
          </span>
        </li>
      ))}
    </ul>
  );
}

function Confirmation({ result }: { result: SubmitResult }) {
  const { t } = useTranslation();
  const { submission, receipt } = result;
  return (
    <div
      role="status"
      className="rounded border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900"
    >
      <p className="font-semibold">
        {t('assignments.confirmationTitle', { defaultValue: 'Submission confirmed' })}
      </p>
      {receipt ? (
        <>
          <p className="mt-1">
            {t('assignments.confirmationNumber', {
              number: receipt.receipt_id,
              defaultValue: 'Confirmation number: {{number}}',
            })}
          </p>
          <p>
            {t('assignments.submittedAt', {
              date: formatDate(receipt.submitted_at),
              defaultValue: 'Submitted {{date}}',
            })}
          </p>
          <a
            href={`/api/receipts/${receipt.id}/pdf/`}
            className="mt-1 inline-block font-medium text-primary-700 hover:underline"
            download
          >
            {t('assignments.downloadReceipt', { defaultValue: 'Download receipt (PDF)' })}
          </a>
        </>
      ) : (
        <p className="mt-1">
          {submission.submitted_at
            ? t('assignments.submittedAt', {
                date: formatDate(submission.submitted_at),
                defaultValue: 'Submitted {{date}}',
              })
            : t('assignments.confirmationPending', {
                defaultValue: 'Your work was received; the receipt will appear under Receipts.',
              })}
        </p>
      )}
    </div>
  );
}

function SubmitForm({
  assignment,
  initialText,
  existingAttachments,
  pending,
  onSubmit,
}: {
  assignment: Assignment;
  initialText: string;
  existingAttachments: AssignmentSubmission['attachments'];
  pending: boolean;
  onSubmit: (payload: { text: string; files: File[]; statementAck: boolean }) => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState(initialText);
  const [files, setFiles] = useState<File[]>([]);
  const [statementAck, setStatementAck] = useState(false);

  const statementRequired = assignment.submission_statement_enabled === true;
  const canSubmit =
    (text.trim().length > 0 || files.length > 0 || existingAttachments.length > 0) &&
    (!statementRequired || statementAck);

  return (
    <form
      className="space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (!canSubmit) return;
        onSubmit({ text: text.trim(), files, statementAck });
      }}
    >
      <label className="block text-xs text-neutral-600">
        {t('assignments.submissionTextLabel', { defaultValue: 'Your submission' })}
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={4}
          placeholder={t('assignments.submissionTextPlaceholder', {
            defaultValue: 'Write your answer, or attach files below…',
          })}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>

      {existingAttachments.length > 0 ? (
        <div>
          <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
            {t('assignments.attachedFiles', { defaultValue: 'Attached files' })}
          </p>
          <AttachmentList attachments={existingAttachments} />
        </div>
      ) : null}

      <label className="block text-xs text-neutral-600">
        {t('assignments.attachFilesLabel', { defaultValue: 'Attach files' })}
        <input
          type="file"
          multiple
          onChange={(event) => setFiles(Array.from(event.target.files ?? []))}
          className="mt-1 block w-full text-xs text-neutral-700"
        />
      </label>
      {files.length > 0 ? (
        <ul className="space-y-0.5 text-xs text-neutral-600">
          {files.map((file) => (
            <li key={`${file.name}-${file.size}`}>{file.name}</li>
          ))}
        </ul>
      ) : null}

      {statementRequired ? (
        <label className="flex items-start gap-2 text-xs text-neutral-700">
          <input
            type="checkbox"
            checked={statementAck}
            onChange={(event) => setStatementAck(event.target.checked)}
            className="mt-0.5"
          />
          <span>
            {assignment.statement_text ||
              t('assignments.statementDefault', {
                defaultValue: 'I confirm this submission is my own work.',
              })}
          </span>
        </label>
      ) : null}

      <button
        type="submit"
        disabled={pending || !canSubmit}
        className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
      >
        {pending
          ? t('common.saving')
          : t('assignments.submit', { defaultValue: 'Submit assignment' })}
      </button>
    </form>
  );
}
