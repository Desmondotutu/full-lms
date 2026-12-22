import apiClient from './client';

/**
 * Activity analytics API (P2 item 9): per-student Course Activity,
 * Retention Center, named course reports, assessment Student Activity
 * Details. Every endpoint is instructor-only server-side; a learner's
 * call gets 403, so components using this client must only mount for
 * course staff.
 */

export interface StudentAlert {
  rule: 'inactive' | 'missed_work' | 'low_grade';
  label: string;
  days_inactive?: number;
  missed_count?: number;
  grade_percent?: number;
}

export interface MissedDueDate {
  type: 'component' | 'assignment' | 'assessment';
  id: number;
  title: string;
  due_at: string | null;
}

export interface StudentActivityRow {
  student_id: number;
  student_name: string;
  email: string | null;
  enrollment_id: number;
  enrolled_at: string | null;
  last_access_at: string | null;
  first_access_at: string | null;
  course_access_count: number;
  platform_last_access_at: string | null;
  last_activity_at: string | null;
  days_inactive: number | null;
  missed_count: number;
  missed: MissedDueDate[];
  message_count: number;
  discussion_post_count: number;
  discussion_thread_count: number;
  grade_percent: number | null;
  grade_letter: string | null;
  grade_source: string | null;
  alerts: StudentAlert[];
  at_risk: boolean;
}

export interface RetentionThresholds {
  enabled: boolean;
  inactivity_days: number;
  missed_threshold: number;
  grade_below_percent: number;
  configured: boolean;
}

export interface StudentActivityPayload {
  offering_id: number;
  generated_at: string;
  thresholds: RetentionThresholds;
  students: StudentActivityRow[];
  at_risk_count: number;
}

export interface RetentionAlert {
  id: number;
  offering_id: number;
  student_id: number;
  student_name: string;
  rule: 'inactive' | 'missed_work' | 'low_grade';
  rule_label: string;
  status: 'active' | 'acknowledged' | 'dismissed' | 'resolved';
  detail: Record<string, unknown>;
  first_triggered_at: string | null;
  last_triggered_at: string | null;
  resolved_at: string | null;
  acknowledged_at: string | null;
  dismissed_at: string | null;
}

export interface RetentionPayload {
  offering_id: number;
  enabled: boolean;
  thresholds: RetentionThresholds;
  evaluated_at: string;
  at_risk_students?: number;
  alerts: RetentionAlert[];
}

export interface CourseReportMeta {
  slug: string;
  title: string;
  description: string;
  parameters: string[];
  requires_student: boolean;
}

export interface CourseReportResult {
  slug: string;
  title: string;
  description: string;
  offering: { id: number; course_code: string; course_title: string; section: string };
  parameters: { date_from: string | null; date_to: string | null; student_id: number | null };
  generated_at: string;
  headers: string[];
  rows: (string | number)[][];
  row_count: number;
}

export interface ReportParams {
  date_from?: string;
  date_to?: string;
  student_id?: number;
}

export interface AssessmentAttemptActivity {
  attempt_id: number;
  attempt_number: number;
  status: string;
  started_at: string | null;
  submitted_at: string | null;
  last_activity_at: string | null;
  time_spent_seconds: number | null;
  percentage: number | null;
  passed: boolean | null;
}

export interface AssessmentStudentActivityRow {
  student_id: number;
  student_name: string;
  attempt_count: number;
  first_access_at: string | null;
  last_access_at: string | null;
  total_time_spent_seconds: number;
  attempts: AssessmentAttemptActivity[];
}

export interface AssessmentStudentActivityPayload {
  assessment: {
    id: number;
    title: string;
    offering_id: number;
    status: string;
    close_at: string | null;
  };
  generated_at: string;
  students: AssessmentStudentActivityRow[];
}

function cleanParams(params: ReportParams): Record<string, string | number> {
  const out: Record<string, string | number> = {};
  if (params.date_from) out.date_from = params.date_from;
  if (params.date_to) out.date_to = params.date_to;
  if (params.student_id) out.student_id = params.student_id;
  return out;
}

export const activityAnalyticsApi = {
  studentActivity(offeringId: number) {
    return apiClient.get<StudentActivityPayload>(
      `/offerings/${offeringId}/analytics/students/`,
    );
  },
  retention(offeringId: number) {
    return apiClient.get<RetentionPayload>(
      `/offerings/${offeringId}/analytics/retention/`,
    );
  },
  updateRetentionThresholds(
    offeringId: number,
    thresholds: Omit<RetentionThresholds, 'configured'>,
  ) {
    return apiClient.put<RetentionPayload>(
      `/offerings/${offeringId}/analytics/retention/`,
      thresholds,
    );
  },
  retentionAlertAction(
    offeringId: number,
    alertId: number,
    action: 'acknowledge' | 'dismiss' | 'reopen',
  ) {
    return apiClient.post<RetentionAlert>(
      `/offerings/${offeringId}/analytics/retention/alerts/${alertId}/`,
      { action },
    );
  },
  reportCatalogue(offeringId: number) {
    return apiClient.get<{ offering_id: number; reports: CourseReportMeta[] }>(
      `/offerings/${offeringId}/analytics/reports/`,
    );
  },
  runReport(offeringId: number, slug: string, params: ReportParams) {
    return apiClient.get<CourseReportResult>(
      `/offerings/${offeringId}/analytics/reports/${slug}/`,
      { params: { ...cleanParams(params), format: 'json' } },
    );
  },
  downloadReport(
    offeringId: number,
    slug: string,
    params: ReportParams,
    format: 'csv' | 'pdf',
  ) {
    return apiClient.get<Blob>(
      `/offerings/${offeringId}/analytics/reports/${slug}/`,
      { params: { ...cleanParams(params), format }, responseType: 'blob' },
    );
  },
  assessmentStudentActivity(assessmentId: number) {
    return apiClient.get<AssessmentStudentActivityPayload>(
      `/assessments/${assessmentId}/student-activity/`,
    );
  },
};

/** Save a downloaded report blob under the server's filename convention. */
export function saveReportBlob(blob: Blob, slug: string, offeringId: number, format: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `${slug}-offering-${offeringId}.${format}`;
  anchor.click();
  URL.revokeObjectURL(url);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return 'Never';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}
