import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { questionsApi } from '@/api/assessment';
import { Modal } from '@/components/Modal';
import { useToast } from '@/hooks/useToast';
import type {
  Question,
  QuestionType,
  QuestionVersion,
  QuestionWritePayload,
} from '@/types/assessment';

/**
 * Question authoring dialog (P0b gap closure).
 *
 * One save = one request: the backend freezes a new QuestionVersion, the
 * bank entry and the answer key from the QuestionWritePayload, so editing
 * content never mutates a version an attempt was frozen on. The canonical
 * content / correct_answer shape per type is built in buildPayload() and
 * parsed back in formFromQuestion() for edit mode.
 */

export interface QuestionEditorProps {
  open: boolean;
  onClose: () => void;
  /** Bank (question category) the saved question belongs to, if any. */
  bankId?: number | null;
  /** Set for edit mode; the detail (with versions) is loaded. */
  questionId?: number | null;
  onSaved?: () => void;
}

export const QUESTION_TYPE_OPTIONS: Array<{
  value: QuestionType;
  labelKey: string;
  defaultLabel: string;
}> = [
  { value: 'mcq_single', labelKey: 'questionBank.typeMcqSingle', defaultLabel: 'Multiple choice (single answer)' },
  { value: 'mcq_multi', labelKey: 'questionBank.typeMcqMulti', defaultLabel: 'Multiple choice (multiple answers)' },
  { value: 'true_false', labelKey: 'questionBank.typeTrueFalse', defaultLabel: 'True / false' },
  { value: 'fill_blank', labelKey: 'questionBank.typeFillBlank', defaultLabel: 'Fill in the blanks' },
  { value: 'essay', labelKey: 'questionBank.typeEssay', defaultLabel: 'Essay' },
  { value: 'passage_based', labelKey: 'questionBank.typePassageBased', defaultLabel: 'Passage based' },
  { value: 'ordering', labelKey: 'questionBank.typeOrdering', defaultLabel: 'Ordering' },
  { value: 'matching', labelKey: 'questionBank.typeMatching', defaultLabel: 'Matching' },
  { value: 'flight_scenario', labelKey: 'questionBank.typeFlightScenario', defaultLabel: 'Flight scenario' },
  { value: 'simulator_scenario', labelKey: 'questionBank.typeSimulatorScenario', defaultLabel: 'Simulator scenario' },
  { value: 'regulatory_interpretation', labelKey: 'questionBank.typeRegulatory', defaultLabel: 'Regulatory interpretation' },
  { value: 'informationitem', labelKey: 'questionBank.typeInformation', defaultLabel: 'Information item (no marks)' },
];

const SINGLE_SELECT_TYPES: QuestionType[] = [
  'mcq_single',
  'flight_scenario',
  'simulator_scenario',
  'regulatory_interpretation',
];

const DIFFICULTIES: Array<{ value: Question['difficulty']; defaultLabel: string }> = [
  { value: 'beginner', defaultLabel: 'Beginner' },
  { value: 'elementary', defaultLabel: 'Elementary' },
  { value: 'intermediate', defaultLabel: 'Intermediate' },
  { value: 'upper_intermediate', defaultLabel: 'Upper intermediate' },
  { value: 'advanced', defaultLabel: 'Advanced' },
  { value: 'expert', defaultLabel: 'Expert' },
];

function errorDetail(error: unknown, fallback: string): string {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data && typeof data === 'object') {
    const record = data as Record<string, unknown>;
    const detail = record.detail ?? record.error ?? Object.values(record)[0];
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

// ── Defensive parsing of the free-form content blob ──────────────────

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : value == null ? '' : String(value);
}

let uidCounter = 0;
function uid(prefix: string): string {
  uidCounter += 1;
  return `${prefix}-${Date.now().toString(36)}-${uidCounter}`;
}

// ── Form state ───────────────────────────────────────────────────────

interface OptionRow {
  id: string;
  text: string;
  isCorrect: boolean;
  regulationRef: string;
}

interface OrderingRow {
  id: string;
  text: string;
}

interface MatchingRow {
  leftId: string;
  left: string;
  rightId: string;
  right: string;
}

interface FormState {
  title: string;
  questionType: QuestionType;
  difficulty: Question['difficulty'];
  points: string;
  partialCredit: boolean;
  explanation: string;
  publish: boolean;
  changeSummary: string;
  /** Stem for mcq/scenario/true-false/ordering/matching/information;
   *  the {{n}} template for fill_blank. */
  stem: string;
  options: OptionRow[];
  isTrue: boolean;
  /** Accepted variants per blank index (fill_blank). */
  blankAnswers: Record<number, string[]>;
  essayPrompt: string;
  wordLimit: string;
  passage: string;
  passagePrompt: string;
  subQuestions: string[];
  orderingItems: OrderingRow[];
  matchingPairs: MatchingRow[];
  infoBody: string;
}

function blankOption(): OptionRow {
  return { id: uid('opt'), text: '', isCorrect: false, regulationRef: '' };
}

