/**
 * Rubric API (assessment scoring rubrics): GET/POST /api/rubrics/,
 * GET/PATCH /api/rubrics/{id}/, criteria CRUD at /api/criteria/.
 *
 * Decimal fields (max_score, weight, total_max_score) serialise as strings.
 * Criteria are sent nested on create/update per the P0a contract; the
 * current serializer treats nested criteria as read-only, so
 * `syncCriteria` reconciles them through /api/criteria/ whenever the
 * returned rubric does not already carry what was sent.
 */
import client from './client';
import type { PaginatedResponse } from './pagination';

export interface RubricLevel {
  level: number;
  label: string;
  points?: number;
  /** Legacy descriptor range, e.g. "9-10" (assessment.models.scoring). */
  range?: string;
  description: string;
}

export interface RubricCriterion {
  id: number;
  rubric?: number;
  name: string;
  description: string;
  max_score: number | string;
  weight: number | string;
  sort_order: number;
  levels: RubricLevel[];
}

export interface Rubric {
  id: number;
  title: string;
  description: string;
  /** P0a: assignment this rubric is attached to (null when unattached). */
  assignment?: number | null;
  assessment?: number | null;
  question_version?: number | null;
  total_max_score: number | string;
  is_active?: boolean;
  criteria: RubricCriterion[];
  criteria_count?: number;
  created_by?: number | null;
  created_by_name?: string;
  created_at?: string;
  updated_at?: string;
}

export interface RubricCriterionDraft {
  /** Present when editing an existing criterion; omitted for new ones. */
  id?: number;
  name: string;
  description?: string;
  max_score: number;
  weight?: number;
  sort_order?: number;
  levels: RubricLevel[];
}

export interface RubricDraft {
  title: string;
  description?: string;
  assignment?: number | null;
  total_max_score?: number;
  is_active?: boolean;
  criteria: RubricCriterionDraft[];
}

/** Points a level awards: explicit points, else the top of its range. */
export function levelPoints(level: RubricLevel): number {
  if (typeof level.points === 'number' && Number.isFinite(level.points)) {
    return level.points;
  }
  if (level.range) {
    const parts = level.range.split('-').map((part) => Number(part.trim()));
    const top = parts[parts.length - 1];
    if (Number.isFinite(top)) return top;
  }
  return 0;
}

export const rubricsApi = {
  list(params?: { assignment_id?: number; assessment_id?: number }) {
    return client.get<PaginatedResponse<Rubric> | Rubric[]>('/rubrics/', {
      params,
    });
  },
  get(id: number) {
    return client.get<Rubric>(`/rubrics/${id}/`);
  },
  create(data: RubricDraft) {
    return client.post<Rubric>('/rubrics/', data);
  },
  update(id: number, data: Partial<RubricDraft>) {
    return client.patch<Rubric>(`/rubrics/${id}/`, data);
  },
  remove(id: number) {
    return client.delete(`/rubrics/${id}/`);
  },
  createCriterion(rubricId: number, data: RubricCriterionDraft) {
    const { id: _ignored, ...rest } = data;
    return client.post<RubricCriterion>('/criteria/', {
      rubric: rubricId,
      ...rest,
    });
  },
  updateCriterion(id: number, data: RubricCriterionDraft) {
    const { id: _ignored, ...rest } = data;
    return client.patch<RubricCriterion>(`/criteria/${id}/`, rest);
  },
  removeCriterion(id: number) {
    return client.delete(`/criteria/${id}/`);
  },
};

/**
 * Make the server's criteria for `rubric` match `drafts`. No-op when the
 * nested write already landed (contract backend); otherwise creates,
 * patches and deletes through /api/criteria/ (current backend).
 * Returns the rubric re-fetched with its final criteria.
 */
export async function syncCriteria(
  rubric: Rubric,
  drafts: RubricCriterionDraft[],
): Promise<Rubric> {
  const existing = rubric.criteria ?? [];
  const nestedLanded =
    existing.length === drafts.length &&
    drafts.every((draft, index) => {
      const row = existing[index];
      return (
        row !== undefined &&
        row.name === draft.name &&
        Number(row.max_score) === draft.max_score &&
        (row.levels?.length ?? 0) === draft.levels.length
      );
    });
  if (nestedLanded) return rubric;

  const keptIds = new Set<number>();
  for (const [index, draft] of drafts.entries()) {
    const payload = { ...draft, sort_order: draft.sort_order ?? index };
    if (draft.id && existing.some((row) => row.id === draft.id)) {
      await rubricsApi.updateCriterion(draft.id, payload);
      keptIds.add(draft.id);
    } else {
      const created = (await rubricsApi.createCriterion(rubric.id, payload)).data;
      keptIds.add(created.id);
    }
  }
  for (const row of existing) {
    if (!keptIds.has(row.id)) {
      await rubricsApi.removeCriterion(row.id);
    }
  }
  return (await rubricsApi.get(rubric.id)).data;
}
