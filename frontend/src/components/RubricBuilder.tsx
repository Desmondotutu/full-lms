import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  levelPoints,
  rubricsApi,
  syncCriteria,
  type Rubric,
  type RubricCriterionDraft,
} from '@/api/rubrics';
import { useToast } from '@/hooks/useToast';

/**
 * Rubric builder: create or edit a scoring rubric — title, description and
 * a dynamic list of criteria, each with performance levels (label, points,
 * descriptor). Rendered inline (panel) by the caller; attach to an
 * assignment by passing `assignmentId`.
 */

interface LevelForm {
  label: string;
  points: string;
  description: string;
}

interface CriterionForm {
  id?: number;
  name: string;
  description: string;
  maxScore: string;
  weight: string;
  levels: LevelForm[];
}

const BLANK_LEVEL: LevelForm = { label: '', points: '', description: '' };

function blankCriterion(): CriterionForm {
  return {
    name: '',
    description: '',
    maxScore: '',
    weight: '1',
    levels: [
      { label: 'Excellent', points: '', description: '' },
      { label: 'Good', points: '', description: '' },
      { label: 'Needs work', points: '', description: '' },
    ],
  };
}

function toForm(rubric: Rubric): { title: string; description: string; criteria: CriterionForm[] } {
  return {
    title: rubric.title,
    description: rubric.description ?? '',
    criteria: [...(rubric.criteria ?? [])]
      .sort((a, b) => a.sort_order - b.sort_order)
      .map((criterion) => ({
        id: criterion.id,
        name: criterion.name,
        description: criterion.description ?? '',
        maxScore: String(criterion.max_score),
        weight: String(criterion.weight ?? 1),
        levels: (criterion.levels ?? []).map((level) => ({
          label: level.label ?? '',
          points: String(levelPoints(level)),
          description: level.description ?? '',
        })),
      })),
  };
}

function errorDetail(error: unknown, fallback: string): string {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data && typeof data === 'object') {
    const detail = (data as { detail?: unknown }).detail;
    if (typeof detail === 'string') return detail;
    const first = Object.values(data as Record<string, unknown>)[0];
    if (typeof first === 'string') return first;
    if (Array.isArray(first) && first.length > 0) return String(first[0]);
  }
  return fallback;
}

const inputClass = 'mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm';
const labelClass = 'block text-xs text-neutral-600';

