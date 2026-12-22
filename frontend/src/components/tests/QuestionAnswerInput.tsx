import { useTranslation } from 'react-i18next';

import type { RenderedQuestion } from '@/types/assessment';

/**
 * Renders one sanitized layout/review question and its answer input.
 *
 * `question.content` is the per-type sanitized payload delivered by the
 * attempt layout (never the raw authoring content / answer key), and
 * `value` / `onChange` use the answer_data shapes the page-save endpoint
 * expects:
 *   mcq_single & scenario types  { selected_option_id }
 *   mcq_multi                    { selected_option_ids: [...] }
 *   true_false                   { answer: boolean }
 *   fill_blank                   { answers: [{ blank_index, text }] }
 *   essay / passage_based        { text }
 *   ordering                     { ordered_item_ids: [...] }
 *   matching                     { pairs: [{ left_id, right_id }] }
 *   calculated_numeric/formula   { value: string } (parsed server-side)
 *   hotspot                      { x, y } percentages of the image
 *   jumbled_sentence             { selections: { blank_name: option_id } }
 *   informationitem              display only, no answer
 */

export interface QuestionAnswerInputProps {
  question: RenderedQuestion;
  value: Record<string, unknown> | null;
  onChange: (value: Record<string, unknown>) => void;
  disabled?: boolean;
}

type Id = string | number;

interface ChoiceItem {
  id: Id;
  text: string;
  regulationRef?: string;
}

const SINGLE_CHOICE_TYPES = new Set([
  'mcq_single',
  'flight_scenario',
  'simulator_scenario',
  'regulatory_interpretation',
]);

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
    const regulationRef = asString(record.regulation_ref);
    items.push({
      id,
      text: asString(record.text) || String(id),
      ...(regulationRef ? { regulationRef } : {}),
    });
  }
  return items;
}

function parseIdList(value: unknown): Id[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (entry): entry is Id => typeof entry === 'string' || typeof entry === 'number',
  );
}

function sameId(a: Id | null | undefined, b: Id | null | undefined): boolean {
  return a !== null && a !== undefined && b !== null && b !== undefined && String(a) === String(b);
}

/** Stem/prompt text, preferring the sanitized content over the flat stem. */
function stemOf(question: RenderedQuestion): string {
  const content = question.content ?? {};
  return (
    asString(content.stem) ||
    asString(content.prompt) ||
    asString(question.stem)
  );
}

function blankCountOf(question: RenderedQuestion): number {
  const content = question.content ?? {};
  const declared = content.blank_count;
  if (typeof declared === 'number' && declared > 0) return declared;
  const stem = asString(content.stem_with_blanks);
  const placeholders = stem.match(/\{\{\d+\}\}/g);
  return placeholders ? placeholders.length : 0;
}

function blankTexts(value: Record<string, unknown> | null): Map<number, string> {
  const texts = new Map<number, string>();
  const answers = value?.answers;
  if (Array.isArray(answers)) {
    for (const entry of answers) {
      const record = asRecord(entry);
      if (record && typeof record.blank_index === 'number') {
        texts.set(record.blank_index, asString(record.text));
      }
    }
  }
  return texts;
}

function matchingPairs(
  value: Record<string, unknown> | null,
): Array<{ left_id: Id; right_id: Id }> {
  const pairs: Array<{ left_id: Id; right_id: Id }> = [];
  const raw = value?.pairs;
  if (Array.isArray(raw)) {
    for (const entry of raw) {
      const record = asRecord(entry);
      if (!record) continue;
      const left = asId(record.left_id);
      const right = asId(record.right_id);
      if (left !== null && right !== null) pairs.push({ left_id: left, right_id: right });
    }
  }
  return pairs;
}

interface JumbledBlankInput {
  name: string;
  options: ChoiceItem[];
}

function jumbledBlanks(question: RenderedQuestion): JumbledBlankInput[] {
  const raw = (question.content ?? {}).blanks;
  if (!Array.isArray(raw)) return [];
  const blanks: JumbledBlankInput[] = [];
  for (const entry of raw) {
    const record = asRecord(entry);
    if (!record || typeof record.name !== 'string' || !record.name) continue;
    blanks.push({ name: record.name, options: parseItems(record.options) });
  }
  return blanks;
}

