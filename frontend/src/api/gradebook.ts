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
  create(data: Partial<AssessmentComponent> & Record<string, unknown>) {
    return apiClient.post<AssessmentComponent>('/assessment-components/', data);
  },
  update(id: number, data: Record<string, unknown>) {
    return apiClient.patch<AssessmentComponent>(`/assessment-components/${id}/`, data);
  },
  remove(id: number) {
    return apiClient.delete(`/assessment-components/${id}/`);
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
  post(id: number) {
    return apiClient.post<ScoreEntry>(`/score-entries/${id}/post/`, {});
  },
  unpost(id: number) {
    return apiClient.post<ScoreEntry>(`/score-entries/${id}/unpost/`, {});
  },
  bulkPost(componentId: number, posted: boolean) {
    return apiClient.post<{ component_id: number; posted: boolean; changed: number }>(
      '/score-entries/bulk_post/',
      { component_id: componentId, posted },
    );
  },
  exempt(id: number, exempt: boolean) {
    return apiClient.post<ScoreEntry>(`/score-entries/${id}/exempt/`, { exempt });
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
  kind: 'item' | 'category' | 'calculation';
  id: number;
  name: string;
  percentage: number | null;
  /** C6: 'scorm' when the column is fed by a SCORM package. */
  source?: 'scorm' | null;
  /** Entry notes; for SCORM columns, completion/success status. */
  notes?: string;
  status?: string;
  children?: GradebookReportNode[];
}

export interface CalculationColumnInfo {
  id: number;
  name: string;
  formula: string;
  is_published: boolean;
  weight: number;
  value: number | null;
  percentage: number | null;
  error: string | null;
}

export interface GradebookReport {
  offering: number;
  student: number;
  aggregation: string;
  overall_grade_mode?: OverallGradeMode;
  auto_zero_enabled?: boolean;
  calculation_columns?: CalculationColumnInfo[];
  points_earned?: number | null;
  points_possible?: number | null;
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
  points_earned?: number | null;
  points_possible?: number | null;
  calculation_values?: Record<string, number | null>;
  letter_grade: string | null;
  grade_point: string | null;
  grading_scale_name: string | null;
}

export interface GradebookReportRoster {
  offering: number;
  aggregation: string;
  overall_grade_mode?: OverallGradeMode;
  overall_grade_formula?: string;
  auto_zero_enabled?: boolean;
  calculation_columns?: CalculationColumnInfo[];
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

export type OverallGradeMode = 'weighted' | 'points' | 'advanced';

export interface GridComponent {
  id: number;
  name: string;
  max_score: string;
  weight: string;
  category_id: number | null;
  hidden: boolean;
  is_extra_credit: boolean;
  due_at: string | null;
  scorm_package_id?: number | null;
  source?: 'scorm' | null;
}

export interface GridCategory {
  id: number;
  name: string;
  parent_id: number | null;
  weight: string;
  aggregation: string;
  hidden: boolean;
}

export interface GridCalculationColumn {
  id: number;
  name: string;
  formula: string;
  is_published: boolean;
  weight: string;
}

export interface GridStudentScore {
  component_id: number;
  score_id: number | null;
  earned_score: string | null;
  status: string;
  is_posted: boolean;
  is_excluded: boolean;
  notes?: string;
}

export interface ScoringGridPayload {
  offering_id: number;
  overall_grade_mode: OverallGradeMode;
  overall_grade_formula: string;
  auto_zero_enabled: boolean;
  aggregation: string;
  components: GridComponent[];
  categories: GridCategory[];
  calculation_columns: GridCalculationColumn[];
  students: Array<{
    id: number;
    name: string;
    staff_id: string;
    avatar_url?: string | null;
    scores: GridStudentScore[];
    total: number;
    letter_grade: string | null;
    points_earned: number | null;
    points_possible: number | null;
    calculation_values: Record<string, number | null>;
  }>;
}

export const scoringApi = {
  grid(offeringId: number) {
    return apiClient.get<ScoringGridPayload>(`/score-entries/scoring_grid/?offering_id=${offeringId}`);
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


// ── Gradebook settings / categories / calculation columns (P1) ────

export interface GradebookSettings {
  id: number;
  course_offering: number;
  aggregation: string;
  auto_zero_enabled: boolean;
  overall_grade_mode: OverallGradeMode;
  overall_grade_formula: string;
  show_overall_grade_to_students: boolean;
  updated_at: string;
}

export const gradebookSettingsApi = {
  list(offeringId: number) {
    return apiClient.get<PaginatedResponse<GradebookSettings>>(
      '/gradebook-settings/',
      { params: { offering_id: String(offeringId) } },
    );
  },
  create(data: Partial<GradebookSettings> & { course_offering: number }) {
    return apiClient.post<GradebookSettings>('/gradebook-settings/', data);
  },
  update(id: number, data: Partial<GradebookSettings>) {
    return apiClient.patch<GradebookSettings>(`/gradebook-settings/${id}/`, data);
  },
};

export interface GradeCategory {
  id: number;
  course_offering: number;
  parent: number | null;
  name: string;
  aggregation: string;
  weight: string;
  keep_highest: number;
  drop_lowest: number;
  aggregate_only_graded: boolean;
  hidden: boolean;
  order: number;
}

export const gradeCategoriesApi = {
  list(offeringId: number) {
    return apiClient.get<PaginatedResponse<GradeCategory>>('/grade-categories/', {
      params: { offering_id: String(offeringId) },
    });
  },
  create(data: Partial<GradeCategory> & { course_offering: number; name: string }) {
    return apiClient.post<GradeCategory>('/grade-categories/', data);
  },
  update(id: number, data: Partial<GradeCategory>) {
    return apiClient.patch<GradeCategory>(`/grade-categories/${id}/`, data);
  },
  remove(id: number) {
    return apiClient.delete(`/grade-categories/${id}/`);
  },
};

export interface CalculationColumn {
  id: number;
  offering: number;
  name: string;
  formula: string;
  is_published: boolean;
  weight: string;
}

export const calculationColumnsApi = {
  list(offeringId: number) {
    return apiClient.get<PaginatedResponse<CalculationColumn>>(
      '/calculation-columns/',
      { params: { offering: String(offeringId) } },
    );
  },
  create(data: {
    offering: number;
    name: string;
    formula: string;
    is_published?: boolean;
    weight?: string;
  }) {
    return apiClient.post<CalculationColumn>('/calculation-columns/', data);
  },
  update(id: number, data: Partial<CalculationColumn>) {
    return apiClient.patch<CalculationColumn>(`/calculation-columns/${id}/`, data);
  },
  remove(id: number) {
    return apiClient.delete(`/calculation-columns/${id}/`);
  },
};
