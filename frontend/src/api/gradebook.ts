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
};
