import apiClient from './client';

export interface PreviewUser {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  role: string;
}

export interface StudentPreviewState {
  active: boolean;
  course_id?: number;
  course_code?: string;
  course_title?: string;
  offering_id?: number;
  enrollment_id?: number;
  preview_user?: PreviewUser | null;
}

export interface StudentPreviewItem {
  id: number;
  title: string;
  content_type: string;
  order: number;
  is_formative: boolean;
  container_type?: string;
  locked: boolean;
  lock_reason: string;
  progress_status: 'not_started' | 'started' | 'completed';
}

export interface StudentPreviewModule {
  id: number;
  title: string;
  order: number;
  description?: string;
  container_type?: string;
  content_items: StudentPreviewItem[];
}

export const studentPreviewApi = {
  /** Enter preview: creates the `_previewuser` student + enrollment. */
  enter(courseId: number) {
    return apiClient.post<StudentPreviewState>(
      '/progress-reports/student-preview/enter/',
      { course_id: courseId },
    );
  },
  /** Leave preview. delete_data=true removes the preview student + data. */
  exit(deleteData = false) {
    return apiClient.post<StudentPreviewState & { deleted: boolean }>(
      '/progress-reports/student-preview/exit/',
      { delete_data: deleteData },
    );
  },
  state() {
    return apiClient.get<StudentPreviewState>(
      '/progress-reports/student-preview/state/',
    );
  },
  /** The course rendered with the preview student's eyes + progress. */
  learnerView(courseId: number) {
    return apiClient.get<{
      course_id: number;
      preview: boolean;
      preview_user: PreviewUser | null;
      modules: StudentPreviewModule[];
    }>('/progress-reports/student-preview/', {
      params: { course_id: String(courseId) },
    });
  },
};
