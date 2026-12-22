import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  feedbacksApi,
  type Feedback,
  type FeedbackAnswerDraft,
  type FeedbackQuestion,
  type FeedbackQuestionType,
  type FeedbackResults,
} from '@/api/feedbacks';
import { courseSectionsApi, type CourseSection } from '@/api/courseSections';
import { unpackList } from '@/api/pagination';
import { useToast } from '@/hooks/useToast';

/**
 * The Feedback tab: surveys and questionnaires (Moodle mod/feedback).
 *
 * Staff build questions, place the feedback in a course section, and read
 * aggregated results. Students answer the questions and submit. The server
 * payload carries `can_submit`, `has_submitted`, `questions` and `results`,
 * so the screen follows the same access rules as the API.
 */

const QUESTION_TYPES: FeedbackQuestionType[] = [
  'text',
  'textarea',
  'numeric',
  'multichoice',
  'checkbox',
  'dropdown',
  'yesno',
  'likert',
];

const CHOICE_TYPES: FeedbackQuestionType[] = ['multichoice', 'checkbox', 'dropdown'];

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object') {
    const first = Object.values(detail as Record<string, unknown>)[0];
    if (typeof first === 'string') return first;
    if (Array.isArray(first) && first.length > 0) return String(first[0]);
  }
  return fallback;
}

