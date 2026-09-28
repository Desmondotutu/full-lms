import apiClient from './client';
import type { Announcement } from '@/types/models';

export const announcementsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<Announcement[]>('/announcements/', { params });
  },
  get(id: number) {
    return apiClient.get<Announcement>(`/announcements/${id}/`);
  },
  create(data: Partial<Announcement>) {
    return apiClient.post<Announcement>('/announcements/', data);
  },
  update(id: number, data: Partial<Announcement>) {
    return apiClient.patch<Announcement>(`/announcements/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/announcements/${id}/`);
  },
  publish(id: number) {
    return apiClient.post<Announcement>(`/announcements/${id}/publish/`);
  },
  unpublish(id: number) {
    return apiClient.post<Announcement>(`/announcements/${id}/unpublish/`);
  },
};
