import apiClient from './client';
import type { PlatformInfo } from '@/types/models';

export const platformApi = {
  info() {
    return apiClient.get<PlatformInfo>('/platform-info/');
  },
};