function formatDate(value: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function FeedbackTab({
  courseId,
  offeringIds,
  offerings = [],
  canManage,
}: {
  courseId: number;
  offeringIds: number[];
  offerings?: { id: number; section: string; term_name?: string }[];
  canManage: boolean;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const [offeringId, setOfferingId] = useState(offeringIds[0] ?? 0);
  const activeOfferingId = offeringIds.includes(offeringId) ? offeringId : offeringIds[0] ?? 0;
  const [showNew, setShowNew] = useState(false);

  const feedbackKey = ['feedbacks', activeOfferingId];
  const listQuery = useQuery({
    queryKey: feedbackKey,
    queryFn: async () => unpackList((await feedbacksApi.list(activeOfferingId)).data) as Feedback[],
    enabled: !!activeOfferingId,
  });
  const feedbacks = listQuery.data ?? [];

  const sectionsQuery = useQuery({
    queryKey: ['course-sections', courseId],
    queryFn: () => courseSectionsApi.list(courseId),
    enabled: !!courseId && canManage,
  });
  const sections = sectionsQuery.data ?? [];

  const createFeedback = useMutation({
    mutationFn: async (values: FeedbackFormValues) => {
      const payload = {
        offering: activeOfferingId,
        title: values.title.trim(),
        intro: values.intro.trim(),
        is_published: values.isPublished,
        anonymous: values.anonymous,
        multiple_submissions: values.multipleSubmissions,
        completion_submit: values.completionSubmit,
        time_open: values.timeOpen ? new Date(values.timeOpen).toISOString() : null,
        time_close: values.timeClose ? new Date(values.timeClose).toISOString() : null,
        section: values.sectionId ? Number(values.sectionId) : undefined,
      };
      const created = (await feedbacksApi.create(payload)).data;
      try {
        for (const [index, question] of values.questions.entries()) {
          const questionRow = (
            await feedbacksApi.createQuestion(created.id, {
              text: question.text.trim(),
              question_type: question.questionType,
              required: question.required,
              sort_order: index,
              ...(question.questionType === 'likert'
                ? {
                    likert_points: question.likertPoints,
                    likert_min_label: question.likertMinLabel.trim(),
                    likert_max_label: question.likertMaxLabel.trim(),
                  }
                : {}),
            })
          ).data;
          if (CHOICE_TYPES.includes(question.questionType)) {
            const options = question.options
              .map((text) => text.trim())
              .filter(Boolean);
            for (const [optionIndex, text] of options.entries()) {
              await feedbacksApi.createOption(questionRow.id, {
                text,
                sort_order: optionIndex,
              });
            }
          }
        }
      } catch (error) {
        // Do not leave a feedback with missing questions or options.
        await feedbacksApi.remove(created.id).catch(() => {});
        throw error;
      }
      return created;
    },
    onSuccess: () => {
      setShowNew(false);
      queryClient.invalidateQueries({ queryKey: feedbackKey });
      toast(t('feedback.created'), 'success');
    },
    onError: (error: unknown) => toast(errorDetail(error, t('feedback.createFailed')), 'error'),
  });

  const moveSection = useMutation({
    mutationFn: ({ id, sectionId }: { id: number; sectionId: number }) =>
      feedbacksApi.update(id, { section: sectionId }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: feedbackKey });
      toast(t('feedback.sectionSaved'), 'success');
    },
    onError: (error: unknown) => toast(errorDetail(error, t('feedback.sectionFailed')), 'error'),
  });

  const togglePublish = useMutation({
    mutationFn: (feedback: Feedback) =>
      feedbacksApi.update(feedback.id, { is_published: !feedback.is_published }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: feedbackKey });
    },
    onError: (error: unknown) => toast(errorDetail(error, t('common.error')), 'error'),
  });

  const removeFeedback = useMutation({
    mutationFn: (id: number) => feedbacksApi.remove(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: feedbackKey });
      toast(t('feedback.deleted'), 'success');
    },
    onError: (error: unknown) => toast(errorDetail(error, t('common.error')), 'error'),
  });

  if (!activeOfferingId) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <p className="text-sm text-neutral-600">{t('feedback.noOffering')}</p>
      </div>
    );
  }

  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold text-neutral-900">{t('feedback.title')}</h2>
          {offerings.length > 1 ? (
            <label className="text-xs text-neutral-600">
              {t('feedback.section')}
              <select
                value={activeOfferingId}
                onChange={(event) => setOfferingId(Number(event.target.value))}
                className="ml-1 rounded border border-neutral-300 px-2 py-1 text-xs"
              >
                {offerings.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.section}
                    {row.term_name ? ` · ${row.term_name}` : ''}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
        {canManage ? (
          <button
            type="button"
            onClick={() => setShowNew((open) => !open)}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
          >
            {t('feedback.newFeedback')}
          </button>
        ) : null}
      </header>

      {canManage && showNew ? (
        <FeedbackForm
          sections={sections}
          pending={createFeedback.isPending}
          onCancel={() => setShowNew(false)}
          onSubmit={(values) => createFeedback.mutate(values)}
        />
      ) : null}

      {listQuery.isLoading ? (
        <p className="text-sm text-neutral-500">{t('feedback.loading')}</p>
      ) : listQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error')}</p>
      ) : feedbacks.length === 0 ? (
        <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
          <h3 className="text-sm font-semibold text-neutral-800">{t('feedback.emptyTitle')}</h3>
          <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
            {canManage ? t('feedback.emptyStaffBody') : t('feedback.emptyStudentBody')}
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {feedbacks.map((feedback) => (
            <FeedbackCard
              key={feedback.id}
              feedback={feedback}
              canManage={canManage}
              sections={sections}
              onChanged={() => queryClient.invalidateQueries({ queryKey: feedbackKey })}
              onMoveSection={(sectionId) => moveSection.mutate({ id: feedback.id, sectionId })}
              onTogglePublish={() => togglePublish.mutate(feedback)}
              onDelete={() => removeFeedback.mutate(feedback.id)}
            />
          ))}
        </div>
      )}
    </section>
  );
}

interface QuestionFormValue {
  text: string;
  questionType: FeedbackQuestionType;
  required: boolean;
  options: string[];
  likertPoints: number;
  likertMinLabel: string;
  likertMaxLabel: string;
}

interface FeedbackFormValues {
  title: string;
  intro: string;
  isPublished: boolean;
  anonymous: boolean;
  multipleSubmissions: boolean;
  completionSubmit: boolean;
  timeOpen: string;
  timeClose: string;
  sectionId: string;
  questions: QuestionFormValue[];
}

const BLANK_QUESTION: QuestionFormValue = {
  text: '',
  questionType: 'text',
  required: true,
  options: ['', ''],
  likertPoints: 5,
  likertMinLabel: 'Strongly disagree',
  likertMaxLabel: 'Strongly agree',
};

