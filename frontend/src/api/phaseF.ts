import apiClient from './client';

// ── SCORM runtime (row #18) ──────────────────────────────────────────────

export interface ScormRuntimeState {
  id: number;
  package: number;
  student: number;
  completion_status: 'completed' | 'incomplete' | 'unknown';
  success_status: 'passed' | 'failed' | 'unknown';
  score_raw: string | null;
  session_seconds: number;
  started_at: string;
  updated_at: string;
}

export interface ScormRollupRow {
  package_id: number;
  title: string;
  version: string;
  enrolled: number;
  attempted: number;
  completed: number;
  passed: number;
  avg_score: number | null;
}

export const scormRuntimeApi = {
  commit(
    packageId: number,
    data: {
      completion_status?: string;
      success_status?: string;
      score_raw?: number;
      session_seconds?: number;
    },
  ) {
    return apiClient.put<ScormRuntimeState>(
      `/scorm-runtime/${packageId}/commit/`,
      data,
    );
  },
  offeringRollup(offeringId: number) {
    return apiClient.get<{ offering_id: number; packages: ScormRollupRow[] }>(
      '/scorm-runtime/offering-rollup/',
      { params: { offering_id: String(offeringId) } },
    );
  },
};

// ── Content-item discussion channels ─────────────────────────────────────

export interface ItemChatLink {
  linked: boolean;
  channel: { id: number; name: string; offering: number; description: string } | null;
}

export const itemChatApi = {
  get(itemId: number) {
    return apiClient.get<ItemChatLink>(`/item-chat/${itemId}/`);
  },
  link(itemId: number) {
    return apiClient.post<ItemChatLink>('/item-chat/', { item_id: itemId });
  },
};

// ── Notification preferences + digest ────────────────────────────────────

export interface NotificationPreference {
  event: string;
  in_app: boolean;
  email: boolean;
  digest: boolean;
}

export interface NotificationDigest {
  user_id: number;
  total_unread: number;
  groups: Array<{
    type: string;
    label: string;
    count: number;
    items: Array<{ title: string; link_url: string; created_at: string }>;
  }>;
  text: string;
}

export const notificationPrefsApi = {
  list() {
    return apiClient.get<NotificationPreference[]>('/notification-preferences/');
  },
  update(event: string, data: Partial<Omit<NotificationPreference, 'event'>>) {
    return apiClient.put<NotificationPreference>(
      `/notification-preferences/${event}/`,
      data,
    );
  },
  digest() {
    return apiClient.get<NotificationDigest>('/notification-preferences/digest/');
  },
};
