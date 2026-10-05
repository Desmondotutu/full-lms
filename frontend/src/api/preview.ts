import apiClient from './client';

export interface StudentPreviewState {
  active: boolean;
  course_id?: number;
  course_code?: string;
  course_title?: string;
}

export const studentPreviewApi = {
  enter(courseId: number) {
    return apiClient.post<StudentPreviewState>(
      '/progress-reports/student-preview/enter/',
      { course_id: courseId },
    );
  },
  exit() {
    return apiClient.post<StudentPreviewState>(
      '/progress-reports/student-preview/exit/',
    );
  },
  state() {
    return apiClient.get<StudentPreviewState>(
      '/progress-reports/student-preview/state/',
    );
  },
};
