import apiClient from './client';
import type { PaginatedResponse } from './pagination';
import type {
  AssessmentComponent,
  ScoreEntry,
  GradeRecord,
  GradingScale,
  GradePoint,
} from '@/types/models';

export const componentsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AssessmentComponent>>('/assessment-components/', { params });
  },
  create(data: Partial<AssessmentComponent>) {
    return apiClient.post<AssessmentComponent>('/assessment-components/', data);
  },
};

export const scoresApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ScoreEntry>>('/score-entries/', { params });
  },
  create(data: Partial<ScoreEntry>) {
    return apiClient.post<ScoreEntry>('/score-entries/', data);
  },
  update(id: number, data: Partial<ScoreEntry>) {
    return apiClient.patch<ScoreEntry>(`/score-entries/${id}/`, data);
  },
  moderate(id: number) {
    return apiClient.post<ScoreEntry>(`/score-entries/${id}/moderate/`);
  },
};

export const gradeRecordsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<GradeRecord>>('/grade-records/', { params });
  },
  get(id: number) {
    return apiClient.get<GradeRecord>(`/grade-records/${id}/`);
  },
  publish(id: number) {
    return apiClient.post<GradeRecord>(`/grade-records/${id}/publish/`);
  },
  correct(id: number, data: { total_score: string; letter_grade: string; reason: string }) {
    return apiClient.post<GradeRecord>(`/grade-records/${id}/correct/`, data);
  },
  calculate(id: number) {
    return apiClient.post<GradeRecord>(`/grade-records/${id}/calculate/`);
  },
};

export const gradingScalesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<GradingScale>>('/grading-scales/', { params });
  },
};

export const gradePointsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<GradePoint>>('/grade-points/', { params });
  },
};

// ── Gradebook report (Phase 4 report API) ────────────────────────
export interface GradebookReportNode {
  kind: 'item' | 'category';
  id: number;
  name: string;
  percentage: number | null;
  children?: GradebookReportNode[];
}

export interface GradebookReport {
  offering: number;
  student: number;
  aggregation: string;
  total: number;
  letter_grade: string | null;
  grade_point: string | null;
  grading_scale_name: string | null;
  breakdown: GradebookReportNode[];
}

export interface GradebookReportRow {
  student: number;
  student_name: string;
  total: number;
  letter_grade: string | null;
  grade_point: string | null;
  grading_scale_name: string | null;
}

export interface GradebookReportRoster {
  offering: number;
  aggregation: string;
  students: GradebookReportRow[];
}

export const gradebookReportApi = {
  report(offeringId: number, studentId?: number) {
    return apiClient.get<GradebookReport | GradebookReportRoster>(
      `/offerings/${offeringId}/gradebook/report/`,
      { params: studentId !== undefined ? { student_id: studentId } : undefined },
    );
  },
};

// ── Scoring Grid & Bulk ──────────────────────────────────────────

export interface ScoringGridEntry {
  student_id: number;
  student_name: string;
  components: Array<{
    component_id: number;
    component_name: string;
    max_score: string;
    weight: string;
    earned_score: string | null;
    status: string;
  }>;
}

export const scoringApi = {
  grid(offeringId: number) {
    return apiClient.get<ScoringGridEntry[]>(`/score-entries/scoring_grid/?offering_id=${offeringId}`);
  },
  bulkScores(data: { offering_id: number; scores: Array<{ student_id: number; component_id: number; earned_score: string }> }) {
    return apiClient.post('/score-entries/bulk_scores/', data);
  },

  // ── 4.1 offline CSV sync ──────────────────────────────────────────
  csvExport(offeringId: number) {
    return apiClient.get(`/score-entries/csv_export/?offering_id=${offeringId}`, {
      responseType: 'text',
    });
  },
  csvDiff(offeringId: number, file: File) {
    const form = new FormData();
    form.append('file', file);
    return apiClient.post<CsvDiffResult>(`/score-entries/csv_diff/?offering_id=${offeringId}`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  csvApply(
    offeringId: number,
    cells: Array<{ student_id: number; component_id: number; earned_score: string }>,
  ) {
    return apiClient.post<{ applied: number; rejected: number; errors: string[] }>(
      `/score-entries/csv_apply/?offering_id=${offeringId}`,
      { cells },
    );
  },

  // ── 4.3 grade-entry soft-lock ─────────────────────────────────────
  lockStatus(offeringId: number) {
    return apiClient.get<LockStatus>(`/score-entries/lock/?offering_id=${offeringId}`);
  },
  lock(offeringId: number) {
    return apiClient.post<{ locked: boolean; ttl: number }>('/score-entries/lock/', {
      offering_id: offeringId,
    });
  },
  unlock(offeringId: number) {
    return apiClient.post<{ locked: boolean }>('/score-entries/unlock/', {
      offering_id: offeringId,
    });
  },
};

// ── CSV sync shapes (suggested-feature 4.1) ─────────────────────

export interface CsvDiffCell {
  student_id: number;
  student_name: string;
  component_id: number;
  component_name: string;
  current_score: string | null;
  new_score: string;
  action: 'update' | 'create';
}

export interface CsvDiffResult {
  rows: number;
  updates: number;
  creates: number;
  skipped: number;
  errors: string[];
  cells: CsvDiffCell[];
}

// ── Lock status (suggested-feature 4.3) ───────────────────────────

export interface LockStatus {
  locked: boolean;
  lock_holder: string | null;
  mine: boolean;
}