function blankForm(): FormState {
  return {
    title: '',
    questionType: 'mcq_single',
    difficulty: 'intermediate',
    points: '1',
    partialCredit: false,
    explanation: '',
    publish: true,
    changeSummary: '',
    stem: '',
    options: [blankOption(), blankOption(), blankOption(), blankOption()],
    isTrue: true,
    blankAnswers: {},
    essayPrompt: '',
    wordLimit: '',
    passage: '',
    passagePrompt: '',
    subQuestions: [''],
    orderingItems: [
      { id: uid('item'), text: '' },
      { id: uid('item'), text: '' },
      { id: uid('item'), text: '' },
    ],
    matchingPairs: [
      { leftId: uid('left'), left: '', rightId: uid('right'), right: '' },
      { leftId: uid('left'), left: '', rightId: uid('right'), right: '' },
    ],
    infoBody: '',
  };
}

function latestVersion(question: Question): QuestionVersion | null {
  if (!question.versions || question.versions.length === 0) return null;
  return [...question.versions].sort(
    (a, b) => b.version_number - a.version_number,
  )[0];
}

function formFromQuestion(question: Question): FormState {
  const form = blankForm();
  form.title = question.title;
  form.questionType = question.question_type;
  form.difficulty = question.difficulty;
  form.publish = question.status === 'published';

  const version = latestVersion(question);
  if (!version) return form;
  const content = asRecord(version.content);
  const key = asRecord(version.answer_key?.correct_answer);
  form.points = String(Number(version.points) || 0);
  form.partialCredit = version.partial_credit;
  form.explanation = version.answer_key?.explanation ?? '';

  // Scenario text, when stored separately, folds back into the stem.
  const scenario = asString(content.scenario).trim();
  const stem = asString(content.stem);
  form.stem = scenario ? `${scenario}\n\n${stem}` : stem;

  const correctIds = new Set<string>();
  if (key.selected_option_id != null) correctIds.add(String(key.selected_option_id));
  for (const id of asArray(key.selected_option_ids)) correctIds.add(String(id));
  const options = asArray(content.options).map((raw) => {
    const option = asRecord(raw);
    const id = asString(option.id) || uid('opt');
    return {
      id,
      text: asString(option.text),
      isCorrect: option.is_correct === true || correctIds.has(id),
      regulationRef: asString(option.regulation_ref),
    };
  });
  if (options.length > 0) form.options = options;

  form.isTrue =
    typeof content.is_true === 'boolean'
      ? content.is_true
      : typeof key.answer === 'boolean'
        ? key.answer
        : true;

  if (question.question_type === 'fill_blank') {
    form.stem = asString(content.stem_with_blanks) || form.stem;
    const accepted =
      asArray(content.acceptable_answers).length > 0
        ? asArray(content.acceptable_answers)
        : asArray(key.answers);
    const byBlank: Record<number, string[]> = {};
    for (const raw of accepted) {
      const entry = asRecord(raw);
      const index = Number(entry.blank_index ?? 0);
      const text = asString(entry.text);
      if (!Number.isNaN(index) && text) {
        byBlank[index] = [...(byBlank[index] ?? []), text];
      }
    }
    form.blankAnswers = byBlank;
  }

  form.essayPrompt = asString(content.prompt);
  form.wordLimit =
    content.word_limit != null ? String(content.word_limit) : '';
  form.passage = asString(content.passage);
  form.passagePrompt = asString(content.prompt);
  const subQuestions = asArray(content.sub_questions).map((raw) =>
    typeof raw === 'string' ? raw : asString(asRecord(raw).stem),
  );
  if (subQuestions.length > 0) form.subQuestions = subQuestions;

  const items = asArray(content.items)
    .map((raw) => asRecord(raw))
    .sort(
      (a, b) =>
        Number(a.correct_position ?? 0) - Number(b.correct_position ?? 0),
    )
    .map((item) => ({
      id: asString(item.id) || uid('item'),
      text: asString(item.text),
    }));
  if (items.length > 0) form.orderingItems = items;

  const pairs = asArray(content.pairs).map((raw) => {
    const pair = asRecord(raw);
    return {
      leftId: asString(pair.left_id) || uid('left'),
      left: asString(pair.left),
      rightId: asString(pair.right_id) || uid('right'),
      right: asString(pair.right),
    };
  });
  if (pairs.length > 0) form.matchingPairs = pairs;

  form.infoBody = asString(content.body);
  return form;
}

/** Blank indices referenced by {{n}} placeholders, ascending. */
function blankIndices(stem: string): number[] {
  const found = new Set<number>();
  for (const match of stem.matchAll(/\{\{\s*(\d+)\s*\}\}/g)) {
    found.add(Number(match[1]));
  }
  return [...found].sort((a, b) => a - b);
}

// ── Validation + payload ─────────────────────────────────────────────

type Translate = (
  key: string,
  options?: { defaultValue?: string; [name: string]: unknown },
) => string;

