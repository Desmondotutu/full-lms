import apiClient from './client';
import type { ChatChannel, ChatMessage } from '@/types/models';

export const chatApi = {
  listChannels(params?: Record<string, string>) {
    return apiClient.get('/chat/channels/', { params });
  },
  getChannel(id: number) {
    return apiClient.get<ChatChannel>(`/chat/channels/${id}/`);
  },
  createChannel(data: Partial<ChatChannel>) {
    return apiClient.post<ChatChannel>('/chat/channels/', data);
  },
  updateChannel(id: number, data: Partial<ChatChannel>) {
    return apiClient.patch<ChatChannel>(`/chat/channels/${id}/`, data);
  },
  deactivateChannel(id: number) {
    return apiClient.delete(`/chat/channels/${id}/`);
  },
  listMessages(channelId: number, params?: Record<string, string>) {
    return apiClient.get(`/chat/channels/${channelId}/messages/`, { params });
  },
  sendMessage(channelId: number, body: string) {
    return apiClient.post<ChatMessage>(`/chat/channels/${channelId}/messages/`, { body });
  },
  deleteMessage(messageId: number) {
    return apiClient.delete<ChatMessage>(`/chat/messages/${messageId}/`);
  },
  pinMessage(messageId: number, pinned: boolean) {
    return apiClient.post<ChatMessage>(`/chat/messages/${messageId}/pin/`, { pinned });
  },
  setMembers(channelId: number, userIds: number[]) {
    return apiClient.post(`/chat/channels/${channelId}/set_members/`, { user_ids: userIds });
  },
  openDm(offering: number, userId: number) {
    return apiClient.post<ChatChannel>('/chat/channels/dm/', {
      offering,
      user_id: userId,
    });
  },
  listMembers(channelId: number) {
    return apiClient.get(`/chat/channels/${channelId}/members/`);
  },
};
