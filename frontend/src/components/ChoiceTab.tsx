import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  choicesApi,
  type Choice,
  type ChoiceDraft,
  type ChoiceResult,
  type ResultsVisibility,
} from '@/api/choices';
import { courseSectionsApi, type CourseSection } from '@/api/courseSections';
import { unpackList } from '@/api/pagination';
import { useToast } from '@/hooks/useToast';

/**
 * The Choices tab: single-question polls (Moodle mod/choice).
 *
 * Staff create a poll with options and watch the result bars. Students answer
 * and see result bars only when the choice's results visibility allows it.
 * Both views read the same payload: the server decides `can_submit`,
 * `results_visible` and `my_answers`, so the screen never guesses access.
 */

const RESULTS_OPTIONS: ResultsVisibility[] = [
  'after_submit',
  'after_close',
  'always',
  'never',
];

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  return fallback;
}

function formatDate(value: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function ChoiceTab({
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

  const choiceKey = ['choices', activeOfferingId];
  const listQuery = useQuery({
    queryKey: choiceKey,
    queryFn: async () => unpackList((await choicesApi.list(activeOfferingId)).data) as Choice[],
    enabled: !!activeOfferingId,
  });
  const choices = listQuery.data ?? [];

  const sectionsQuery = useQuery({
    queryKey: ['course-sections', courseId],
    queryFn: () => courseSectionsApi.list(courseId),
    enabled: !!courseId && canManage,
  });
  const sections = sectionsQuery.data ?? [];

  const createChoice = useMutation({
    mutationFn: async (values: ChoiceFormValues) => {
      const payload: ChoiceDraft = {
        offering: activeOfferingId,
        title: values.title.trim(),
        intro: values.intro.trim(),
        allow_multiple: values.allowMultiple,
        allow_update: values.allowUpdate,
        limit_answers: values.limitAnswers,
        completion_submit: values.completionSubmit,
        results_visibility: values.resultsVisibility,
        time_close: values.timeClose ? new Date(values.timeClose).toISOString() : null,
        section: values.sectionId ? Number(values.sectionId) : undefined,
      };
      const created = (await choicesApi.create(payload)).data;
      const options = values.options
        .map((option, index) => ({
          text: option.text.trim(),
          max_answers:
            values.limitAnswers && option.maxAnswers
              ? Number(option.maxAnswers)
              : null,
          sort_order: index,
        }))
        .filter((option) => option.text);
      try {
        for (const option of options) {
          await choicesApi.createOption(created.id, option);
        }
      } catch (error) {
        // Do not leave a choice with fewer options than the teacher asked for.
        await choicesApi.remove(created.id).catch(() => {});
        throw error;
      }
      return created;
    },
    onSuccess: () => {
      setShowNew(false);
      queryClient.invalidateQueries({ queryKey: choiceKey });
      toast(t('choices.created'), 'success');
    },
    onError: (error: unknown) => toast(errorDetail(error, t('choices.createFailed')), 'error'),
  });

  const moveSection = useMutation({
    mutationFn: ({ id, sectionId }: { id: number; sectionId: number }) =>
      choicesApi.update(id, { section: sectionId }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: choiceKey });
      toast(t('choices.sectionSaved'), 'success');
    },
    onError: (error: unknown) => toast(errorDetail(error, t('choices.sectionFailed')), 'error'),
  });

  const togglePublish = useMutation({
    mutationFn: (choice: Choice) =>
      choicesApi.update(choice.id, { is_published: !choice.is_published }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: choiceKey });
    },
    onError: (error: unknown) => toast(errorDetail(error, t('common.error')), 'error'),
  });

  const removeChoice = useMutation({
    mutationFn: (id: number) => choicesApi.remove(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: choiceKey });
      toast(t('choices.deleted'), 'success');
    },
    onError: (error: unknown) => toast(errorDetail(error, t('common.error')), 'error'),
  });

  if (!activeOfferingId) {
    return (
      <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
        <p className="text-sm text-neutral-600">{t('choices.noOffering')}</p>
      </div>
    );
  }

  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold text-neutral-900">{t('choices.title')}</h2>
          {offerings.length > 1 ? (
            <label className="text-xs text-neutral-600">
              {t('choices.section')}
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
            {t('choices.newChoice')}
          </button>
        ) : null}
      </header>

      {canManage && showNew ? (
        <ChoiceForm
          sections={sections}
          pending={createChoice.isPending}
          onCancel={() => setShowNew(false)}
          onSubmit={(values) => createChoice.mutate(values)}
        />
      ) : null}

      {listQuery.isLoading ? (
        <p className="text-sm text-neutral-500">{t('choices.loading')}</p>
      ) : listQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error')}</p>
      ) : choices.length === 0 ? (
        <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
          <h3 className="text-sm font-semibold text-neutral-800">{t('choices.emptyTitle')}</h3>
          <p className="mx-auto mt-1 max-w-sm text-sm text-neutral-500">
            {canManage ? t('choices.emptyStaffBody') : t('choices.emptyStudentBody')}
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {choices.map((choice) => (
            <ChoiceCard
              key={choice.id}
              choice={choice}
              canManage={canManage}
              sections={sections}
              onChanged={() => queryClient.invalidateQueries({ queryKey: choiceKey })}
              onMoveSection={(sectionId) => moveSection.mutate({ id: choice.id, sectionId })}
              onTogglePublish={() => togglePublish.mutate(choice)}
              onDelete={() => removeChoice.mutate(choice.id)}
            />
          ))}
        </div>
      )}
    </section>
  );
}