function validate(form: FormState, t: Translate): Record<string, string> {
  const errors: Record<string, string> = {};
  const required = t('questionBank.required', { defaultValue: 'This field is required.' });

  if (!form.title.trim()) errors.title = required;

  if (form.questionType !== 'informationitem') {
    const points = Number(form.points);
    if (form.points.trim() === '' || Number.isNaN(points) || points < 0) {
      errors.points = t('questionBank.pointsInvalid', {
        defaultValue: 'Points must be a number of 0 or more.',
      });
    }
  }

  const type = form.questionType;
  if (SINGLE_SELECT_TYPES.includes(type) || type === 'mcq_multi') {
    if (!form.stem.trim()) errors.stem = required;
    if (form.options.length < 2) {
      errors.options = t('questionBank.optionsMin', {
        defaultValue: 'Add at least two options.',
      });
    } else if (form.options.some((option) => !option.text.trim())) {
      errors.options = t('questionBank.optionsEmpty', {
        defaultValue: 'Every option needs text (or remove it).',
      });
    }
    const correctCount = form.options.filter((o) => o.isCorrect).length;
    if (type === 'mcq_multi' && correctCount < 1) {
      errors.correct = t('questionBank.correctMulti', {
        defaultValue: 'Mark at least one option as correct.',
      });
    } else if (type !== 'mcq_multi' && correctCount !== 1) {
      errors.correct = t('questionBank.correctSingle', {
        defaultValue: 'Mark exactly one option as correct.',
      });
    }
  } else if (type === 'true_false') {
    if (!form.stem.trim()) errors.stem = required;
  } else if (type === 'fill_blank') {
    if (!form.stem.trim()) {
      errors.stem = required;
    } else {
      const indices = blankIndices(form.stem);
      if (indices.length === 0) {
        errors.stem = t('questionBank.blanksMissing', {
          defaultValue: 'Mark each blank with a placeholder such as {{0}}, {{1}}.',
        });
      } else if (
        indices.some(
          (index) =>
            !(form.blankAnswers[index] ?? []).some((v) => v.trim()),
        )
      ) {
        errors.blanks = t('questionBank.blanksAnswers', {
          defaultValue: 'Every blank needs at least one accepted answer.',
        });
      }
    }
  } else if (type === 'essay') {
    if (!form.essayPrompt.trim()) errors.prompt = required;
    if (form.wordLimit.trim() !== '') {
      const limit = Number(form.wordLimit);
      if (!Number.isInteger(limit) || limit <= 0) {
        errors.wordLimit = t('questionBank.wordLimitInvalid', {
          defaultValue: 'Word limit must be a positive whole number.',
        });
      }
    }
  } else if (type === 'passage_based') {
    if (!form.passage.trim()) errors.passage = required;
    if (!form.passagePrompt.trim()) errors.passagePrompt = required;
    if (form.subQuestions.some((q) => q.trim() === '')) {
      errors.subQuestions = t('questionBank.subQuestionsEmpty', {
        defaultValue: 'Every sub-question needs text (or remove it).',
      });
    }
  } else if (type === 'ordering') {
    if (!form.stem.trim()) errors.stem = required;
    if (form.orderingItems.length < 2) {
      errors.ordering = t('questionBank.orderingMin', {
        defaultValue: 'Add at least two items.',
      });
    } else if (form.orderingItems.some((item) => !item.text.trim())) {
      errors.ordering = t('questionBank.orderingEmpty', {
        defaultValue: 'Every item needs text (or remove it).',
      });
    }
  } else if (type === 'matching') {
    if (!form.stem.trim()) errors.stem = required;
    if (form.matchingPairs.length < 2) {
      errors.matching = t('questionBank.matchingMin', {
        defaultValue: 'Add at least two pairs.',
      });
    } else if (
      form.matchingPairs.some((p) => !p.left.trim() || !p.right.trim())
    ) {
      errors.matching = t('questionBank.matchingEmpty', {
        defaultValue: 'Both sides of every pair need text (or remove the pair).',
      });
    }
  } else if (type === 'informationitem') {
    if (!form.stem.trim()) errors.stem = required;
    if (!form.infoBody.trim()) errors.body = required;
  }
  return errors;
}