/**
 * Whether the current answer_data counts as answered. Information items
 * need no answer and always count; fill-blank / matching require every
 * blank / left item to be completed so partial answers still warn on
 * submit.
 */
export function isAnswered(
  question: RenderedQuestion,
  value: Record<string, unknown> | null,
): boolean {
  const type = question.question_type;
  if (type === 'informationitem') return true;
  if (!value) return false;

  if (SINGLE_CHOICE_TYPES.has(type)) {
    return asId(value.selected_option_id) !== null;
  }
  switch (type) {
    case 'mcq_multi':
      return parseIdList(value.selected_option_ids).length > 0;
    case 'true_false':
      return typeof value.answer === 'boolean';
    case 'fill_blank': {
      const texts = blankTexts(value);
      const count = blankCountOf(question);
      if (count === 0) {
        return [...texts.values()].some((text) => text.trim().length > 0);
      }
      for (let index = 0; index < count; index += 1) {
        if (!(texts.get(index) ?? '').trim()) return false;
      }
      return true;
    }
    case 'essay':
    case 'passage_based':
      return asString(value.text).trim().length > 0;
    case 'ordering': {
      const ordered = parseIdList(value.ordered_item_ids);
      const items = parseItems((question.content ?? {}).items);
      return ordered.length > 0 && (items.length === 0 || ordered.length >= items.length);
    }
    case 'matching': {
      const pairs = matchingPairs(value);
      const leftItems = parseItems((question.content ?? {}).left_items);
      return pairs.length > 0 && (leftItems.length === 0 || pairs.length >= leftItems.length);
    }
    case 'calculated_numeric':
    case 'calculated_formula': {
      const raw = value.value;
      const text = typeof raw === 'number' ? String(raw) : asString(raw);
      return text.trim() !== '' && Number.isFinite(Number(text));
    }
    case 'hotspot':
      return (
        typeof value.x === 'number' && typeof value.y === 'number' &&
        value.x >= 0 && value.x <= 100 && value.y >= 0 && value.y <= 100
      );
    case 'jumbled_sentence': {
      const blanks = jumbledBlanks(question);
      const selections = asRecord(value.selections) ?? {};
      return blanks.length > 0 && blanks.every(
        (blank) => asId(selections[blank.name]) !== null,
      );
    }
    default:
      return Object.keys(value).length > 0;
  }
}

function wordCount(text: string): number {
  const trimmed = text.trim();
  return trimmed ? trimmed.split(/\s+/).length : 0;
}

