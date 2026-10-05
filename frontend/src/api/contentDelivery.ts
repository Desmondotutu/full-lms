import apiClient from './client';
import type {
  AccessibilityReport,
  AlternativeFormatsResponse,
  AvailabilityRule,
  ContentProgressEntry,
  ProgressMatrix,
} from '@/types/models';

export const contentProgressApi = {
  markStarted(itemId: number) {
    return apiClient.post<ContentProgressEntry>(
      `/content-progress/${itemId}/mark-started/`,
    );
  },
  markCompleted(itemId: number) {
    return apiClient.post<ContentProgressEntry>(
      `/content-progress/${itemId}/mark-completed/`,
    );
  },
  courseSummary(courseId: number) {
    return apiClient.get<{
      enrollment_id: number;
      course_id: number;
      items: Array<{
        content_item_id: number;
        status: 'not_started' | 'started' | 'completed';
        started_at: string | null;
        completed_at: string | null;
      }>;
    }>(`/content-progress/course/${courseId}/`);
  },
};

export const progressReportsApi = {
  offering(offeringId: number) {
    return apiClient.get<ProgressMatrix>('/progress-reports/offering/', {
      params: { offering_id: String(offeringId) },
    });
  },
};

export const availabilityRulesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<AvailabilityRule[]>('/availability-rules/', { params });
  },
  create(data: {
    content_item: number;
    rule_type: AvailabilityRule['rule_type'];
    params: Record<string, unknown>;
    description?: string;
  }) {
    return apiClient.post<AvailabilityRule>('/availability-rules/', data);
  },
  remove(id: number) {
    return apiClient.delete(`/availability-rules/${id}/`);
  },
};

export const accessibilityApi = {
  /** POST — course staff only; persists an immutable report. */
  runCheck(contentItemId: number, checkType?: 'html' | 'document') {
    return apiClient.post<AccessibilityReport>(
      '/content/accessibility-check/',
      {
        content_item_id: contentItemId,
        ...(checkType ? { check_type: checkType } : {}),
      },
    );
  },
  /** GET — latest report for the item (staff + enrolled students). */
  latestReport(contentItemId: number) {
    return apiClient.get<AccessibilityReport>(
      '/content/accessibility-check/',
      { params: { content_item_id: String(contentItemId) } },
    );
  },
  /** GET — Ally-style alternative-format inventory. */
  alternativeFormats(itemId: number) {
    return apiClient.get<AlternativeFormatsResponse>(
      `/content/${itemId}/alternative-formats/`,
    );
  },
};
