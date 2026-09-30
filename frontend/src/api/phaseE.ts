import apiClient from './client';

export interface StreamItem {
  kind:
    | 'deadline'
    | 'submission'
    | 'progress'
    | 'announcement'
    | 'calendar_deadline';
  title: string;
  course: string;
  at: string;
  url?: string | null;
  done?: boolean;
}

export const activityStreamApi = {
  get(limit = 20) {
    return apiClient.get<{ items: StreamItem[]; generated_at: string }>(
      '/activity-stream/',
      { params: { limit: String(limit) } },
    );
  },
};

export const calendarFeedApi = {
  get() {
    return apiClient.get<{ token: string; url: string }>(
      '/calendar-feed-token/',
    );
  },
  rotate() {
    return apiClient.post<{ token: string; url: string }>(
      '/calendar-feed-token/',
    );
  },
};

export function receiptPdfUrl(receiptId: number): string {
  return `/api/receipts/${receiptId}/pdf/`;
}

// ── SCORM packages (row #18) ─────────────────────────────────────────

export interface ScormPackage {
  id: number;
  course: number;
  course_code: string;
  title: string;
  version: string;
  manifest_identifier: string;
  launch_file: string;
  created_at: string;
  updated_at: string;
}

export const scormPackagesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<ScormPackage[]>('/scorm-packages/', { params });
  },
  create(data: FormData) {
    return apiClient.post<ScormPackage>('/scorm-packages/', data, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  remove(id: number) {
    return apiClient.delete(`/scorm-packages/${id}/`);
  },
};