interface ChoiceFormValues {
  title: string;
  intro: string;
  options: { text: string; maxAnswers: string }[];
  allowMultiple: boolean;
  allowUpdate: boolean;
  limitAnswers: boolean;
  completionSubmit: boolean;
  resultsVisibility: ResultsVisibility;
  timeClose: string;
  sectionId: string;
}

const BLANK_FORM: ChoiceFormValues = {
  title: '',
  intro: '',
  options: [
    { text: '', maxAnswers: '' },
    { text: '', maxAnswers: '' },
  ],
  allowMultiple: false,
  allowUpdate: false,
  limitAnswers: false,
  completionSubmit: false,
  resultsVisibility: 'after_submit',
  timeClose: '',
  sectionId: '',
};

function ChoiceForm({
  sections,
  pending,
  onCancel,
  onSubmit,
}: {
  sections: CourseSection[];
  pending: boolean;
  onCancel: () => void;
  onSubmit: (values: ChoiceFormValues) => void;
}) {
  const { t } = useTranslation();
  const [form, setForm] = useState<ChoiceFormValues>(BLANK_FORM);
  const update = (patch: Partial<ChoiceFormValues>) =>
    setForm((current) => ({ ...current, ...patch }));
  const setOption = (index: number, patch: Partial<{ text: string; maxAnswers: string }>) =>
    update({
      options: form.options.map((row, i) => (i === index ? { ...row, ...patch } : row)),
    });
  const options = form.options;
  const validOptions = options.filter((option) => option.text.trim());

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!form.title.trim() || validOptions.length < 2) return;
        onSubmit(form);
      }}
    >
      <h3 className="text-sm font-semibold text-neutral-800">{t('choices.newChoice')}</h3>
      <label className="block text-xs text-neutral-600">
        {t('choices.titleLabel')}
        <input
          value={form.title}
          onChange={(event) => update({ title: event.target.value })}
          required
          maxLength={255}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <label className="block text-xs text-neutral-600">
        {t('choices.introLabel')}
        <textarea
          value={form.intro}
          onChange={(event) => update({ intro: event.target.value })}
          rows={2}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <fieldset className="space-y-2">
        <legend className="text-xs font-medium text-neutral-700">{t('choices.optionsLabel')}</legend>
        {options.map((option, index) => (
          <div key={index} className="flex items-center gap-2">
            <input
              aria-label={t('choices.optionNumber', { number: index + 1 })}
              value={option.text}
              onChange={(event) => setOption(index, { text: event.target.value })}
              placeholder={t('choices.optionPlaceholder')}
              className="min-w-0 flex-1 rounded border border-neutral-300 px-2 py-1 text-sm"
            />
            {form.limitAnswers ? (
              <input
                type="number"
                min={1}
                aria-label={t('choices.optionLimit', { number: index + 1 })}
                value={option.maxAnswers}
                onChange={(event) => setOption(index, { maxAnswers: event.target.value })}
                placeholder={t('choices.noLimit')}
                className="w-24 rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            ) : null}
            {options.length > 2 ? (
              <button
                type="button"
                onClick={() =>
                  update({ options: options.filter((_, i) => i !== index) })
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
            update({ options: [...options, { text: '', maxAnswers: '' }] })
          }
          className="text-xs text-primary-700 hover:underline"
        >
          {t('choices.addOption')}
        </button>
      </fieldset>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {([
          ['allowMultiple', 'choices.allowMultiple'],
          ['allowUpdate', 'choices.allowUpdate'],
          ['limitAnswers', 'choices.limitAnswers'],
          ['completionSubmit', 'choices.completionSubmit'],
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
          {t('choices.resultsVisibility')}
          <select
            value={form.resultsVisibility}
            onChange={(event) =>
              update({ resultsVisibility: event.target.value as ResultsVisibility })
            }
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          >
            {RESULTS_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {t(`choices.visibility.${option}`)}
              </option>
            ))}
          </select>
        </label>
        <label className="block text-xs text-neutral-600">
          {t('choices.timeClose')}
          <input
            type="datetime-local"
            value={form.timeClose}
            onChange={(event) => update({ timeClose: event.target.value })}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
      </div>
      <label className="block text-xs text-neutral-600">
        {t('choices.courseSection')}
        <select
          value={form.sectionId}
          onChange={(event) => update({ sectionId: event.target.value })}
          className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
        >
          <option value="">{t('choices.defaultSection')}</option>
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
          disabled={pending || !form.title.trim() || validOptions.length < 2}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {pending ? t('common.saving') : t('choices.create')}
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

function ChoiceCard({
  choice,
  canManage,
  sections,
  onChanged,
  onMoveSection,
  onTogglePublish,
  onDelete,
}: {
  choice: Choice;
  canManage: boolean;
  sections: CourseSection[];
  onChanged: () => void;
  onMoveSection: (sectionId: number) => void;
  onTogglePublish: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [selected, setSelected] = useState<number[]>(choice.my_answers);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const editable = choice.can_submit;
  // Only options the student can see count as selected: an option made inactive
  // after the last answer must not be sent back and rejected on update.
  const visibleIds = new Set(choice.options.map((option) => option.id));
  const current = selected.filter((id) => visibleIds.has(id));

  const submitAnswer = useMutation({
    mutationFn: () => choicesApi.submit(choice.id, current),
    onSuccess: () => {
      onChanged();
      toast(t('choices.answerSaved'), 'success');
    },
    onError: (error: unknown) =>
      toast(errorDetail(error, t('choices.answerFailed')), 'error'),
  });

  const choose = (optionId: number) => {
    if (choice.allow_multiple) {
      setSelected((rows) =>
        rows.includes(optionId) ? rows.filter((id) => id !== optionId) : [...rows, optionId],
      );
    } else {
      setSelected([optionId]);
    }
  };

  const results: ChoiceResult[] = choice.results ?? [];

  return (
    <article className="rounded border border-neutral-200 bg-white p-3">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-neutral-900">{choice.title}</h3>
          {choice.intro ? (
            <p className="mt-1 whitespace-pre-wrap text-xs text-neutral-600">{choice.intro}</p>
          ) : null}
          <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-neutral-500">
            {canManage ? (
              <span
                className={`rounded px-1.5 py-0.5 ${
                  choice.is_published
                    ? 'bg-emerald-100 text-emerald-800'
                    : 'bg-neutral-200 text-neutral-700'
                }`}
              >
                {choice.is_published ? t('choices.published') : t('choices.draft')}
              </span>
            ) : null}
            {!choice.is_open ? (
              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
                {t('choices.closed')}
              </span>
            ) : null}
            {choice.time_close ? (
              <span>{t('choices.closesAt', { date: formatDate(choice.time_close) })}</span>
            ) : null}
            {choice.allow_multiple ? <span>{t('choices.multiSelect')}</span> : null}
          </p>
        </div>
        {canManage ? (
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {sections.length > 0 ? (
              <label className="flex items-center gap-1 text-[11px] text-neutral-600">
                {t('choices.placeSection')}
                <select
                  aria-label={t('choices.placeSection')}
                  value={choice.section_id ?? sections[0]?.id ?? ''}
                  onChange={(event) => {
                    const id = Number(event.target.value);
                    if (id && id !== choice.section_id) onMoveSection(id);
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
              {choice.is_published ? t('choices.unpublish') : t('choices.publish')}
            </button>
            {confirmDelete ? (
              <>
                <button
                  type="button"
                  onClick={onDelete}
                  className="rounded bg-danger-700 px-2 py-1 text-xs text-white"
                >
                  {t('choices.confirmDelete')}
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
        <ResultsView results={results} total={choice.total_answers ?? 0} />
      ) : (
        <div className="mt-3 space-y-3">
          {editable || choice.has_submitted ? (
            <div className="space-y-1.5">
              {choice.options.map((option) => {
                const checked = current.includes(option.id);
                return (
                  <label
                    key={option.id}
                    className="flex cursor-pointer items-center gap-2 text-sm text-neutral-800"
                  >
                    <input
                      type={choice.allow_multiple ? 'checkbox' : 'radio'}
                      name={`choice-${choice.id}`}
                      checked={checked}
                      disabled={!editable}
                      onChange={() => choose(option.id)}
                    />
                    <span>{option.text}</span>
                    {choice.limit_answers && option.max_answers ? (
                      <span className="text-[11px] text-neutral-500">
                        ({t('choices.limitCount', { count: option.max_answers })})
                      </span>
                    ) : null}
                  </label>
                );
              })}
              {editable ? (
                <button
                  type="button"
                  disabled={submitAnswer.isPending || current.length === 0}
                  onClick={() => submitAnswer.mutate()}
                  className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
                >
                  {submitAnswer.isPending
                    ? t('common.saving')
                    : choice.has_submitted
                      ? t('choices.updateAnswer')
                      : t('choices.submit')}
                </button>
              ) : null}
            </div>
          ) : (
            <p className="text-xs text-neutral-600">
              {!choice.is_published
                ? t('choices.notAvailable')
                : !choice.is_open
                  ? t('choices.closedHint')
                  : t('choices.notEnrolled')}
            </p>
          )}

          {choice.results_visible ? (
            <ResultsView results={results} total={choice.total_answers ?? 0} />
          ) : (
            <p className="text-xs text-neutral-500">{t('choices.resultsHidden')}</p>
          )}
        </div>
      )}
    </article>
  );
}

function ResultsView({ results, total }: { results: ChoiceResult[]; total: number }) {
  const { t } = useTranslation();
  if (results.length === 0) {
    return <p className="mt-2 text-xs text-neutral-500">{t('choices.noOptions')}</p>;
  }
  return (
    <div className="mt-3 space-y-2">
      <p className="text-[11px] uppercase tracking-wide text-neutral-500">
        {t('choices.results')} · {t('choices.totalAnswers', { count: total })}
      </p>
      <ul className="space-y-1.5">
        {results.map((row) => (
          <li key={row.option_id}>
            <div className="flex items-center justify-between gap-2 text-xs text-neutral-700">
              <span className="min-w-0 truncate">
                {row.text}
                {!row.is_active ? ` · ${t('choices.inactive')}` : ''}
              </span>
              <span className="shrink-0 text-neutral-600">
                {row.votes} · {row.percent}%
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
    </div>
  );
}