export function QuestionAnswerInput({
  question,
  value,
  onChange,
  disabled = false,
}: QuestionAnswerInputProps) {
  const { t } = useTranslation();
  const content = question.content ?? {};
  const type = question.question_type;
  const stem = stemOf(question);
  const groupName = `question-${question.id}`;

  const stemBlock =
    stem && type !== 'fill_blank' ? (
      <p className="whitespace-pre-wrap text-sm font-medium text-neutral-900">{stem}</p>
    ) : null;

  if (type === 'informationitem') {
    const body = asString(content.body);
    return (
      <div className="space-y-3">
        {stemBlock}
        {body ? (
          <div className="whitespace-pre-wrap rounded-lg border border-neutral-200 bg-neutral-50 p-4 text-sm text-neutral-800">
            {body}
          </div>
        ) : null}
      </div>
    );
  }

  if (SINGLE_CHOICE_TYPES.has(type) || type === 'mcq_multi') {
    const options = parseItems(content.options);
    const multi = type === 'mcq_multi';
    const selectedSingle = asId(value?.selected_option_id);
    const selectedMulti = parseIdList(value?.selected_option_ids);
    const isSelected = (id: Id) =>
      multi ? selectedMulti.some((entry) => sameId(entry, id)) : sameId(selectedSingle, id);

    const toggle = (id: Id, checked: boolean) => {
      if (!multi) {
        onChange({ selected_option_id: id });
        return;
      }
      const next = checked
        ? [...selectedMulti.filter((entry) => !sameId(entry, id)), id]
        : selectedMulti.filter((entry) => !sameId(entry, id));
      onChange({ selected_option_ids: next });
    };

    return (
      <div className="space-y-3">
        {stemBlock}
        {multi ? (
          <p className="text-xs text-neutral-500">
            {t('tests.selectAllThatApply', { defaultValue: 'Select all that apply.' })}
          </p>
        ) : null}
        <div className="space-y-2" role={multi ? 'group' : 'radiogroup'}>
          {options.map((option) => (
            <label
              key={String(option.id)}
              className={`flex items-start gap-3 rounded-lg border p-3 text-sm ${
                isSelected(option.id)
                  ? 'border-primary-600 bg-primary-50 text-neutral-900'
                  : 'border-neutral-200 bg-white text-neutral-800'
              } ${disabled ? 'cursor-not-allowed opacity-80' : 'cursor-pointer hover:border-neutral-300'}`}
            >
              <input
                type={multi ? 'checkbox' : 'radio'}
                name={groupName}
                checked={isSelected(option.id)}
                disabled={disabled}
                onChange={(event) => toggle(option.id, event.target.checked)}
                className="mt-0.5 h-4 w-4 shrink-0 accent-primary-700"
              />
              <span className="min-w-0">
                <span className="whitespace-pre-wrap">{option.text}</span>
                {option.regulationRef ? (
                  <span className="mt-0.5 block text-xs text-neutral-500">
                    {option.regulationRef}
                  </span>
                ) : null}
              </span>
            </label>
          ))}
        </div>
      </div>
    );
  }

  if (type === 'true_false') {
    const answer = typeof value?.answer === 'boolean' ? value.answer : null;
    const choices: Array<{ label: string; choiceValue: boolean }> = [
      { label: t('tests.true', { defaultValue: 'True' }), choiceValue: true },
      { label: t('tests.false', { defaultValue: 'False' }), choiceValue: false },
    ];
    return (
      <div className="space-y-3">
        {stemBlock}
        <div className="flex flex-wrap gap-2" role="radiogroup">
          {choices.map(({ label, choiceValue }) => (
            <label
              key={label}
              className={`flex items-center gap-2 rounded-lg border px-4 py-2.5 text-sm ${
                answer === choiceValue
                  ? 'border-primary-600 bg-primary-50 font-medium text-neutral-900'
                  : 'border-neutral-200 bg-white text-neutral-800'
              } ${disabled ? 'cursor-not-allowed opacity-80' : 'cursor-pointer hover:border-neutral-300'}`}
            >
              <input
                type="radio"
                name={groupName}
                checked={answer === choiceValue}
                disabled={disabled}
                onChange={() => onChange({ answer: choiceValue })}
                className="h-4 w-4 accent-primary-700"
              />
              {label}
            </label>
          ))}
        </div>
      </div>
    );
  }

  if (type === 'fill_blank') {
    const stemWithBlanks = asString(content.stem_with_blanks) || stem;
    const count = Math.max(blankCountOf(question), 1);
    const texts = blankTexts(value);
    const setBlank = (index: number, text: string) => {
      const next = new Map(texts);
      next.set(index, text);
      onChange({
        answers: Array.from({ length: count }, (_, blankIndex) => ({
          blank_index: blankIndex,
          text: next.get(blankIndex) ?? '',
        })),
      });
    };
    const blankInput = (index: number) => (
      <input
        key={`blank-${index}`}
        type="text"
        value={texts.get(index) ?? ''}
        disabled={disabled}
        onChange={(event) => setBlank(index, event.target.value)}
        aria-label={t('tests.blankLabel', {
          defaultValue: 'Blank {{number}}',
          number: index + 1,
        })}
        className="input mx-1 inline-block w-40 align-middle"
      />
    );

    const parts = stemWithBlanks.split(/(\{\{\d+\}\})/g);
    const hasPlaceholders = parts.some((part) => /^\{\{\d+\}\}$/.test(part));
    return (
      <div className="space-y-3">
        {hasPlaceholders ? (
          <p className="text-sm leading-loose text-neutral-900">
            {parts.map((part, partIndex) => {
              const match = /^\{\{(\d+)\}\}$/.exec(part);
              if (match) return blankInput(Number(match[1]));
              return <span key={`part-${partIndex}`}>{part}</span>;
            })}
          </p>
        ) : (
          <>
            {stemWithBlanks ? (
              <p className="whitespace-pre-wrap text-sm font-medium text-neutral-900">
                {stemWithBlanks}
              </p>
            ) : null}
            <div className="space-y-2">
              {Array.from({ length: count }, (_, index) => (
                <label key={`blank-row-${index}`} className="flex items-center gap-3 text-sm">
                  <span className="w-16 shrink-0 text-neutral-600">
                    {t('tests.blankLabel', {
                      defaultValue: 'Blank {{number}}',
                      number: index + 1,
                    })}
                  </span>
                  {blankInput(index)}
                </label>
              ))}
            </div>
          </>
        )}
      </div>
    );
  }

  if (type === 'essay' || type === 'passage_based') {
    const text = asString(value?.text);
    const wordLimit =
      typeof content.word_limit === 'number' && content.word_limit > 0
        ? content.word_limit
        : null;
    const words = wordCount(text);
    const overLimit = wordLimit !== null && words > wordLimit;
    const passage = type === 'passage_based' ? asString(content.passage) : '';
    const subQuestions = Array.isArray(content.sub_questions)
      ? content.sub_questions
          .map((entry) => asString(asRecord(entry)?.stem))
          .filter((entry) => entry.length > 0)
      : [];

    return (
      <div className="space-y-3">
        {passage ? (
          <div className="whitespace-pre-wrap rounded-lg border border-neutral-200 bg-neutral-50 p-4 text-sm leading-relaxed text-neutral-800">
            {passage}
          </div>
        ) : null}
        {stemBlock}
        {subQuestions.length > 0 ? (
          <ol className="list-decimal space-y-1 pl-5 text-sm text-neutral-800">
            {subQuestions.map((subQuestion, index) => (
              <li key={`sub-${index}`} className="whitespace-pre-wrap">
                {subQuestion}
              </li>
            ))}
          </ol>
        ) : null}
        <textarea
          value={text}
          disabled={disabled}
          onChange={(event) => onChange({ text: event.target.value })}
          rows={8}
          placeholder={t('tests.writeAnswer', { defaultValue: 'Write your answer…' })}
          aria-label={t('tests.writeAnswer', { defaultValue: 'Write your answer…' })}
          className="input min-h-40 resize-y"
        />
        <p className={`text-xs ${overLimit ? 'font-medium text-danger-700' : 'text-neutral-500'}`}>
          {wordLimit !== null
            ? t('tests.wordCountWithLimit', {
                defaultValue: '{{count}} / {{limit}} words',
                count: words,
                limit: wordLimit,
              })
            : t('tests.wordCount', { defaultValue: '{{count}} words', count: words })}
          {overLimit
            ? ` — ${t('tests.overWordLimit', { defaultValue: 'over the word limit' })}`
            : ''}
        </p>
      </div>
    );
  }

  if (type === 'ordering') {
    const items = parseItems(content.items);
    const byId = new Map(items.map((item) => [String(item.id), item]));
    const savedOrder = parseIdList(value?.ordered_item_ids).filter((id) =>
      byId.has(String(id)),
    );
    // Until the student interacts there is no answer: show the presented
    // (shuffled) order without recording it as their response.
    const hasAnswer = savedOrder.length > 0;
    const ordered: ChoiceItem[] = hasAnswer
      ? [
          ...savedOrder.map((id) => byId.get(String(id)) as ChoiceItem),
          ...items.filter(
            (item) => !savedOrder.some((id) => sameId(id, item.id)),
          ),
        ]
      : items;

    const commit = (next: ChoiceItem[]) =>
      onChange({ ordered_item_ids: next.map((item) => item.id) });
    const move = (index: number, direction: -1 | 1) => {
      const target = index + direction;
      if (target < 0 || target >= ordered.length) return;
      const next = [...ordered];
      const [moved] = next.splice(index, 1);
      next.splice(target, 0, moved);
      commit(next);
    };

    return (
      <div className="space-y-3">
        {stemBlock}
        <p className="text-xs text-neutral-500">
          {t('tests.orderingHint', {
            defaultValue: 'Use the up and down buttons to put the items in the correct order.',
          })}
        </p>
        <ol className="space-y-2">
          {ordered.map((item, index) => (
            <li
              key={String(item.id)}
              className="flex items-center gap-3 rounded-lg border border-neutral-200 bg-white p-3 text-sm text-neutral-800"
            >
              <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-neutral-100 text-xs font-semibold text-neutral-700">
                {index + 1}
              </span>
              <span className="min-w-0 flex-1 whitespace-pre-wrap">{item.text}</span>
              <span className="flex shrink-0 gap-1">
                <button
                  type="button"
                  disabled={disabled || index === 0}
                  onClick={() => move(index, -1)}
                  aria-label={t('tests.moveUp', { defaultValue: 'Move up' })}
                  className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  ↑
                </button>
                <button
                  type="button"
                  disabled={disabled || index === ordered.length - 1}
                  onClick={() => move(index, 1)}
                  aria-label={t('tests.moveDown', { defaultValue: 'Move down' })}
                  className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  ↓
                </button>
              </span>
            </li>
          ))}
        </ol>
        {!hasAnswer && !disabled ? (
          <button
            type="button"
            onClick={() => commit(ordered)}
            className="rounded border border-primary-600 px-3 py-1.5 text-xs font-medium text-primary-700 hover:bg-primary-50"
          >
            {t('tests.useThisOrder', { defaultValue: 'Use this order as my answer' })}
          </button>
        ) : null}
      </div>
    );
  }

  if (type === 'matching') {
    const leftItems = parseItems(content.left_items);
    const rightItems = parseItems(content.right_items);
    const pairs = matchingPairs(value);
    const selectedFor = (leftId: Id): string => {
      const pair = pairs.find((entry) => sameId(entry.left_id, leftId));
      return pair ? String(pair.right_id) : '';
    };
    const setPair = (leftId: Id, rightValue: string) => {
      const rest = pairs.filter((entry) => !sameId(entry.left_id, leftId));
      if (!rightValue) {
        onChange({ pairs: rest });
        return;
      }
      const right = rightItems.find((item) => String(item.id) === rightValue);
      onChange({
        pairs: [...rest, { left_id: leftId, right_id: right ? right.id : rightValue }],
      });
    };

    return (
      <div className="space-y-3">
        {stemBlock}
        <div className="space-y-2">
          {leftItems.map((left) => (
            <div
              key={String(left.id)}
              className="grid items-center gap-2 rounded-lg border border-neutral-200 bg-white p-3 sm:grid-cols-2"
            >
              <span className="whitespace-pre-wrap text-sm text-neutral-800">{left.text}</span>
              <select
                value={selectedFor(left.id)}
                disabled={disabled}
                onChange={(event) => setPair(left.id, event.target.value)}
                aria-label={t('tests.matchFor', {
                  defaultValue: 'Match for: {{item}}',
                  item: left.text,
                })}
                className="input"
              >
                <option value="">
                  {t('tests.selectMatch', { defaultValue: 'Select a match…' })}
                </option>
                {rightItems.map((right) => (
                  <option key={String(right.id)} value={String(right.id)}>
                    {right.text}
                  </option>
                ))}
              </select>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (type === 'calculated_numeric' || type === 'calculated_formula') {
    const raw = value?.value;
    const text = typeof raw === 'number' ? String(raw) : asString(raw);
    const unit = asString(content.unit);
    return (
      <div className="space-y-3">
        {stemBlock}
        <label className="flex max-w-xs items-center gap-2 text-sm">
          <input
            type="number"
            step="any"
            inputMode="decimal"
            value={text}
            disabled={disabled}
            onChange={(event) => onChange({ value: event.target.value })}
            aria-label={t('tests.numericAnswer', {
              defaultValue: 'Your answer',
            })}
            className="input min-w-0 flex-1"
          />
          {unit ? <span className="shrink-0 text-neutral-600">{unit}</span> : null}
        </label>
      </div>
    );
  }

  if (type === 'hotspot') {
    const imageUrl = asString(content.image_url);
    const imageAlt = asString(content.image_alt);
    const point =
      typeof value?.x === 'number' && typeof value?.y === 'number'
        ? { x: value.x, y: value.y }
        : null;
    const setPoint = (x: number, y: number) =>
      onChange({
        x: Math.round(Math.max(0, Math.min(100, x)) * 10) / 10,
        y: Math.round(Math.max(0, Math.min(100, y)) * 10) / 10,
      });
    return (
      <div className="space-y-3">
        {stemBlock}
        <p className="text-xs text-neutral-500">
          {t('tests.hotspotHint', {
            defaultValue: 'Click the point on the image that answers the question.',
          })}
        </p>
        {imageUrl ? (
          <div
            className={`relative inline-block max-w-full select-none ${
              disabled ? 'cursor-not-allowed' : 'cursor-crosshair'
            }`}
            onClick={(event) => {
              if (disabled) return;
              const rect = event.currentTarget.getBoundingClientRect();
              if (rect.width === 0 || rect.height === 0) return;
              setPoint(
                ((event.clientX - rect.left) / rect.width) * 100,
                ((event.clientY - rect.top) / rect.height) * 100,
              );
            }}
          >
            <img
              src={imageUrl}
              alt={imageAlt}
              draggable={false}
              className="block max-w-full rounded-lg border border-neutral-200"
            />
            {point ? (
              <span
                aria-hidden="true"
                className="pointer-events-none absolute h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-primary-600 shadow"
                style={{ left: `${point.x}%`, top: `${point.y}%` }}
              />
            ) : null}
          </div>
        ) : (
          <p className="text-sm text-neutral-500">
            {t('tests.hotspotNoImage', {
              defaultValue: 'No image was provided for this question.',
            })}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-3 text-xs text-neutral-600">
          <label className="flex items-center gap-1">
            X %
            <input
              type="number"
              min="0"
              max="100"
              step="any"
              value={point ? point.x : ''}
              disabled={disabled}
              onChange={(event) =>
                setPoint(Number(event.target.value), point?.y ?? 0)}
              aria-label={t('tests.hotspotX', { defaultValue: 'X position (%)' })}
              className="input w-20"
            />
          </label>
          <label className="flex items-center gap-1">
            Y %
            <input
              type="number"
              min="0"
              max="100"
              step="any"
              value={point ? point.y : ''}
              disabled={disabled}
              onChange={(event) =>
                setPoint(point?.x ?? 0, Number(event.target.value))}
              aria-label={t('tests.hotspotY', { defaultValue: 'Y position (%)' })}
              className="input w-20"
            />
          </label>
        </div>
      </div>
    );
  }

  if (type === 'jumbled_sentence') {
    const blanks = jumbledBlanks(question);
    const byName = new Map(blanks.map((blank) => [blank.name, blank]));
    const selections = asRecord(value?.selections) ?? {};
    const setSelection = (name: string, optionValue: string) => {
      const next: Record<string, unknown> = { ...selections };
      if (!optionValue) {
        delete next[name];
      } else {
        const option = byName.get(name)?.options.find(
          (entry) => String(entry.id) === optionValue);
        next[name] = option ? option.id : optionValue;
      }
      onChange({ selections: next });
    };
    const parts = stem.split(/(\[[A-Za-z][A-Za-z0-9_]*\])/g);
    return (
      <div className="space-y-3">
        <p className="text-sm leading-loose text-neutral-900">
          {parts.map((part, partIndex) => {
            const match = /^\[([A-Za-z][A-Za-z0-9_]*)\]$/.exec(part);
            const blank = match ? byName.get(match[1]) : undefined;
            if (!blank) return <span key={`part-${partIndex}`}>{part}</span>;
            const selected = asId(selections[blank.name]);
            return (
              <select
                key={`blank-${blank.name}`}
                value={selected === null ? '' : String(selected)}
                disabled={disabled}
                onChange={(event) => setSelection(blank.name, event.target.value)}
                aria-label={t('tests.jumbledBlankLabel', {
                  defaultValue: 'Choose for: {{name}}',
                  name: blank.name,
                })}
                className="input mx-1 inline-block w-auto align-middle"
              >
                <option value="">
                  {t('tests.selectOption', { defaultValue: 'Select…' })}
                </option>
                {blank.options.map((option) => (
                  <option key={String(option.id)} value={String(option.id)}>
                    {option.text}
                  </option>
                ))}
              </select>
            );
          })}
        </p>
      </div>
    );
  }

  // Unknown / future type: show whatever stem we have, no input.
  return (
    <div className="space-y-3">
      {stemBlock}
      <p className="text-sm text-neutral-500">
        {t('tests.unsupportedQuestion', {
          defaultValue: 'This question type cannot be answered here.',
        })}
      </p>
    </div>
  );
}

export default QuestionAnswerInput;
