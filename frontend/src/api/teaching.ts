import apiClient from './client';
import type { TeachingAssignment } from '@/types/models';

export interface CourseCopyResult {
  detail: string;
  new_offering_id: number;
  new_offering: string;
  modules_copied: number;
  content_items_copied: number;
  assessment_components_copied: number;
  warnings: string[];
}

export const teachingApi = {
  listAssignments(params?: Record<string, string>) {
    return apiClient.get('/teaching-assignments/', { params });
  },
  createAssignment(data: { offering: number; user: number; role: string }) {
    return apiClient.post<TeachingAssignment>('/teaching-assignments/', data);
  },
  deleteAssignment(id: number) {
    return apiClient.delete(`/teaching-assignments/${id}/`);
  },
  copyCourse(data: {
    source_offering: number;
    target_term: number;
    section?: string;
    target_course?: number;
  }) {
    return apiClient.post<CourseCopyResult>('/course-copy/copy/', data);
  },
};
