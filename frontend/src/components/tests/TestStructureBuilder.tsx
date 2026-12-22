import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  assessmentSlotsApi,
  questionCategoriesApi,
  questionSetReferencesApi,
  questionsApi,
} from '@/api/assessment';
import { unpackList } from '@/api/pagination';
import { Modal } from '@/components/Modal';
import { useToast } from '@/hooks/useToast';
import type {
  Assessment,
  AssessmentSlot,
  QuestionCategory,
  QuestionListEntry,
  QuestionSetReference,
  QuestionType,
} from '@/types/assessment';

/**
 * Test structure builder: an ordered list of AssessmentSlots.
 *
 * A slot is either a specific question version, or a random pool draw
 * (QuestionSetReference against a question bank / category, optionally
 * filtered by question type). When any slots exist, delivery ignores
 * sections entirely — slots are the structure.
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

const QUESTION_TYPES: QuestionType[] = [
  'mcq_single',
  'mcq_multi',
  'true_false',
  'fill_blank',
  'essay',
  'passage_based',
  'ordering',
  'matching',
  'flight_scenario',
  'simulator_scenario',
  'regulatory_interpretation',
  'informationitem',
  'calculated_formula',
  'calculated_numeric',
  'hotspot',
  'jumbled_sentence',
];

export function TestStructureBuilder({
  assessment,
  onClose,
}: {
  assessment: Assessment;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [panel, setPanel] = useState<'none' | 'direct' | 'pool'>('none');

  const slotsKey = ['test-slots', assessment.id];
  const slotsQuery = useQuery({
    queryKey: slotsKey,
    queryFn: async () =>
      unpackList((await assessmentSlotsApi.list(assessment.id)).data),
  });
  const slots = useMemo(
    () =>
      [...(slotsQuery.data ?? [])].sort(
        (a, b) => a.sort_order - b.sort_order || a.slot_number - b.slot_number,
      ),
    [slotsQuery.data],
  );

  const categoriesQuery = useQuery({
    queryKey: ['question-categories', 'structure-builder'],
    queryFn: async () =>
      unpackList(
        (await questionCategoriesApi.list({ page_size: '200' })).data,
      ) as QuestionCategory[],
  });
  const categories = categoriesQuery.data ?? [];

  const referencesQuery = useQuery({
    queryKey: ['question-set-references'],
    queryFn: async () =>
      unpackList((await questionSetReferencesApi.list()).data),
  });
  const references = referencesQuery.data ?? [];

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: slotsKey });
    queryClient.invalidateQueries({ queryKey: ['question-set-references'] });
    queryClient.invalidateQueries({ queryKey: ['tests'] });
  };

  const nextSlotNumber =
    slots.reduce((max, slot) => Math.max(max, slot.slot_number), 0) + 1;
  const nextSortOrder =
    slots.reduce((max, slot) => Math.max(max, slot.sort_order), -1) + 1;

  const totalPoints = slots.reduce((sum, slot) => {
    const mark = Number(slot.max_mark ?? 0);
    if (Number.isNaN(mark)) return sum;
    return slot.reference_mode === 'random'
      ? sum + mark * (slot.random_count ?? 0)
      : sum + mark;
  }, 0);
  const totalQuestions = slots.reduce(
    (sum, slot) =>
      sum + (slot.reference_mode === 'random' ? (slot.random_count ?? 0) : 1),
    0,
  );

  const fail = (error: unknown) =>
    toast(
      errorDetail(
        error,
        t('tests.structureFailed', {
          defaultValue: 'Could not update the test structure.',
        }),
      ),
      'error',
    );

  const removeSlot = useMutation({
    mutationFn: (slot: AssessmentSlot) => assessmentSlotsApi.delete(slot.id),
    onSuccess: () => {
      invalidate();
      toast(t('tests.slotRemoved', { defaultValue: 'Question removed.' }), 'success');
    },
    onError: fail,
  });

  const updateSlot = useMutation({
    mutationFn: ({ id, data }: { id: number; data: Partial<AssessmentSlot> }) =>
      assessmentSlotsApi.update(id, data),
    onSuccess: () => {
      invalidate();
      toast(t('tests.slotSaved', { defaultValue: 'Saved.' }), 'success');
    },
    onError: fail,
  });

  const moveSlot = useMutation({
    mutationFn: async ({
      slot,
      neighbour,
    }: {
      slot: AssessmentSlot;
      neighbour: AssessmentSlot;
    }) => {
      // Swap sort_order; go through a scratch value in case the backend
      // enforces uniqueness per assessment.
      const scratch =
        Math.max(...slots.map((entry) => entry.sort_order), 0) + 1000;
      await assessmentSlotsApi.update(slot.id, { sort_order: scratch });
      await assessmentSlotsApi.update(neighbour.id, {
        sort_order: slot.sort_order,
      });
      await assessmentSlotsApi.update(slot.id, {
        sort_order: neighbour.sort_order,
      });
    },
    onSuccess: invalidate,
    onError: fail,
  });

  return (
    <Modal
      open
      onClose={onClose}
      wide
      title={t('tests.structureTitle', {
        title: assessment.title,
        defaultValue: 'Test structure — {{title}}',
      })}
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs text-neutral-500">
            {t('tests.structureSummary', {
              questions: totalQuestions,
              points: trimNum(totalPoints),
              defaultValue: '{{questions}} question(s) · {{points}} point(s) total',
            })}
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setPanel(panel === 'direct' ? 'none' : 'direct')}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('tests.addQuestion', { defaultValue: 'Add question' })}
            </button>
            <button
              type="button"
              onClick={() => setPanel(panel === 'pool' ? 'none' : 'pool')}
              className="rounded border border-neutral-300 px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
            >
              {t('tests.addPool', { defaultValue: 'Add random pool' })}
            </button>
          </div>
        </div>

        <p className="rounded border border-neutral-200 bg-neutral-50 p-2 text-[11px] text-neutral-500">
          {t('tests.structureNote', {
            defaultValue:
              'Questions are delivered in this order. A random pool draws the set number of questions from a question bank for each attempt.',
          })}
        </p>

        {panel === 'direct' ? (
          <AddDirectQuestion
            assessmentId={assessment.id}
            nextSlotNumber={nextSlotNumber}
            nextSortOrder={nextSortOrder}
            onDone={() => {
              setPanel('none');
              invalidate();
            }}
          />
        ) : null}

        {panel === 'pool' ? (
          <AddPool
            assessmentId={assessment.id}
            categories={categories}
            nextSlotNumber={nextSlotNumber}
            nextSortOrder={nextSortOrder}
            onDone={() => {
              setPanel('none');
              invalidate();
            }}
          />
        ) : null}

        {slotsQuery.isLoading ? (
          <p className="text-sm text-neutral-500">
            {t('tests.loadingStructure', { defaultValue: 'Loading structure…' })}
          </p>
        ) : slotsQuery.isError ? (
          <p className="text-sm text-danger-700">{t('common.error')}</p>
        ) : slots.length === 0 ? (
          <p className="rounded border border-neutral-200 bg-neutral-50 p-4 text-center text-sm text-neutral-500">
            {t('tests.emptyStructure', {
              defaultValue:
                'No questions yet. Add questions directly, or draw them randomly from a question bank.',
            })}
          </p>
        ) : (
          <ol className="space-y-2">
            {slots.map((slot, index) => (
              <SlotRow
                key={slot.id}
                slot={slot}
                position={index + 1}
                reference={
                  slot.set_reference
                    ? (references.find((ref) => ref.id === slot.set_reference) ??
                      null)
                    : null
                }
                categories={categories}
                isFirst={index === 0}
                isLast={index === slots.length - 1}
                busy={removeSlot.isPending || moveSlot.isPending}
                onMove={(direction) => {
                  const neighbour = slots[index + direction];
                  if (neighbour) moveSlot.mutate({ slot, neighbour });
                }}
                onRemove={() => {
                  if (
                    window.confirm(
                      t('tests.confirmRemoveSlot', {
                        defaultValue: 'Remove this from the test?',
                      }),
                    )
                  ) {
                    removeSlot.mutate(slot);
                  }
                }}
                onSaveMark={(maxMark) =>
                  updateSlot.mutate({ id: slot.id, data: { max_mark: maxMark } })
                }
              />
            ))}
          </ol>
        )}
      </div>
    </Modal>
  );
}

// ── Slot row ─────────────────────────────────────────────────────────

function SlotRow({
  slot,
  position,
  reference,
  categories,
  isFirst,
  isLast,
  busy,
  onMove,
  onRemove,
  onSaveMark,
}: {
  slot: AssessmentSlot;
  position: number;
  reference: QuestionSetReference | null;
  categories: QuestionCategory[];
  isFirst: boolean;
  isLast: boolean;
  busy: boolean;
  onMove: (direction: -1 | 1) => void;
  onRemove: () => void;
  onSaveMark: (maxMark: string) => void;
}) {
  const { t } = useTranslation();
  const [mark, setMark] = useState(trimNum(slot.max_mark) === '—' ? '' : trimNum(slot.max_mark));
  const markChanged = mark !== (slot.max_mark === null ? '' : trimNum(slot.max_mark));
  const markValid = mark.trim() !== '' && Number(mark) >= 0;

  const isPool = slot.reference_mode === 'random';
  const bankName = reference
    ? (categories.find((category) => category.id === reference.source_category)
        ?.name ?? `#${reference.source_category}`)
    : null;
  const typeFilter =
    reference && typeof reference.filter_condition?.question_type === 'string'
      ? reference.filter_condition.question_type
      : null;

  return (
    <li className="rounded border border-neutral-200 bg-white p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium text-neutral-900">
            <span className="me-1 text-neutral-400">{position}.</span>
            {isPool
              ? t('tests.poolSlotTitle', {
                  count: slot.random_count ?? reference?.count ?? 0,
                  bank: bankName ?? t('tests.unknownBank', { defaultValue: 'question bank' }),
                  defaultValue: 'Random draw: {{count}} question(s) from {{bank}}',
                })
              : slot.question_title ||
                t('tests.untitledQuestion', { defaultValue: 'Untitled question' })}
          </p>
          <p className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-neutral-500">
            <span
              className={`rounded px-1.5 py-0.5 ${
                isPool
                  ? 'bg-violet-100 text-violet-800'
                  : 'bg-neutral-100 text-neutral-700'
              }`}
            >
              {isPool
                ? t('tests.randomPool', { defaultValue: 'Random pool' })
                : slot.question_type || t('tests.question', { defaultValue: 'Question' })}
            </span>
            {isPool && typeFilter ? <span>{typeFilter}</span> : null}
            {isPool ? (
              <span>
                {t('tests.pointsEach', {
                  points: trimNum(slot.max_mark),
                  defaultValue: '{{points}} point(s) each',
                })}
              </span>
            ) : null}
          </p>
          {isPool && slot.set_reference ? (
            <PoolPreview
              setReferenceId={slot.set_reference}
              wanted={slot.random_count ?? reference?.count ?? 0}
            />
          ) : null}
        </div>

        <div className="flex shrink-0 flex-wrap items-end gap-1">
          <label className="block text-[11px] text-neutral-600">
            {isPool
              ? t('tests.pointsPerQuestion', { defaultValue: 'Points each' })
              : t('tests.points', { defaultValue: 'Points' })}
            <input
              type="number"
              min="0"
              step="any"
              value={mark}
              onChange={(event) => setMark(event.target.value)}
              className="input mt-0.5 block w-20 text-sm"
            />
          </label>
          {markChanged ? (
            <button
              type="button"
              disabled={!markValid}
              onClick={() => onSaveMark(mark)}
              className="rounded bg-primary-700 px-2 py-1 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {t('common.save', { defaultValue: 'Save' })}
            </button>
          ) : null}
          <button
            type="button"
            disabled={busy || isFirst}
            onClick={() => onMove(-1)}
            aria-label={t('tests.moveUp', { defaultValue: 'Move up' })}
            className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
          >
            ↑
          </button>
          <button
            type="button"
            disabled={busy || isLast}
            onClick={() => onMove(1)}
            aria-label={t('tests.moveDown', { defaultValue: 'Move down' })}
            className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100 disabled:opacity-40"
          >
            ↓
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={onRemove}
            className="rounded border border-neutral-300 px-2 py-1 text-xs text-danger-700 hover:bg-red-50 disabled:opacity-40"
          >
            {t('common.delete', { defaultValue: 'Delete' })}
          </button>
        </div>
      </div>
    </li>
  );
}

function PoolPreview({
  setReferenceId,
  wanted,
}: {
  setReferenceId: number;
  wanted: number;
}) {
  const { t } = useTranslation();
  const previewQuery = useQuery({
    queryKey: ['set-reference-preview', setReferenceId],
    queryFn: async () =>
      (await questionSetReferencesApi.preview(setReferenceId)).data,
  });
  if (previewQuery.isLoading) {
    return (
      <p className="mt-1 text-[11px] text-neutral-400">
        {t('tests.poolChecking', { defaultValue: 'Checking pool…' })}
      </p>
    );
  }
  if (previewQuery.isError || !previewQuery.data) return null;
  const available = previewQuery.data.count;
  const short = available < wanted;
  return (
    <p className={`mt-1 text-[11px] ${short ? 'font-medium text-danger-700' : 'text-neutral-500'}`}>
      {t('tests.poolAvailable', {
        count: available,
        defaultValue: '{{count}} question(s) match this pool',
      })}
      {short
        ? ` — ${t('tests.poolTooSmall', {
            wanted,
            defaultValue:
              'fewer than the {{wanted}} drawn per attempt; add questions to the bank or lower the draw.',
          })}`
        : ''}
    </p>
  );
}

// ── Add a specific question ──────────────────────────────────────────

function AddDirectQuestion({
  assessmentId,
  nextSlotNumber,
  nextSortOrder,
  onDone,
}: {
  assessmentId: number;
  nextSlotNumber: number;
  nextSortOrder: number;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('published');
  const [selected, setSelected] = useState<QuestionListEntry | null>(null);
  const [points, setPoints] = useState('');

  const questionsQuery = useQuery({
    queryKey: ['structure-question-search', search, status],
    queryFn: async () => {
      const params: Record<string, string> = { page_size: '20' };
      if (search.trim()) params.search = search.trim();
      if (status) params.status = status;
      return unpackList(
        (await questionsApi.list(params)).data,
      ) as unknown as QuestionListEntry[];
    },
  });
  const questions = questionsQuery.data ?? [];

  const add = useMutation({
    mutationFn: () => {
      if (!selected || selected.latest_version_id === null) {
        throw new Error('no version');
      }
      return assessmentSlotsApi.create({
        assessment: assessmentId,
        slot_number: nextSlotNumber,
        sort_order: nextSortOrder,
        reference_mode: 'specific',
        question_version: selected.latest_version_id,
        max_mark: points,
      });
    },
    onSuccess: () => {
      toast(t('tests.questionAdded', { defaultValue: 'Question added.' }), 'success');
      onDone();
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('tests.addQuestionFailed', {
            defaultValue: 'Could not add the question.',
          }),
        ),
        'error',
      ),
  });

  const canAdd =
    !!selected &&
    selected.latest_version_id !== null &&
    points.trim() !== '' &&
    Number(points) >= 0;

  return (
    <div className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3">
      <h3 className="text-sm font-semibold text-neutral-800">
        {t('tests.addQuestion', { defaultValue: 'Add question' })}
      </h3>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label className="block text-xs text-neutral-600">
          {t('tests.searchQuestions', { defaultValue: 'Search questions' })}
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder={t('tests.searchPlaceholder', {
              defaultValue: 'Search by title…',
            })}
            className="input mt-1 w-full text-sm"
          />
        </label>
        <label className="block text-xs text-neutral-600">
          {t('tests.status', { defaultValue: 'Status' })}
          <select
            value={status}
            onChange={(event) => setStatus(event.target.value)}
            className="input mt-1 w-full text-sm"
          >
            <option value="published">
              {t('tests.published', { defaultValue: 'Published' })}
            </option>
            <option value="">{t('tests.anyStatus', { defaultValue: 'Any status' })}</option>
            <option value="draft">{t('tests.draft', { defaultValue: 'Draft' })}</option>
            <option value="review">{t('tests.reviewStatus', { defaultValue: 'In review' })}</option>
            <option value="retired">{t('tests.retired', { defaultValue: 'Retired' })}</option>
          </select>
        </label>
      </div>

      {questionsQuery.isLoading ? (
        <p className="text-xs text-neutral-500">
          {t('tests.loadingQuestions', { defaultValue: 'Loading questions…' })}
        </p>
      ) : questionsQuery.isError ? (
        <p className="text-xs text-danger-700">{t('common.error')}</p>
      ) : questions.length === 0 ? (
        <p className="text-xs text-neutral-500">
          {t('tests.noQuestionsFound', {
            defaultValue: 'No questions match. Create some in Question banks first.',
          })}
        </p>
      ) : (
        <ul className="max-h-64 space-y-1 overflow-y-auto">
          {questions.map((question) => {
            const isSelected = selected?.id === question.id;
            const noVersion = question.latest_version_id === null;
            return (
              <li key={question.id}>
                <button
                  type="button"
                  disabled={noVersion}
                  onClick={() => {
                    setSelected(question);
                    setPoints(
                      question.points === null ? '1' : trimNum(question.points),
                    );
                  }}
                  className={`w-full rounded border px-2 py-1.5 text-left text-xs disabled:opacity-50 ${
                    isSelected
                      ? 'border-primary-600 bg-primary-50'
                      : 'border-neutral-200 bg-white hover:bg-neutral-100'
                  }`}
                >
                  <span className="font-medium text-neutral-800">
                    {question.title}
                  </span>
                  <span className="ms-2 text-neutral-500">
                    {question.question_type} · {question.status} ·{' '}
                    {t('tests.pointsValue', {
                      points: trimNum(question.points),
                      defaultValue: '{{points}} pt',
                    })}
                    {question.categories_names.length > 0
                      ? ` · ${question.categories_names.join(', ')}`
                      : ''}
                    {noVersion
                      ? ` · ${t('tests.noVersion', { defaultValue: 'no saved version' })}`
                      : ''}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {selected ? (
        <div className="flex flex-wrap items-end gap-2">
          <label className="block text-xs text-neutral-600">
            {t('tests.points', { defaultValue: 'Points' })}
            <input
              type="number"
              min="0"
              step="any"
              value={points}
              onChange={(event) => setPoints(event.target.value)}
              className="input mt-1 block w-24 text-sm"
            />
          </label>
          <button
            type="button"
            disabled={!canAdd || add.isPending}
            onClick={() => add.mutate()}
            className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
          >
            {add.isPending
              ? t('common.saving')
              : t('tests.addSelected', {
                  title: selected.title,
                  defaultValue: 'Add “{{title}}”',
                })}
          </button>
        </div>
      ) : null}
    </div>
  );
}

// ── Add a random pool draw ───────────────────────────────────────────

function AddPool({
  assessmentId,
  categories,
  nextSlotNumber,
  nextSortOrder,
  onDone,
}: {
  assessmentId: number;
  categories: QuestionCategory[];
  nextSlotNumber: number;
  nextSortOrder: number;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [bankId, setBankId] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [count, setCount] = useState('5');
  const [points, setPoints] = useState('1');

  const countNumber = Number(count);
  const canAdd =
    bankId !== '' &&
    Number.isInteger(countNumber) &&
    countNumber > 0 &&
    points.trim() !== '' &&
    Number(points) >= 0;

  const add = useMutation({
    mutationFn: async () => {
      const reference = (
        await questionSetReferencesApi.create({
          source_category: Number(bankId),
          count: countNumber,
          filter_condition: typeFilter ? { question_type: typeFilter } : {},
        })
      ).data;
      // Preview before committing the slot: warn (and let staff back out)
      // when the bank cannot supply the requested draw.
      let available: number | null = null;
      try {
        available = (await questionSetReferencesApi.preview(reference.id)).data
          .count;
      } catch {
        available = null;
      }
      if (available !== null && available < countNumber) {
        const proceed = window.confirm(
          t('tests.poolTooSmallConfirm', {
            available,
            wanted: countNumber,
            defaultValue:
              'Only {{available}} question(s) match this pool, fewer than the {{wanted}} drawn per attempt. Add the pool anyway?',
          }),
        );
        if (!proceed) {
          await questionSetReferencesApi.delete(reference.id).catch(() => undefined);
          return { cancelled: true as const };
        }
      }
      await assessmentSlotsApi.create({
        assessment: assessmentId,
        slot_number: nextSlotNumber,
        sort_order: nextSortOrder,
        reference_mode: 'random',
        set_reference: reference.id,
        random_count: countNumber,
        max_mark: points,
      });
      return { cancelled: false as const, available };
    },
    onSuccess: (result) => {
      if (result.cancelled) return;
      toast(t('tests.poolAdded', { defaultValue: 'Random pool added.' }), 'success');
      if (result.available !== null && result.available < countNumber) {
        toast(
          t('tests.poolTooSmall', {
            wanted: countNumber,
            defaultValue:
              'fewer than the {{wanted}} drawn per attempt; add questions to the bank or lower the draw.',
          }),
          'info',
        );
      }
      onDone();
    },
    onError: (error: unknown) =>
      toast(
        errorDetail(
          error,
          t('tests.addPoolFailed', { defaultValue: 'Could not add the pool.' }),
        ),
        'error',
      ),
  });

  return (
    <div className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3">
      <h3 className="text-sm font-semibold text-neutral-800">
        {t('tests.addPool', { defaultValue: 'Add random pool' })}
      </h3>
      {categories.length === 0 ? (
        <p className="text-xs text-neutral-500">
          {t('tests.noBanks', {
            defaultValue:
              'No question banks yet. Create one under Question banks first.',
          })}
        </p>
      ) : (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label className="block text-xs text-neutral-600">
            {t('tests.questionBank', { defaultValue: 'Question bank' })}
            <select
              value={bankId}
              onChange={(event) => setBankId(event.target.value)}
              className="input mt-1 w-full text-sm"
            >
              <option value="">
                {t('tests.chooseBank', { defaultValue: 'Choose a bank…' })}
              </option>
              {categories.map((category) => (
                <option key={category.id} value={category.id}>
                  {category.name}
                  {typeof category.question_count === 'number'
                    ? ` (${category.question_count})`
                    : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs text-neutral-600">
            {t('tests.typeFilter', {
              defaultValue: 'Question type (optional)',
            })}
            <select
              value={typeFilter}
              onChange={(event) => setTypeFilter(event.target.value)}
              className="input mt-1 w-full text-sm"
            >
              <option value="">
                {t('tests.anyType', { defaultValue: 'Any type' })}
              </option>
              {QUESTION_TYPES.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs text-neutral-600">
            {t('tests.drawCount', {
              defaultValue: 'Questions drawn per attempt',
            })}
            <input
              type="number"
              min="1"
              step="1"
              value={count}
              onChange={(event) => setCount(event.target.value)}
              className="input mt-1 w-full text-sm"
            />
          </label>
          <label className="block text-xs text-neutral-600">
            {t('tests.pointsPerQuestion', { defaultValue: 'Points each' })}
            <input
              type="number"
              min="0"
              step="any"
              value={points}
              onChange={(event) => setPoints(event.target.value)}
              className="input mt-1 w-full text-sm"
            />
          </label>
        </div>
      )}
      <button
        type="button"
        disabled={!canAdd || add.isPending}
        onClick={() => add.mutate()}
        className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
      >
        {add.isPending
          ? t('common.saving')
          : t('tests.addPool', { defaultValue: 'Add random pool' })}
      </button>
    </div>
  );
}