export default function RubricBuilder({
  rubricId,
  assignmentId,
  onSaved,
  onCancel,
}: {
  rubricId?: number | null;
  assignmentId?: number;
  onSaved: (rubric: { id: number; title: string }) => void;
  onCancel: () => void;
}) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const editing = rubricId != null;

  const rubricQuery = useQuery({
    queryKey: ['rubric', rubricId],
    queryFn: async () => (await rubricsApi.get(rubricId as number)).data,
    enabled: editing,
  });

  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [criteria, setCriteria] = useState<CriterionForm[]>([blankCriterion()]);
  const [loadedId, setLoadedId] = useState<number | null>(null);

  useEffect(() => {
    if (rubricQuery.data && loadedId !== rubricQuery.data.id) {
      const form = toForm(rubricQuery.data);
      setTitle(form.title);
      setDescription(form.description);
      setCriteria(form.criteria.length > 0 ? form.criteria : [blankCriterion()]);
      setLoadedId(rubricQuery.data.id);
    }
  }, [rubricQuery.data, loadedId]);

  const setCriterion = (index: number, patch: Partial<CriterionForm>) =>
    setCriteria((current) =>
      current.map((row, i) => (i === index ? { ...row, ...patch } : row)),
    );
  const setLevel = (criterionIndex: number, levelIndex: number, patch: Partial<LevelForm>) =>
    setCriteria((current) =>
      current.map((row, i) =>
        i === criterionIndex
          ? {
              ...row,
              levels: row.levels.map((level, j) =>
                j === levelIndex ? { ...level, ...patch } : level,
              ),
            }
          : row,
      ),
    );

  const criterionMax = (criterion: CriterionForm): number => {
    const declared = Number(criterion.maxScore);
    if (criterion.maxScore.trim() !== '' && Number.isFinite(declared)) return declared;
    return Math.max(0, ...criterion.levels.map((level) => Number(level.points) || 0));
  };
  const total = criteria.reduce((sum, criterion) => sum + criterionMax(criterion), 0);

  const validationError = ((): string | null => {
    if (!title.trim()) return 'A rubric title is required.';
    if (criteria.length === 0) return 'Add at least one criterion.';
    for (const [index, criterion] of criteria.entries()) {
      if (!criterion.name.trim()) return `Criterion ${index + 1} needs a name.`;
      if (criterion.maxScore.trim() !== '' && !Number.isFinite(Number(criterion.maxScore))) {
        return `Criterion ${index + 1}: max score must be a number.`;
      }
      if (criterion.weight.trim() !== '' && !Number.isFinite(Number(criterion.weight))) {
        return `Criterion ${index + 1}: weight must be a number.`;
      }
      for (const level of criterion.levels) {
        if (level.points.trim() !== '' && !Number.isFinite(Number(level.points))) {
          return `Criterion ${index + 1}: level points must be numeric.`;
        }
      }
    }
    return null;
  })();

  const save = useMutation({
    mutationFn: async () => {
      const drafts: RubricCriterionDraft[] = criteria.map((criterion, index) => ({
        ...(criterion.id ? { id: criterion.id } : {}),
        name: criterion.name.trim(),
        description: criterion.description.trim(),
        max_score: criterionMax(criterion),
        weight: Number(criterion.weight) || 1,
        sort_order: index,
        levels: criterion.levels
          .filter((level) => level.label.trim() !== '' || level.points.trim() !== '')
          .map((level, levelIndex) => ({
            level: criterion.levels.length - levelIndex,
            label: level.label.trim(),
            points: Number(level.points) || 0,
            description: level.description.trim(),
          })),
      }));
      const payload = {
        title: title.trim(),
        description: description.trim(),
        total_max_score: total,
        criteria: drafts,
        ...(assignmentId !== undefined ? { assignment: assignmentId } : {}),
      };
      const saved = editing
        ? (await rubricsApi.update(rubricId as number, payload)).data
        : (await rubricsApi.create(payload)).data;
      return syncCriteria(saved, drafts);
    },
    onSuccess: (rubric) => {
      queryClient.invalidateQueries({ queryKey: ['rubrics'] });
      queryClient.invalidateQueries({ queryKey: ['rubric', rubric.id] });
      toast(editing ? 'Rubric updated.' : 'Rubric created.', 'success');
      onSaved({ id: rubric.id, title: rubric.title });
    },
    onError: (error: unknown) => toast(errorDetail(error, 'Could not save the rubric.'), 'error'),
  });

  if (editing && rubricQuery.isLoading) {
    return (
      <div className="rounded border border-neutral-200 bg-neutral-50 p-3">
        <p className="text-sm text-neutral-500">Loading rubric…</p>
      </div>
    );
  }
  if (editing && rubricQuery.isError) {
    return (
      <div className="rounded border border-neutral-200 bg-neutral-50 p-3">
        <p className="text-sm text-danger-700">Could not load this rubric.</p>
        <button
          type="button"
          onClick={onCancel}
          className="mt-2 rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          Cancel
        </button>
      </div>
    );
  }

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!validationError) save.mutate();
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-neutral-800">
          {editing ? 'Edit rubric' : 'New rubric'}
        </h3>
        <span className="rounded bg-neutral-200 px-1.5 py-0.5 text-[11px] text-neutral-700">
          Total: {total} points
        </span>
      </div>

      <label className={labelClass}>
        Title *
        <input
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          required
          maxLength={255}
          className={inputClass}
        />
      </label>
      <label className={labelClass}>
        Description
        <textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={2}
          className={inputClass}
        />
      </label>

      <fieldset className="space-y-2">
        <legend className="text-xs font-medium text-neutral-700">Criteria</legend>
        {criteria.map((criterion, index) => (
          <div key={index} className="space-y-2 rounded border border-neutral-200 bg-white p-2">
            <div className="flex flex-wrap items-start gap-2">
              <input
                aria-label={`Criterion ${index + 1} name`}
                value={criterion.name}
                onChange={(event) => setCriterion(index, { name: event.target.value })}
                placeholder="Criterion name (e.g. Evidence)"
                required
                className="min-w-0 flex-1 rounded border border-neutral-300 px-2 py-1 text-sm"
              />
              <label className="text-xs text-neutral-600">
                Max score
                <input
                  aria-label={`Criterion ${index + 1} max score`}
                  type="number"
                  step="any"
                  min="0"
                  value={criterion.maxScore}
                  onChange={(event) => setCriterion(index, { maxScore: event.target.value })}
                  placeholder={String(criterionMax(criterion))}
                  className="ml-1 w-20 rounded border border-neutral-300 px-2 py-1 text-sm"
                />
              </label>
              <label className="text-xs text-neutral-600">
                Weight
                <input
                  aria-label={`Criterion ${index + 1} weight`}
                  type="number"
                  step="any"
                  min="0"
                  value={criterion.weight}
                  onChange={(event) => setCriterion(index, { weight: event.target.value })}
                  className="ml-1 w-16 rounded border border-neutral-300 px-2 py-1 text-sm"
                />
              </label>
              {criteria.length > 1 ? (
                <button
                  type="button"
                  onClick={() =>
                    setCriteria((current) => current.filter((_, i) => i !== index))
                  }
                  className="text-xs text-danger-700 hover:underline"
                >
                  Remove criterion
                </button>
              ) : null}
            </div>
            <input
              aria-label={`Criterion ${index + 1} description`}
              value={criterion.description}
              onChange={(event) => setCriterion(index, { description: event.target.value })}
              placeholder="Criterion description (optional)"
              className="w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />

            <div className="space-y-1 pl-2">
              <p className="text-[11px] font-medium uppercase tracking-wide text-neutral-500">
                Levels
              </p>
              {criterion.levels.map((level, levelIndex) => (
                <div key={levelIndex} className="flex flex-wrap items-start gap-2">
                  <input
                    aria-label={`Criterion ${index + 1} level ${levelIndex + 1} label`}
                    value={level.label}
                    onChange={(event) =>
                      setLevel(index, levelIndex, { label: event.target.value })
                    }
                    placeholder="Label (e.g. Excellent)"
                    className="w-36 rounded border border-neutral-300 px-2 py-1 text-sm"
                  />
                  <input
                    aria-label={`Criterion ${index + 1} level ${levelIndex + 1} points`}
                    type="number"
                    step="any"
                    min="0"
                    value={level.points}
                    onChange={(event) =>
                      setLevel(index, levelIndex, { points: event.target.value })
                    }
                    placeholder="Points"
                    className="w-20 rounded border border-neutral-300 px-2 py-1 text-sm"
                  />
                  <input
                    aria-label={`Criterion ${index + 1} level ${levelIndex + 1} descriptor`}
                    value={level.description}
                    onChange={(event) =>
                      setLevel(index, levelIndex, { description: event.target.value })
                    }
                    placeholder="Descriptor"
                    className="min-w-0 flex-1 rounded border border-neutral-300 px-2 py-1 text-sm"
                  />
                  {criterion.levels.length > 1 ? (
                    <button
                      type="button"
                      onClick={() =>
                        setCriterion(index, {
                          levels: criterion.levels.filter((_, j) => j !== levelIndex),
                        })
                      }
                      className="text-xs text-danger-700 hover:underline"
                    >
                      Remove level
                    </button>
                  ) : null}
                </div>
              ))}
              <button
                type="button"
                onClick={() =>
                  setCriterion(index, { levels: [...criterion.levels, { ...BLANK_LEVEL }] })
                }
                className="text-xs text-primary-700 hover:underline"
              >
                Add level
              </button>
            </div>
          </div>
        ))}
        <button
          type="button"
          onClick={() => setCriteria((current) => [...current, blankCriterion()])}
          className="text-xs text-primary-700 hover:underline"
        >
          Add criterion
        </button>
      </fieldset>

      {validationError ? <p className="text-xs text-danger-700">{validationError}</p> : null}

      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={save.isPending || validationError !== null}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {save.isPending ? 'Saving…' : editing ? 'Save rubric' : 'Create rubric'}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
