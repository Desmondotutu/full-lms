import apiClient from './client';

export interface InAppNotification {
  id: number;
  notification_type: string;
  title: string;
  body: string;
  is_read: boolean;
  read_at: string | null;
  link_url: string;
  metadata: Record<string, any>;
  created_at: string;
}

export interface UnreadCount {
  unread_count: number;
}

export const notificationsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<InAppNotification[]>('/notifications/', { params });
  },
  unreadCount() {
    return apiClient.get<UnreadCount>('/notifications/unread_count/');
  },
  markRead(id: number) {
    return apiClient.post<InAppNotification>(`/notifications/${id}/mark_read/`);
  },
  markAllRead() {
    return apiClient.post<{ marked_read: number }>('/notifications/mark_all_read/');
  },
};
