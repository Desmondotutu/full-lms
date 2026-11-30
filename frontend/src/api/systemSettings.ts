/** System Settings API (D3/D5 admin configuration) */

import apiClient from './client';

export interface SystemSettings {
  course_map_covered_rule: {
    rule: 'content_completed_and_graded_submitted' | 'content_viewed_only' | 'content_completed_and_graded_passed';
    description: string;
  };
  workflow_authoring_roles: {
    roles: string[];
    description: string;
  };
  workflow_custom_events_allowed: {
    allowed: boolean;
    description: string;
  };
  virtual_classroom_enabled: {
    enabled: boolean;
    description: string;
  };
  migration_mode: {
    mode: 'import_historical' | 'start_fresh';
    description: string;
  };
  blackboard_parity_features: {
    features: string[];
    description: string;
  };
}

export interface UpdateSettingsPayload {
  settings: Partial<SystemSettings>;
}

export const systemSettingsApi = {
  list: async () => {
    const response = await apiClient.get<SystemSettings>('/system-settings/');
    return response.data;
  },

  update: async (payload: UpdateSettingsPayload) => {
    const response = await apiClient.post('/system-settings/update/', payload);
    return response.data;
  },
};
