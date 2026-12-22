import apiClient from './client';
import type { PaginatedResponse } from './pagination';
import type {
  CourseListEntry,
  Course,
  CourseOffering,
  CourseModule,
  ContentItem,
} from '@/types/models';

export const coursesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CourseListEntry>>('/courses/', { params });
  },
  get(id: number) {
    return apiClient.get<Course>(`/courses/${id}/`);
  },
  create(data: Partial<Course>) {
    return apiClient.post<Course>('/courses/', data);
  },
  update(id: number, data: Partial<Course>) {
    return apiClient.patch<Course>(`/courses/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/courses/${id}/`);
  },
  favorite(id: number) {
    return apiClient.post<{ favorited: boolean }>(`/courses/${id}/favorite/`);
  },
  unfavorite(id: number) {
    return apiClient.delete<{ favorited: boolean }>(`/courses/${id}/favorite/`);
  },
  /**
   * T-BB-12 — course export/archive. `scope=archive` includes the archived
   * history; the server streams JSON or a ZIP, so this asks for a blob and
   * the caller saves it.
   */
  exportCourse(id: number, scope: 'content' | 'archive' = 'content', format: 'json' | 'zip' = 'json') {
    return apiClient.get<Blob>(`/courses/${id}/export/`, {
      params: { scope, as: format },
      responseType: 'blob',
    });
  },
};

export const offeringsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CourseOffering>>('/offerings/', { params });
  },
  get(id: number) {
    return apiClient.get<CourseOffering>(`/offerings/${id}/`);
  },
  create(data: Partial<CourseOffering>) {
    return apiClient.post<CourseOffering>('/offerings/', data);
  },
  selfEnroll(offeringId: number, accessCode?: string) {
    return apiClient.post<{ detail: string; enrollment_id: number }>(
      `/offerings/${offeringId}/self_enroll/`,
      accessCode ? { access_code: accessCode } : {},
    );
  },
  displaySettings(offeringId: number) {
    return apiClient.get<CourseOffering>(`/offerings/${offeringId}/display-settings/`);
  },
  updateDisplaySettings(offeringId: number, data: FormData) {
    return apiClient.patch<CourseOffering>(
      `/offerings/${offeringId}/display-settings/`,
      data,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
  },
  update(id: number, data: Partial<CourseOffering>) {
    return apiClient.patch<CourseOffering>(`/offerings/${id}/`, data);
  },
};

export const modulesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CourseModule>>('/modules/', { params });
  },
  get(id: number) {
    return apiClient.get<CourseModule>(`/modules/${id}/`);
  },
  create(data: Partial<CourseModule>) {
    return apiClient.post<CourseModule>('/modules/', data);
  },
  update(id: number, data: Partial<CourseModule>) {
    return apiClient.patch<CourseModule>(`/modules/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/modules/${id}/`);
  },
};

export const contentItemsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ContentItem>>('/content-items/', { params });
  },
  get(id: number) {
    return apiClient.get<ContentItem>(`/content-items/${id}/`);
  },
  create(data: Partial<ContentItem>) {
    return apiClient.post<ContentItem>('/content-items/', data);
  },
  update(id: number, data: Partial<ContentItem>) {
    return apiClient.patch<ContentItem>(`/content-items/${id}/`, data);
  },
};

/**
 * T-BB-01 — batch edit. One action over many content items; the server applies
 * every change in a single transaction and audits each item.
 */
export interface BatchEditPayload {
  course_id: number;
  item_ids: number[];
  action: 'update' | 'delete';
  changes?: {
    release_at?: string | null;
    hide_at?: string | null;
    is_published?: boolean;
    module_id?: number;
  };
  shift_days?: number;
  confirm_delete?: boolean;
}

export interface BatchEditResult {
  action: 'update' | 'delete';
  updated?: number;
  deleted?: number;
}

export const batchEditApi = {
  apply(payload: BatchEditPayload) {
    return apiClient.post<BatchEditResult>('/batch-edit/', payload);
  },
};

// ── Course Versions ──────────────────────────────────────────────

export interface CourseVersion {
  id: number;
  course: number;
  version_number: number;
  state: string;
  review_notes: string;
  snapshot: Record<string, unknown>;
  created_by: number;
  changed_by_name: string;
  published_at: string | null;
  archived_at: string | null;
  created_at: string;
}

export const versionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<CourseVersion[]>('/course-versions/', { params });
  },
  get(id: number) {
    return apiClient.get<CourseVersion>(`/course-versions/${id}/`);
  },
};

// ── Public guest catalogue (P3 A9) ────────────────────────────────────────
// Anonymous read of published courses only; enrolment still needs sign-in.

export interface PublicProgramme {
  id: number;
  code: string;
  name: string;
  description: string;
  program_type: string;
  course_count: number;
}

export interface PublicCatalogCourse {
  id: number;
  code: string;
  title: string;
  description: string;
  learning_objectives?: string;
  credits: number;
  level: string;
  department_name: string | null;
  program: { id: number; code: string; name: string } | null;
  banner_image: string | null;
  banner_alt_text: string;
  banner_is_decorative: boolean;
  theme_color: string;
  banner_style: 'gradient' | 'solid' | 'image';
  open_offering_count: number;
  offerings?: PublicCatalogOffering[];
}

export interface PublicCatalogOffering {
  id: number;
  section: string;
  term_name: string;
  instructor_name: string | null;
  schedule_days: string;
  schedule_start_time: string | null;
  schedule_end_time: string | null;
  location: string;
  self_enrollment_enabled: boolean;
  requires_access_code: boolean;
}

export const publicCatalogApi = {
  list(params?: { program?: string; search?: string }) {
    return apiClient.get<{
      programmes: PublicProgramme[];
      courses: PublicCatalogCourse[];
    }>('/public-catalog/', { params });
  },
  get(courseId: number) {
    return apiClient.get<PublicCatalogCourse>(`/public-catalog/${courseId}/`);
  },
};

// ── Copy Content between courses (P3 B2) ─────────────────────────────────

export interface ContentCopyPayload {
  source_course: number;
  target_course: number;
  module_ids: number[];
  content_item_ids: number[];
}

export interface ContentCopyResult {
  detail: string;
  modules_copied: number;
  content_items_copied: number;
  blocks_copied: number;
  module_id_map: Record<string, number>;
  content_item_id_map: Record<string, number>;
  warnings: string[];
}

export const contentCopyApi = {
  copy(payload: ContentCopyPayload) {
    return apiClient.post<ContentCopyResult>('/content-copy/copy/', payload);
  },
};
