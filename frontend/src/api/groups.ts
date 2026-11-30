import apiClient from './client';
import type { PaginatedResponse } from './pagination';
import type { GroupSet } from '@/types/models';

export const groupsApi = {
  list(offeringId: number) {
    // Paginated by the backend ({count, next, previous, results}) — unpack
    // with unpackList(); treating the envelope as an array crashed the
    // Groups panel with "sets.map is not a function".
    return apiClient.get<GroupSet[] | PaginatedResponse<GroupSet>>('/group-sets/', {
      params: { offering: String(offeringId) },
    });
  },
  create(data: {
    offering: number;
    name: string;
    enroll_type?: GroupSet['enroll_type'];
    max_group_size?: number | null;
  }) {
    return apiClient.post<GroupSet>('/group-sets/', data);
  },
  remove(id: number) {
    return apiClient.delete(`/group-sets/${id}/`);
  },
  addGroup(id: number, name: string, description = '') {
    return apiClient.post(`/group-sets/${id}/add_group/`, {
      name,
      description,
    });
  },
  distribute(id: number, groupCount: number) {
    return apiClient.post(`/group-sets/${id}/distribute/`, {
      group_count: groupCount,
    });
  },
  copy(id: number, name: string) {
    return apiClient.post(`/group-sets/${id}/copy/`, { name });
  },
  assign(id: number, groupId: number, enrollmentIds: number[]) {
    return apiClient.post(`/group-sets/${id}/assign/`, {
      group_id: groupId,
      enrollment_ids: enrollmentIds,
    });
  },
  join(id: number, groupId: number) {
    return apiClient.post(`/group-sets/${id}/join/`, { group_id: groupId });
  },
  leave(id: number) {
    return apiClient.post(`/group-sets/${id}/leave/`);
  },
  myGroup(id: number) {
    return apiClient.get<{ group: { id: number; name: string } | null }>(
      `/group-sets/${id}/my_group/`,
    );
  },
};