const BLANK_FORM: FeedbackFormValues = {
  title: '',
  intro: '',
  isPublished: true,
  anonymous: false,
  multipleSubmissions: false,
  completionSubmit: false,
  timeOpen: '',
  timeClose: '',
  sectionId: '',
  questions: [{ ...BLANK_QUESTION, options: ['', ''] }],
};

function validQuestions(questions: QuestionFormValue[]): boolean {
  if (questions.length === 0) return false;
  return questions.every((question) => {
    if (!question.text.trim()) return false;
    if (CHOICE_TYPES.includes(question.questionType)) {
      return question.options.filter((option) => option.trim()).length >= 2;
    }
    return true;
  });
}

function FeedbackForm({
  sections,
  pending,
  onCancel,
  onSubmit,
}: {
  sections: CourseSection[];
  pending: boolean;
  onCancel: () => void;
  onSubmit: (values: FeedbackFormValues) => void;
}) {
  const { t } = useTranslation();
  const [form, setForm] = useState<FeedbackFormValues>(BLANK_FORM);
  const update = (patch: Partial<FeedbackFormValues>) =>
    setForm((current) => ({ ...current, ...patch }));
  const setQuestion = (index: number, patch: Partial<QuestionFormValue>) =>
    update({
      questions: form.questions.map((row, i) => (i === index ? { ...row, ...patch } : row)),
    });
  const canSubmit = form.title.trim().length > 0 && validQuestions(form.questions);

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!canSubmit) return;
        onSubmit(form);
      }}
    >
      <h3 className="text-sm font-semibold text-neutral-800">{t('feedback.newFeedback')}</h3>
      <label className="block text-xs text-neutral-600">
        {t('feedback.titleLabel')}
        <input
          value={form.title}
          onChange={(event) => update({ title: event.target.value })}
          required
          maxLength={255}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <label className="block text-xs text-neutral-600">
        {t('feedback.introLabel')}
        <textarea
          value={form.intro}
          onChange={(event) => update({ intro: event.target.value })}
          rows={2}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>

      <fieldset className="space-y-2">
        <legend className="text-xs font-medium text-neutral-700">{t('feedback.questionsLabel')}</legend>
        {form.questions.map((question, index) => (
          <div key={index} className="space-y-2 rounded border border-neutral-200 bg-white p-2">
            <div className="flex flex-wrap items-start gap-2">
              <input
                aria-label={t('feedback.questionNumber', { number: index + 1 })}
                value={question.text}
                onChange={(event) => setQuestion(index, { text: event.target.value })}
                placeholder={t('feedback.questionPlaceholder')}
                required
                className="min-w-0 flex-1 rounded border border-neutral-300 px-2 py-1 text-sm"
              />
              <select
                aria-label={t('feedback.questionTypeLabel')}
                value={question.questionType}
                onChange={(event) =>
                  setQuestion(index, {
                    questionType: event.target.value as FeedbackQuestionType,
                  })
                }
                className="rounded border border-neutral-300 px-2 py-1 text-xs"
              >
                {QUESTION_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {t(`feedback.types.${type}`)}
                  </option>
                ))}
              </select>
              <label className="flex items-center gap-1 text-xs text-neutral-700">
                <input
                  type="checkbox"
                  checked={question.required}
                  onChange={(event) => setQuestion(index, { required: event.target.checked })}
                />
                {t('feedback.required')}
              </label>
              {form.questions.length > 1 ? (
                <button
                  type="button"
                  onClick={() =>
                    update({ questions: form.questions.filter((_, i) => i !== index) })
                  }
                  className="text-xs text-danger-700 hover:underline"
                >
                  {t('common.delete')}
                </button>
              ) : null}
            </div>
            {question.questionType === 'likert' ? (
              <div className="flex flex-wrap items-end gap-2 pl-2">
                <label className="text-xs text-neutral-600">
                  {t('feedback.likertPoints')}
                  <input
                    type="number"
                    min={2}
                    max={10}
                    value={question.likertPoints}
                    onChange={(event) =>
                      setQuestion(index, {
                        likertPoints: Math.min(
                          10,
                          Math.max(2, Number(event.target.value) || 5),
                        ),
                      })
                    }
                    className="mt-1 block w-20 rounded border border-neutral-300 px-2 py-1 text-sm"
                  />
                </label>
                <label className="min-w-0 flex-1 text-xs text-neutral-600">
                  {t('feedback.likertMinLabel')}
                  <input
                    value={question.likertMinLabel}
                    maxLength={100}
                    onChange={(event) =>
                      setQuestion(index, { likertMinLabel: event.target.value })
                    }
                    className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                  />
                </label>
                <label className="min-w-0 flex-1 text-xs text-neutral-600">
                  {t('feedback.likertMaxLabel')}
                  <input
                    value={question.likertMaxLabel}
                    maxLength={100}
                    onChange={(event) =>
                      setQuestion(index, { likertMaxLabel: event.target.value })
                    }
                    className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                  />
                </label>
              </div>
            ) : null}
            {CHOICE_TYPES.includes(question.questionType) ? (
              <div className="space-y-1 pl-2">
                {question.options.map((option, optionIndex) => (
                  <div key={optionIndex} className="flex items-center gap-2">
                    <input
                      aria-label={t('feedback.optionNumber', {
                        question: index + 1,
                        number: optionIndex + 1,
                      })}
                      value={option}
                      onChange={(event) =>
                        setQuestion(index, {
                          options: question.options.map((row, i) =>
                            i === optionIndex ? event.target.value : row,
                          ),
                        })
                      }
                      placeholder={t('feedback.optionPlaceholder')}
                      className="min-w-0 flex-1 rounded border border-neutral-300 px-2 py-1 text-sm"
                    />
                    {question.options.length > 2 ? (
                      <button
                        type="button"
                        onClick={() =>
                          setQuestion(index, {
                            options: question.options.filter((_, i) => i !== optionIndex),
                          })
                        }
                        className="text-xs text-danger-700 hover:underline"
                      >
                        {t('common.delete')}
                      </button>
                    ) : null}
                  </div>
                ))}
                <button
                  type="button"
                  onClick={() =>
                    setQuestion(index, { options: [...question.options, ''] })
                  }
                  className="text-xs text-primary-700 hover:underline"
                >
                  {t('feedback.addOption')}
                </button>
              </div>
            ) : null}
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            update({
              questions: [
                ...form.questions,
                { ...BLANK_QUESTION, options: ['', ''] },
              ],
            })
          }
          className="text-xs text-primary-700 hover:underline"
        >
          {t('feedback.addQuestion')}
        </button>
      </fieldset>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {([
          ['isPublished', 'feedback.publishedLabel'],
          ['anonymous', 'feedback.anonymousLabel'],
          ['multipleSubmissions', 'feedback.multipleLabel'],
          ['completionSubmit', 'feedback.completionLabel'],
        ] as const).map(([key, label]) => (
          <label key={key} className="flex items-center gap-2 text-xs text-neutral-700">
            <input
              type="checkbox"
              checked={form[key]}
              onChange={(event) => update({ [key]: event.target.checked })}
            />
            {t(label)}
          </label>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label className="block text-xs text-neutral-600">
          {t('feedback.timeOpen')}
          <input
            type="datetime-local"
            value={form.timeOpen}
            onChange={(event) => update({ timeOpen: event.target.value })}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('feedback.timeClose')}
          <input
            type="datetime-local"
            value={form.timeClose}
            onChange={(event) => update({ timeClose: event.target.value })}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
      </div>

      <label className="block text-xs text-neutral-600">
        {t('feedback.courseSection')}
        <select
          value={form.sectionId}
          onChange={(event) => update({ sectionId: event.target.value })}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        >
          <option value="">{t('feedback.defaultSection')}</option>
          {sections.map((section) => (
            <option key={section.id} value={section.id}>
              {section.title}
            </option>
          ))}
        </select>
      </label>

      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={pending || !canSubmit}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {pending ? t('common.saving') : t('feedback.create')}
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

function FeedbackCard({
  feedback,
  canManage,
  sections,
  onChanged,
  onMoveSection,
  onTogglePublish,
  onDelete,
}: {
  feedback: Feedback;
  canManage: boolean;
  sections: CourseSection[];
  onChanged: () => void;
  onMoveSection: (sectionId: number) => void;
  onTogglePublish: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [values, setValues] = useState<Record<number, string | string[]>>({});

  const submitFeedback = useMutation({
    mutationFn: (answers: FeedbackAnswerDraft[]) =>
      feedbacksApi.submit(feedback.id, answers),
    onSuccess: () => {
      setValues({});
      onChanged();
      toast(t('feedback.submitted'), 'success');
    },
    onError: (error: unknown) =>
      toast(errorDetail(error, t('feedback.submitFailed')), 'error'),
  });

  const setAnswer = (questionId: number, value: string | string[]) =>
    setValues((current) => ({ ...current, [questionId]: value }));

  const toggleCheckbox = (questionId: number, optionId: number) => {
    const current = Array.isArray(values[questionId])
      ? (values[questionId] as string[])
      : [];
    const key = String(optionId);
    setAnswer(
      questionId,
      current.includes(key)
        ? current.filter((row) => row !== key)
        : [...current, key],
    );
  };

  const buildAnswers = (): FeedbackAnswerDraft[] => {
    const answers: FeedbackAnswerDraft[] = [];
    for (const question of feedback.questions) {
      const value = values[question.id];
      if (question.question_type === 'checkbox') {
        const picked = Array.isArray(value) ? value.map(Number) : [];
        if (picked.length > 0) answers.push({ question: question.id, options: picked });
        continue;
      }
      const text = typeof value === 'string' ? value.trim() : '';
      if (!text) continue;
      if (question.question_type === 'numeric' || question.question_type === 'likert') {
        answers.push({ question: question.id, number: text });
      } else if (question.question_type === 'multichoice' || question.question_type === 'dropdown') {
        answers.push({ question: question.id, option: Number(text) });
      } else {
        answers.push({ question: question.id, text });
      }
    }
    return answers;
  };

  const editable = feedback.can_submit;

  return (
    <article className="rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-neutral-900">{feedback.title}</h3>
          {feedback.intro ? (
            <p className="mt-1 whitespace-pre-wrap text-xs text-neutral-600">{feedback.intro}</p>
          ) : null}
          <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-neutral-500">
            {canManage ? (
              <span
                className={`rounded px-1.5 py-0.5 ${
                  feedback.is_published
                    ? 'bg-emerald-100 text-emerald-800'
                    : 'bg-neutral-200 text-neutral-700'
                }`}
              >
                {feedback.is_published ? t('feedback.published') : t('feedback.draft')}
              </span>
            ) : null}
            {!feedback.is_open ? (
              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
                {t('feedback.closed')}
              </span>
            ) : null}
            {feedback.anonymous ? <span>{t('feedback.anonymous')}</span> : null}
            {feedback.multiple_submissions ? <span>{t('feedback.multiple')}</span> : null}
            {feedback.time_close ? (
              <span>{t('feedback.closesAt', { date: formatDate(feedback.time_close) })}</span>
            ) : null}
          </p>
        </div>
        {canManage ? (
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {sections.length > 0 ? (
              <label className="flex items-center gap-1 text-[11px] text-neutral-600">
                {t('feedback.placeSection')}
                <select
                  aria-label={t('feedback.placeSection')}
                  value={feedback.section_id ?? sections[0]?.id ?? ''}
                  onChange={(event) => {
                    const id = Number(event.target.value);
                    if (id && id !== feedback.section_id) onMoveSection(id);
                  }}
                  className="rounded border border-neutral-300 px-2 py-1 text-xs"
                >
                  {sections.map((section) => (
                    <option key={section.id} value={section.id}>
                      {section.title}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <button
              type="button"
              onClick={onTogglePublish}
              className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {feedback.is_published ? t('feedback.unpublish') : t('feedback.publish')}
            </button>
            {confirmDelete ? (
              <>
                <button
                  type="button"
                  onClick={onDelete}
                  className="rounded bg-danger-700 px-2 py-1 text-xs text-white"
                >
                  {t('feedback.confirmDelete')}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDelete(false)}
                  className="text-xs text-neutral-600 hover:underline"
                >
                  {t('common.cancel')}
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                className="text-xs text-danger-700 hover:underline"
              >
                {t('common.delete')}
              </button>
            )}
          </div>
        ) : null}
      </header>

      {canManage ? (
        <ResultsSummary results={feedback.results} />
      ) : (
        <div className="mt-3 space-y-3">
          {editable ? (
            <form
              className="space-y-3"
              onSubmit={(event) => {
                event.preventDefault();
                submitFeedback.mutate(buildAnswers());
              }}
            >
              {feedback.questions.map((question) => (
                <QuestionInput
                  key={question.id}
                  question={question}
                  value={values[question.id]}
                  onChange={(value) => setAnswer(question.id, value)}
                  onToggleCheckbox={(optionId) => toggleCheckbox(question.id, optionId)}
                />
              ))}
              <button
                type="submit"
                disabled={submitFeedback.isPending}
                className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
              >
                {submitFeedback.isPending ? t('common.saving') : t('feedback.submit')}
              </button>
            </form>
          ) : (
            <p className="text-xs text-neutral-600">
              {!feedback.is_published
                ? t('feedback.notAvailable')
                : !feedback.is_open
                  ? t('feedback.closedHint')
                  : feedback.has_submitted
                    ? t('feedback.alreadySubmitted')
                    : t('feedback.notEnrolled')}
            </p>
          )}
        </div>
      )}
    </article>
  );
}

function QuestionInput({
  question,
  value,
  onChange,
  onToggleCheckbox,
}: {
  question: FeedbackQuestion;
  value: string | string[] | undefined;
  onChange: (value: string | string[]) => void;
  onToggleCheckbox: (optionId: number) => void;
}) {
  const { t } = useTranslation();
  const text = typeof value === 'string' ? value : '';
  const label = (
    <span className="block text-xs font-medium text-neutral-700">
      {question.text}
      {question.required ? <span className="text-danger-700"> *</span> : null}
    </span>
  );

  if (question.question_type === 'textarea') {
    return (
      <label className="block space-y-1">
        {label}
        <textarea
          value={text}
          onChange={(event) => onChange(event.target.value)}
          rows={3}
          required={question.required}
          className="w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
    );
  }
  if (question.question_type === 'numeric') {
    return (
      <label className="block space-y-1">
        {label}
        <input
          type="number"
          step="any"
          value={text}
          onChange={(event) => onChange(event.target.value)}
          required={question.required}
          className="w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
    );
  }
  if (question.question_type === 'yesno') {
    return (
      <fieldset className="space-y-1">
        {label}
        <div className="flex gap-4">
          {['yes', 'no'].map((option) => (
            <label key={option} className="flex items-center gap-1 text-sm text-neutral-800">
              <input
                type="radio"
                name={`feedback-${question.id}`}
                checked={text === option}
                required={question.required}
                onChange={() => onChange(option)}
              />
              {option === 'yes' ? t('feedback.yes') : t('feedback.no')}
            </label>
          ))}
        </div>
      </fieldset>
    );
  }
  if (question.question_type === 'likert') {
    const points = question.likert_points || 5;
    return (
      <fieldset className="space-y-1">
        {label}
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-xs text-neutral-500">
            {question.likert_min_label || 'Strongly disagree'}
          </span>
          {Array.from({ length: points }, (_, i) => i + 1).map((point) => (
            <label
              key={point}
              className="flex flex-col items-center gap-0.5 text-xs text-neutral-700"
            >
              <input
                type="radio"
                name={`feedback-${question.id}`}
                checked={text === String(point)}
                required={question.required}
                onChange={() => onChange(String(point))}
              />
              {point}
            </label>
          ))}
          <span className="text-xs text-neutral-500">
            {question.likert_max_label || 'Strongly agree'}
          </span>
        </div>
      </fieldset>
    );
  }
  if (question.question_type === 'dropdown') {
    return (
      <label className="block space-y-1">
        {label}
        <select
          value={text}
          onChange={(event) => onChange(event.target.value)}
          required={question.required}
          className="w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        >
          <option value="">{t('feedback.chooseOption')}</option>
          {question.options.map((option) => (
            <option key={option.id} value={option.id}>
              {option.text}
            </option>
          ))}
        </select>
      </label>
    );
  }
  if (question.question_type === 'checkbox') {
    const selected = Array.isArray(value) ? value : [];
    return (
      <fieldset className="space-y-1">
        {label}
        {question.options.map((option) => (
          <label key={option.id} className="flex items-center gap-2 text-sm text-neutral-800">
            <input
              type="checkbox"
              checked={selected.includes(String(option.id))}
              onChange={() => onToggleCheckbox(option.id)}
            />
            {option.text}
          </label>
        ))}
      </fieldset>
    );
  }
  if (question.question_type === 'multichoice') {
    return (
      <fieldset className="space-y-1">
        {label}
        {question.options.map((option) => (
          <label key={option.id} className="flex items-center gap-2 text-sm text-neutral-800">
            <input
              type="radio"
              name={`feedback-${question.id}`}
              checked={text === String(option.id)}
              required={question.required}
              onChange={() => onChange(String(option.id))}
            />
            {option.text}
          </label>
        ))}
      </fieldset>
    );
  }
  return (
    <label className="block space-y-1">
      {label}
      <input
        value={text}
        onChange={(event) => onChange(event.target.value)}
        required={question.required}
        className="w-full rounded border border-neutral-300 px-2 py-1 text-sm"
      />
    </label>
  );
}

function ResultsSummary({ results }: { results: FeedbackResults | null }) {
  const { t } = useTranslation();
  if (!results) {
    return <p className="mt-2 text-xs text-neutral-500">{t('feedback.noResults')}</p>;
  }
  return (
    <div className="mt-3 space-y-3">
      <p className="text-[11px] uppercase tracking-wide text-neutral-500">
        {t('feedback.results')} · {t('feedback.totalResponses', { count: results.total_responses })}
      </p>
      {results.questions.map((question) => (
        <div key={question.id} className="rounded border border-neutral-200 p-2">
          <p className="text-xs font-medium text-neutral-800">{question.text}</p>
          {question.likert ? (
            <p className="mt-0.5 text-xs text-neutral-600">
              {t('feedback.likertMean', {
                mean: question.likert.mean ?? '—',
                points: question.likert.points,
                count: question.response_count,
              })}
            </p>
          ) : null}
          {question.options ? (
            <ul className="mt-1.5 space-y-1">
              {question.options.map((row) => (
                <li key={row.option_id}>
                  <div className="flex items-center justify-between gap-2 text-xs text-neutral-700">
                    <span className="min-w-0 truncate">{row.text}</span>
                    <span className="shrink-0 text-neutral-600">
                      {row.count} · {row.percent}%
                    </span>
                  </div>
                  <div className="mt-0.5 h-2 w-full overflow-hidden rounded bg-neutral-100">
                    <div
                      className="h-full rounded bg-primary-600"
                      style={{ width: `${Math.min(100, Math.max(0, row.percent))}%` }}
                    />
                  </div>
                </li>
              ))}
            </ul>
          ) : question.question_type === 'numeric' ? (
            <p className="mt-1 text-xs text-neutral-600">
              {t('feedback.numericSummary', {
                count: question.response_count,
                average: question.average ?? '—',
                min: question.min ?? '—',
                max: question.max ?? '—',
              })}
            </p>
          ) : (
            <ul className="mt-1 space-y-1">
              {(question.answers ?? []).length === 0 ? (
                <li className="text-xs text-neutral-500">{t('feedback.noAnswers')}</li>
              ) : (
                (question.answers ?? []).map((answer, index) => (
                  <li key={index} className="text-xs text-neutral-700">
                    {answer.value}
                    {answer.student_name ? (
                      <span className="text-neutral-500"> — {answer.student_name}</span>
                    ) : null}
                  </li>
                ))
              )}
            </ul>
          )}
        </div>
      ))}
    </div>
  );
}
