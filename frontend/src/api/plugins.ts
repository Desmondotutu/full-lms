import apiClient from '@/api/client';

export interface PluginNavEntry {
  key: string;
  label: string;
  path: string;
}

export interface PluginInfo {
  slug: string;
  name: string;
  version: string;
  description: string;
  core: boolean;
  enabled: boolean;
  nav: PluginNavEntry[];
}

export const pluginsApi = {
  list: () => apiClient.get<{ plugins: PluginInfo[] }>('/plugins/'),
};
