import apiClient from './client';
import type { Enrollment, AddDropRequest } from '@/types/models';

export const enrollmentsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<Enrollment[]>('/enrollments/', { params });
  },
  get(id: number) {
    return apiClient.get<Enrollment>(`/enrollments/${id}/`);
  },
  create(data: { student: number; course_offering: number }) {
    return apiClient.post<Enrollment>('/enrollments/', data);
  },
  drop(id: number, reason?: string) {
    return apiClient.post<Enrollment>(`/enrollments/${id}/drop/`, { reason });
  },
};

export const addDropRequestsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<AddDropRequest[]>('/add-drop-requests/', { params });
  },
  create(data: { student: number; course_offering: number; request_type: string; reason?: string }) {
    return apiClient.post<AddDropRequest>('/add-drop-requests/', data);
  },
  approve(id: number, notes?: string) {
    return apiClient.post<AddDropRequest>(`/add-drop-requests/${id}/approve/`, { notes });
  },
  deny(id: number, notes?: string) {
    return apiClient.post<AddDropRequest>(`/add-drop-requests/${id}/deny/`, { notes });
  },
};
