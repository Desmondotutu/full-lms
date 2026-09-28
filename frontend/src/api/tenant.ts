import apiClient from './client';
import type { TenantInfo } from '@/types/models';

export const tenantApi = {
  info() {
    return apiClient.get<TenantInfo>('/tenant-info/');
  },
};