function buildPayload(
  form: FormState,
  categoriesIds: number[] | undefined,
): QuestionWritePayload {
  const type = form.questionType;
  let content: Record<string, unknown> = {};
  let correctAnswer: Record<string, unknown> | null = null;

  if (SINGLE_SELECT_TYPES.includes(type) || type === 'mcq_multi') {
    content = {
      stem: form.stem.trim(),
      options: form.options.map((option) => ({
        id: option.id,
        text: option.text.trim(),
        is_correct: option.isCorrect,
        ...(type === 'regulatory_interpretation' &&
        option.regulationRef.trim()
          ? { regulation_ref: option.regulationRef.trim() }
          : {}),
      })),
    };
    const correct = form.options.filter((o) => o.isCorrect);
    correctAnswer =
      type === 'mcq_multi'
        ? { selected_option_ids: correct.map((o) => o.id) }
        : { selected_option_id: correct[0]?.id };
  } else if (type === 'true_false') {
    content = { stem: form.stem.trim(), is_true: form.isTrue };
    correctAnswer = { answer: form.isTrue };
  } else if (type === 'fill_blank') {
    const answers = blankIndices(form.stem).flatMap((index) =>
      (form.blankAnswers[index] ?? [])
        .map((text) => text.trim())
        .filter(Boolean)
        .map((text) => ({ blank_index: index, text })),
    );
    content = {
      stem_with_blanks: form.stem.trim(),
      acceptable_answers: answers,
    };
    correctAnswer = { answers };
  } else if (type === 'essay') {
    content = {
      prompt: form.essayPrompt.trim(),
      ...(form.wordLimit.trim()
        ? { word_limit: Number(form.wordLimit) }
        : {}),
    };
  } else if (type === 'passage_based') {
    content = {
      passage: form.passage.trim(),
      prompt: form.passagePrompt.trim(),
      sub_questions: form.subQuestions
        .map((stem) => stem.trim())
        .filter(Boolean)
        .map((stem) => ({ stem })),
    };
  } else if (type === 'ordering') {
    content = {
      stem: form.stem.trim(),
      items: form.orderingItems.map((item, index) => ({
        id: item.id,
        text: item.text.trim(),
        correct_position: index,
      })),
    };
    correctAnswer = {
      ordered_item_ids: form.orderingItems.map((item) => item.id),
    };
  } else if (type === 'matching') {
    content = {
      stem: form.stem.trim(),
      pairs: form.matchingPairs.map((pair) => ({
        left_id: pair.leftId,
        left: pair.left.trim(),
        right_id: pair.rightId,
        right: pair.right.trim(),
      })),
    };
    correctAnswer = {
      pairs: form.matchingPairs.map((pair) => ({
        left_id: pair.leftId,
        right_id: pair.rightId,
      })),
    };
  } else if (type === 'informationitem') {
    content = { stem: form.stem.trim(), body: form.infoBody.trim() };
  }

  const explanation = form.explanation.trim();
  return {
    title: form.title.trim(),
    question_type: type,
    difficulty: form.difficulty,
    ...(categoriesIds !== undefined
      ? { categories_ids: categoriesIds }
      : {}),
    content,
    points:
      type === 'informationitem' ? '0' : String(Number(form.points) || 0),
    partial_credit: type === 'mcq_multi' ? form.partialCredit : false,
    // Manually-marked types carry no key; an empty key object is sent
    // only so marking guidance in `explanation` is persisted with the
    // version (the backend stores explanation on the answer key row).
    correct_answer:
      correctAnswer ?? (explanation ? {} : null),
    explanation,
    change_summary: form.changeSummary.trim(),
    publish_question: form.publish,
  };
}

// ── Editor dialog ────────────────────────────────────────────────────

