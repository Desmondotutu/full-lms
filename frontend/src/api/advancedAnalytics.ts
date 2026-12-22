import apiClient from './client';

export interface ScatterPoint {
  student_id: number;
  student_name: string;
  completion: number | null;
  grade_pct: number | null;
}

export interface SubmissionSummaryComponent {
  component_id: number;
  name: string;
  graded: number;
  late: number;
  pending: number;
  missing: number;
  excused: number;
}

export interface RollupOffering {
  offering_id: number;
  course_code: string;
  course_title: string;
  section: string;
  status: string;
  total_students: number;
  completed_students: number;
  avg_grade: number | null;
}

export const advancedAnalyticsApi = {
  scatter(offeringId: number) {
    return apiClient.get<{ offering_id: number; points: ScatterPoint[] }>('/analytics/', {
      params: { kind: 'scatter', offering_id: offeringId },
    });
  },
  submissions(offeringId: number) {
    return apiClient.get<{ offering_id: number; components: SubmissionSummaryComponent[] }>('/analytics/', {
      params: { kind: 'submissions', offering_id: offeringId },
    });
  },
  rollup(institutionId?: number) {
    // institution_id is optional server-side when exactly one
    // institution exists (single-tenant deployment); admins only.
    return apiClient.get<{ institution_id: number; offerings: RollupOffering[] }>('/analytics/', {
      params: institutionId
        ? { kind: 'rollup', institution_id: institutionId }
        : { kind: 'rollup' },
    });
  },
};