export function QuestionEditor({
  open,
  onClose,
  bankId = null,
  questionId = null,
  onSaved,
}: QuestionEditorProps) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const isEdit = questionId != null;

  const [form, setForm] = useState<FormState>(blankForm);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const hydratedFor = useRef<string | null>(null);

  const detailQuery = useQuery({
    queryKey: ['question', questionId],
    queryFn: async () => (await questionsApi.get(questionId as number)).data,
    enabled: open && isEdit,
  });
  const existing = detailQuery.data ?? null;

  // Fresh form each time the dialog opens; hydrate once per question so a
  // background refetch never overwrites in-progress edits.
  useEffect(() => {
    if (!open) {
      hydratedFor.current = null;
      return;
    }
    if (!isEdit && hydratedFor.current !== 'new') {
      hydratedFor.current = 'new';
      setForm(blankForm());
      setErrors({});
    }
  }, [open, isEdit]);

  useEffect(() => {
    if (open && isEdit && existing && hydratedFor.current !== `q-${existing.id}`) {
      hydratedFor.current = `q-${existing.id}`;
      setForm(formFromQuestion(existing));
      setErrors({});
    }
  }, [open, isEdit, existing]);

  const update = (patch: Partial<FormState>) =>
    setForm((current) => ({ ...current, ...patch }));

  const save = useMutation({
    mutationFn: (payload: QuestionWritePayload) =>
      isEdit
        ? questionsApi.update(questionId as number, payload)
        : questionsApi.create(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['questions'] });
      queryClient.invalidateQueries({ queryKey: ['question-banks'] });
      if (isEdit) {
        queryClient.invalidateQueries({ queryKey: ['question', questionId] });
      }
      toast(
        isEdit
          ? t('questionBank.questionSaved', {
              defaultValue: 'Question saved as a new version.',
            })
          : t('questionBank.questionCreated', {
              defaultValue: 'Question created.',
            }),
        'success',
      );
      onSaved?.();
      onClose();
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('questionBank.questionSaveFailed', {
            defaultValue: 'Could not save the question.',
          }),
        ),
        'error',
      ),
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    const found = validate(form, t as unknown as Translate);
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    const categoriesIds =
      bankId != null
        ? [bankId]
        : isEdit
          ? (existing?.categories ?? undefined)
          : undefined;
    save.mutate(buildPayload(form, categoriesIds));
  };

  const versions = useMemo(
    () =>
      existing
        ? [...existing.versions].sort(
            (a, b) => b.version_number - a.version_number,
          )
        : [],
    [existing],
  );

  const type = form.questionType;
  const isOptionType = SINGLE_SELECT_TYPES.includes(type) || type === 'mcq_multi';
  const blanks = type === 'fill_blank' ? blankIndices(form.stem) : [];

  const fieldError = (key: string) =>
    errors[key] ? (
      <span className="mt-1 block text-xs text-danger-700">{errors[key]}</span>
    ) : null;

  const stemLabel =
    type === 'fill_blank'
      ? t('questionBank.stemWithBlanksLabel', {
          defaultValue: 'Question text — mark blanks as {{0}}, {{1}}, …',
        })
      : type === 'flight_scenario' || type === 'simulator_scenario'
        ? t('questionBank.scenarioStemLabel', {
            defaultValue: 'Scenario and question',
          })
        : t('questionBank.stemLabel', { defaultValue: 'Question text' });

  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title={
        isEdit
          ? t('questionBank.editQuestion', { defaultValue: 'Edit question' })
          : t('questionBank.newQuestion', { defaultValue: 'New question' })
      }
    >
      {isEdit && detailQuery.isLoading ? (
        <p className="text-sm text-neutral-500">
          {t('questionBank.loadingQuestion', { defaultValue: 'Loading question…' })}
        </p>
      ) : isEdit && detailQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error')}</p>
      ) : (
        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          {isEdit && existing ? (
            <div className="rounded border border-neutral-200 bg-neutral-50 p-3 text-xs text-neutral-600">
              <p>
                {t('questionBank.currentVersion', {
                  version: existing.current_version_number,
                  defaultValue: 'Current version: v{{version}}.',
                })}{' '}
                {t('questionBank.newVersionNote', {
                  defaultValue:
                    'Saving creates a new version; attempts already started keep the version they were frozen on.',
                })}
              </p>
            </div>
          ) : null}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block text-xs text-neutral-600 sm:col-span-2">
              {t('questionBank.titleLabel', { defaultValue: 'Title' })}
              <input
                value={form.title}
                onChange={(e) => update({ title: e.target.value })}
                maxLength={255}
                className="input mt-1 w-full text-sm"
              />
              {fieldError('title')}
            </label>
            <label className="block text-xs text-neutral-600">
              {t('questionBank.typeLabel', { defaultValue: 'Question type' })}
              <select
                value={type}
                disabled={isEdit}
                onChange={(e) =>
                  update({ questionType: e.target.value as QuestionType })
                }
                className="input mt-1 w-full text-sm disabled:opacity-60"
              >
                {QUESTION_TYPE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {t(option.labelKey, { defaultValue: option.defaultLabel })}
                  </option>
                ))}
              </select>
              {isEdit ? (
                <span className="mt-1 block text-[11px] text-neutral-500">
                  {t('questionBank.typeLocked', {
                    defaultValue: 'The type cannot change after creation.',
                  })}
                </span>
              ) : null}
            </label>
            <label className="block text-xs text-neutral-600">
              {t('questionBank.difficultyLabel', { defaultValue: 'Difficulty' })}
              <select
                value={form.difficulty}
                onChange={(e) =>
                  update({
                    difficulty: e.target.value as Question['difficulty'],
                  })
                }
                className="input mt-1 w-full text-sm"
              >
                {DIFFICULTIES.map((difficulty) => (
                  <option key={difficulty.value} value={difficulty.value}>
                    {t(`questionBank.difficulty.${difficulty.value}`, {
                      defaultValue: difficulty.defaultLabel,
                    })}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-xs text-neutral-600">
              {t('questionBank.pointsLabel', { defaultValue: 'Points' })}
              <input
                type="number"
                min="0"
                step="any"
                value={type === 'informationitem' ? '0' : form.points}
                disabled={type === 'informationitem'}
                onChange={(e) => update({ points: e.target.value })}
                className="input mt-1 w-full text-sm disabled:opacity-60"
              />
              {fieldError('points')}
            </label>
            <div className="flex flex-wrap items-end gap-x-4 gap-y-2 pb-1">
              {type === 'mcq_multi' ? (
                <label className="flex items-center gap-2 text-xs text-neutral-700">
                  <input
                    type="checkbox"
                    checked={form.partialCredit}
                    onChange={(e) =>
                      update({ partialCredit: e.target.checked })
                    }
                  />
                  {t('questionBank.partialCreditLabel', {
                    defaultValue: 'Partial credit',
                  })}
                </label>
              ) : null}
              <label className="flex items-center gap-2 text-xs text-neutral-700">
                <input
                  type="checkbox"
                  checked={form.publish}
                  onChange={(e) => update({ publish: e.target.checked })}
                />
                {t('questionBank.publishLabel', {
                  defaultValue: 'Publish (ready to use in tests)',
                })}
              </label>
            </div>
          </div>

          {/* ── Type-specific editors ── */}
          {isOptionType || type === 'true_false' || type === 'fill_blank' ||
          type === 'ordering' || type === 'matching' ||
          type === 'informationitem' ? (
            <label className="block text-xs text-neutral-600">
              {stemLabel}
              <textarea
                value={form.stem}
                onChange={(e) => update({ stem: e.target.value })}
                rows={type === 'fill_blank' ? 3 : 4}
                className="input mt-1 w-full text-sm"
              />
              {fieldError('stem')}
            </label>
          ) : null}

          {isOptionType ? (
            <fieldset className="space-y-2">
              <legend className="text-xs font-medium text-neutral-700">
                {t('questionBank.optionsLabel', {
                  defaultValue:
                    type === 'mcq_multi'
                      ? 'Options — tick every correct answer'
                      : 'Options — select the correct answer',
                })}
              </legend>
              {form.options.map((option, index) => (
                <div key={option.id} className="flex items-start gap-2">
                  <input
                    type={type === 'mcq_multi' ? 'checkbox' : 'radio'}
                    name="correct-option"
                    checked={option.isCorrect}
                    aria-label={t('questionBank.markCorrect', {
                      defaultValue: 'Mark as correct',
                    })}
                    onChange={(e) =>
                      update({
                        options: form.options.map((o) =>
                          o.id === option.id
                            ? { ...o, isCorrect: e.target.checked }
                            : type === 'mcq_multi'
                              ? o
                              : { ...o, isCorrect: false },
                        ),
                      })
                    }
                    className="mt-2.5"
                  />
                  <div className="min-w-0 flex-1 space-y-1">
                    <input
                      value={option.text}
                      placeholder={t('questionBank.optionPlaceholder', {
                        count: index + 1,
                        defaultValue: 'Option {{count}}',
                      })}
                      onChange={(e) =>
                        update({
                          options: form.options.map((o) =>
                            o.id === option.id
                              ? { ...o, text: e.target.value }
                              : o,
                          ),
                        })
                      }
                      className="input w-full text-sm"
                    />
                    {type === 'regulatory_interpretation' ? (
                      <input
                        value={option.regulationRef}
                        placeholder={t('questionBank.regulationRefPlaceholder', {
                          defaultValue: 'Regulation reference (e.g. DGR 7.3.1)',
                        })}
                        onChange={(e) =>
                          update({
                            options: form.options.map((o) =>
                              o.id === option.id
                                ? { ...o, regulationRef: e.target.value }
                                : o,
                            ),
                          })
                        }
                        className="input w-full text-xs"
                      />
                    ) : null}
                  </div>
                  <button
                    type="button"
                    disabled={form.options.length <= 2}
                    onClick={() =>
                      update({
                        options: form.options.filter((o) => o.id !== option.id),
                      })
                    }
                    className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                  >
                    {t('common.remove', { defaultValue: 'Remove' })}
                  </button>
                </div>
              ))}
              {fieldError('options')}
              {fieldError('correct')}
              <button
                type="button"
                onClick={() =>
                  update({ options: [...form.options, blankOption()] })
                }
                className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
              >
                {t('questionBank.addOption', { defaultValue: 'Add option' })}
              </button>
            </fieldset>
          ) : null}

          {type === 'true_false' ? (
            <fieldset className="space-y-1">
              <legend className="text-xs font-medium text-neutral-700">
                {t('questionBank.correctAnswerLabel', {
                  defaultValue: 'Correct answer',
                })}
              </legend>
              <div className="flex gap-4">
                {[true, false].map((value) => (
                  <label
                    key={String(value)}
                    className="flex items-center gap-2 text-sm text-neutral-700"
                  >
                    <input
                      type="radio"
                      name="true-false"
                      checked={form.isTrue === value}
                      onChange={() => update({ isTrue: value })}
                    />
                    {value
                      ? t('questionBank.trueLabel', { defaultValue: 'True' })
                      : t('questionBank.falseLabel', { defaultValue: 'False' })}
                  </label>
                ))}
              </div>
            </fieldset>
          ) : null}

          {type === 'fill_blank' ? (
            <div className="space-y-3">
              {blanks.length === 0 ? (
                <p className="text-xs text-neutral-500">
                  {t('questionBank.blanksHint', {
                    defaultValue:
                      'Add placeholders such as {{0}} and {{1}} to the question text; an accepted-answers box appears for each blank.',
                  })}
                </p>
              ) : (
                blanks.map((index) => {
                  const variants = form.blankAnswers[index] ?? [''];
                  const setVariants = (next: string[]) =>
                    update({
                      blankAnswers: { ...form.blankAnswers, [index]: next },
                    });
                  return (
                    <fieldset key={index} className="space-y-1">
                      <legend className="text-xs font-medium text-neutral-700">
                        {t('questionBank.blankLabel', {
                          index,
                          defaultValue: 'Blank {{index}} — accepted answers',
                        })}
                      </legend>
                      {variants.map((variant, variantIndex) => (
                        <div key={variantIndex} className="flex gap-2">
                          <input
                            value={variant}
                            onChange={(e) =>
                              setVariants(
                                variants.map((v, i) =>
                                  i === variantIndex ? e.target.value : v,
                                ),
                              )
                            }
                            className="input min-w-0 flex-1 text-sm"
                          />
                          <button
                            type="button"
                            disabled={variants.length <= 1}
                            onClick={() =>
                              setVariants(
                                variants.filter((_, i) => i !== variantIndex),
                              )
                            }
                            className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                          >
                            {t('common.remove', { defaultValue: 'Remove' })}
                          </button>
                        </div>
                      ))}
                      <button
                        type="button"
                        onClick={() => setVariants([...variants, ''])}
                        className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
                      >
                        {t('questionBank.addVariant', {
                          defaultValue: 'Add accepted variant',
                        })}
                      </button>
                    </fieldset>
                  );
                })
              )}
              {fieldError('blanks')}
            </div>
          ) : null}

          {type === 'essay' ? (
            <div className="space-y-3">
              <label className="block text-xs text-neutral-600">
                {t('questionBank.essayPromptLabel', { defaultValue: 'Prompt' })}
                <textarea
                  value={form.essayPrompt}
                  onChange={(e) => update({ essayPrompt: e.target.value })}
                  rows={5}
                  className="input mt-1 w-full text-sm"
                />
                {fieldError('prompt')}
              </label>
              <label className="block max-w-[12rem] text-xs text-neutral-600">
                {t('questionBank.wordLimitLabel', {
                  defaultValue: 'Word limit (optional)',
                })}
                <input
                  type="number"
                  min="1"
                  step="1"
                  value={form.wordLimit}
                  onChange={(e) => update({ wordLimit: e.target.value })}
                  className="input mt-1 w-full text-sm"
                />
                {fieldError('wordLimit')}
              </label>
            </div>
          ) : null}

          {type === 'passage_based' ? (
            <div className="space-y-3">
              <label className="block text-xs text-neutral-600">
                {t('questionBank.passageLabel', { defaultValue: 'Passage' })}
                <textarea
                  value={form.passage}
                  onChange={(e) => update({ passage: e.target.value })}
                  rows={6}
                  className="input mt-1 w-full text-sm"
                />
                {fieldError('passage')}
              </label>
              <label className="block text-xs text-neutral-600">
                {t('questionBank.passagePromptLabel', {
                  defaultValue: 'Task / prompt',
                })}
                <textarea
                  value={form.passagePrompt}
                  onChange={(e) =>
                    update({ passagePrompt: e.target.value })
                  }
                  rows={3}
                  className="input mt-1 w-full text-sm"
                />
                {fieldError('passagePrompt')}
              </label>
              <fieldset className="space-y-2">
                <legend className="text-xs font-medium text-neutral-700">
                  {t('questionBank.subQuestionsLabel', {
                    defaultValue: 'Sub-questions (answered in one response)',
                  })}
                </legend>
                {form.subQuestions.map((subQuestion, index) => (
                  <div key={index} className="flex gap-2">
                    <input
                      value={subQuestion}
                      placeholder={t('questionBank.subQuestionPlaceholder', {
                        count: index + 1,
                        defaultValue: 'Sub-question {{count}}',
                      })}
                      onChange={(e) =>
                        update({
                          subQuestions: form.subQuestions.map((q, i) =>
                            i === index ? e.target.value : q,
                          ),
                        })
                      }
                      className="input min-w-0 flex-1 text-sm"
                    />
                    <button
                      type="button"
                      onClick={() =>
                        update({
                          subQuestions: form.subQuestions.filter(
                            (_, i) => i !== index,
                          ),
                        })
                      }
                      className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
                    >
                      {t('common.remove', { defaultValue: 'Remove' })}
                    </button>
                  </div>
                ))}
                {fieldError('subQuestions')}
                <button
                  type="button"
                  onClick={() =>
                    update({ subQuestions: [...form.subQuestions, ''] })
                  }
                  className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
                >
                  {t('questionBank.addSubQuestion', {
                    defaultValue: 'Add sub-question',
                  })}
                </button>
              </fieldset>
            </div>
          ) : null}

          {type === 'ordering' ? (
            <fieldset className="space-y-2">
              <legend className="text-xs font-medium text-neutral-700">
                {t('questionBank.orderingLabel', {
                  defaultValue: 'Items, in the correct order',
                })}
              </legend>
              {form.orderingItems.map((item, index) => {
                const move = (delta: number) => {
                  const next = [...form.orderingItems];
                  const target = index + delta;
                  if (target < 0 || target >= next.length) return;
                  [next[index], next[target]] = [next[target], next[index]];
                  update({ orderingItems: next });
                };
                return (
                  <div key={item.id} className="flex items-center gap-2">
                    <span className="w-6 shrink-0 text-center text-xs text-neutral-500">
                      {index + 1}.
                    </span>
                    <input
                      value={item.text}
                      onChange={(e) =>
                        update({
                          orderingItems: form.orderingItems.map((row) =>
                            row.id === item.id
                              ? { ...row, text: e.target.value }
                              : row,
                          ),
                        })
                      }
                      className="input min-w-0 flex-1 text-sm"
                    />
                    <button
                      type="button"
                      disabled={index === 0}
                      onClick={() => move(-1)}
                      aria-label={t('questionBank.moveUp', {
                        defaultValue: 'Move up',
                      })}
                      className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      disabled={index === form.orderingItems.length - 1}
                      onClick={() => move(1)}
                      aria-label={t('questionBank.moveDown', {
                        defaultValue: 'Move down',
                      })}
                      className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                    >
                      ↓
                    </button>
                    <button
                      type="button"
                      disabled={form.orderingItems.length <= 2}
                      onClick={() =>
                        update({
                          orderingItems: form.orderingItems.filter(
                            (row) => row.id !== item.id,
                          ),
                        })
                      }
                      className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                    >
                      {t('common.remove', { defaultValue: 'Remove' })}
                    </button>
                  </div>
                );
              })}
              {fieldError('ordering')}
              <button
                type="button"
                onClick={() =>
                  update({
                    orderingItems: [
                      ...form.orderingItems,
                      { id: uid('item'), text: '' },
                    ],
                  })
                }
                className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
              >
                {t('questionBank.addItem', { defaultValue: 'Add item' })}
              </button>
            </fieldset>
          ) : null}

          {type === 'matching' ? (
            <fieldset className="space-y-2">
              <legend className="text-xs font-medium text-neutral-700">
                {t('questionBank.matchingLabel', {
                  defaultValue: 'Matching pairs (left matches right)',
                })}
              </legend>
              {form.matchingPairs.map((pair) => (
                <div key={pair.leftId} className="flex items-center gap-2">
                  <input
                    value={pair.left}
                    placeholder={t('questionBank.matchingLeft', {
                      defaultValue: 'Left',
                    })}
                    onChange={(e) =>
                      update({
                        matchingPairs: form.matchingPairs.map((row) =>
                          row.leftId === pair.leftId
                            ? { ...row, left: e.target.value }
                            : row,
                        ),
                      })
                    }
                    className="input min-w-0 flex-1 text-sm"
                  />
                  <span className="shrink-0 text-neutral-400">→</span>
                  <input
                    value={pair.right}
                    placeholder={t('questionBank.matchingRight', {
                      defaultValue: 'Right',
                    })}
                    onChange={(e) =>
                      update({
                        matchingPairs: form.matchingPairs.map((row) =>
                          row.leftId === pair.leftId
                            ? { ...row, right: e.target.value }
                            : row,
                        ),
                      })
                    }
                    className="input min-w-0 flex-1 text-sm"
                  />
                  <button
                    type="button"
                    disabled={form.matchingPairs.length <= 2}
                    onClick={() =>
                      update({
                        matchingPairs: form.matchingPairs.filter(
                          (row) => row.leftId !== pair.leftId,
                        ),
                      })
                    }
                    className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
                  >
                    {t('common.remove', { defaultValue: 'Remove' })}
                  </button>
                </div>
              ))}
              {fieldError('matching')}
              <button
                type="button"
                onClick={() =>
                  update({
                    matchingPairs: [
                      ...form.matchingPairs,
                      {
                        leftId: uid('left'),
                        left: '',
                        rightId: uid('right'),
                        right: '',
                      },
                    ],
                  })
                }
                className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
              >
                {t('questionBank.addPair', { defaultValue: 'Add pair' })}
              </button>
            </fieldset>
          ) : null}

          {type === 'informationitem' ? (
            <label className="block text-xs text-neutral-600">
              {t('questionBank.infoBodyLabel', {
                defaultValue: 'Information shown to learners',
              })}
              <textarea
                value={form.infoBody}
                onChange={(e) => update({ infoBody: e.target.value })}
                rows={6}
                className="input mt-1 w-full text-sm"
              />
              {fieldError('body')}
            </label>
          ) : null}

          <label className="block text-xs text-neutral-600">
            {type === 'essay' || type === 'passage_based'
              ? t('questionBank.markingGuidanceLabel', {
                  defaultValue: 'Marking guidance (for markers)',
                })
              : t('questionBank.explanationLabel', {
                  defaultValue: 'Explanation (shown in review)',
                })}
            <textarea
              value={form.explanation}
              onChange={(e) => update({ explanation: e.target.value })}
              rows={3}
              className="input mt-1 w-full text-sm"
            />
          </label>

          {isEdit ? (
            <label className="block text-xs text-neutral-600">
              {t('questionBank.changeSummaryLabel', {
                defaultValue: 'Change summary (optional)',
              })}
              <input
                value={form.changeSummary}
                onChange={(e) => update({ changeSummary: e.target.value })}
                maxLength={255}
                className="input mt-1 w-full text-sm"
              />
            </label>
          ) : null}

          {isEdit && versions.length > 0 ? (
            <div>
              <h3 className="text-xs font-medium text-neutral-700">
                {t('questionBank.versionHistory', {
                  defaultValue: 'Version history',
                })}
              </h3>
              <ul className="mt-1 divide-y divide-neutral-100 rounded border border-neutral-200">
                {versions.map((version) => {
                  const status = (
                    version as QuestionVersion & { status?: string }
                  ).status;
                  return (
                    <li
                      key={version.id}
                      className="flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3 py-1.5 text-xs text-neutral-600"
                    >
                      <span className="font-medium text-neutral-800">
                        v{version.version_number}
                      </span>
                      {status ? (
                        <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px]">
                          {status}
                        </span>
                      ) : null}
                      <span>
                        {t('questionBank.versionPoints', {
                          points: String(Number(version.points) || 0),
                          defaultValue: '{{points}} point(s)',
                        })}
                      </span>
                      {version.change_summary ? (
                        <span className="min-w-0 truncate">
                          {version.change_summary}
                        </span>
                      ) : null}
                      {version.published_at ? (
                        <span className="text-neutral-400">
                          {new Date(version.published_at).toLocaleString()}
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </div>
          ) : null}

          <div className="flex items-center gap-2 border-t border-neutral-100 pt-3">
            <button
              type="submit"
              disabled={save.isPending}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {save.isPending
                ? t('common.saving', { defaultValue: 'Saving…' })
                : isEdit
                  ? t('questionBank.saveNewVersion', {
                      defaultValue: 'Save as new version',
                    })
                  : t('questionBank.createQuestion', {
                      defaultValue: 'Create question',
                    })}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}

export default QuestionEditor;
