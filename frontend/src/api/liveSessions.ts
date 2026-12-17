/**
 * Live classroom API (Phase 3, Sprint 17).
 *
 * Two refusal shapes come out of this module and the distinction matters:
 *
 * - **403** `{code, detail}` — about the *actor*. Not on the roster, not this
 *   course's instructor, not entitled to the recording.
 * - **409** `{code, detail, remediation?}` — about the *class*. It overlaps
 *   another, the provider is not wired, it has already ended.
 *
 * The join endpoint returns a **finished** launch url. The SPA never
 * assembles the signed OIDC parameters itself — if it did, a student could
 * mint a launch for a class they are not enrolled in.
 */
import apiClient from './client';

export type LiveProviderKey = 'google_meet' | 'zoom' | 'microsoft_teams';
export type LiveStatus = 'scheduled' | 'live' | 'ended' | 'cancelled';

export interface LiveProvider {
  id: number;
  key: LiveProviderKey;
  name: string;
  /** False when the provider is registered but has no tool behind it. */
  is_available: boolean;
  /** Why it cannot be chosen — an empty string when it can. */
  unavailable_reason: string;
  requires_oauth: boolean;
  tool: string | null;
}

export interface LiveSession {
  id: number;
  course_offering: number;
  course: string;
  course_code: string;
  provider: LiveProviderKey;
  provider_name: string;
  title: string;
  agenda: string;
  starts_at: string;
  ends_at: string;
  duration_minutes: number;
  status: LiveStatus;
  status_display: string;
  join_url: string;
  is_open: boolean;
  created_by: string;
  student_recording_access: boolean;
  recording_count: number;
  attendance_count: number;
}

export interface LiveRecording {
  id: number;
  title: string;
  duration_seconds: number;
  size_bytes: number;
  mime_type: string;
  state: 'processing' | 'ready' | 'failed';
  is_playable: boolean;
  available_at: string | null;
  can_play: boolean;
  download_url: string;
}

/** One row of the register: evidence that this person launched into the room. */
export interface AttendanceEntry {
  user: number;
  student: string;
  enrollment: number | null;
  is_host: boolean;
  join_count: number;
  minutes_attended: number;
  first_joined_at: string;
  last_joined_at: string;
  /** False would mean the row was written by hand rather than by a launch. */
  from_launch: boolean;
}

export interface LiveRegister {
  session: number;
  starts_at: string;
  ends_at: string;
  attended: AttendanceEntry[];
  absent: { enrollment: number; student: string; status: 'absent' }[];
  counts: { attended: number; absent: number };
}

export interface LiveRefusal {
  code: string;
  detail: string;
  remediation: { action: string; detail?: string } | null;
}

export interface SchedulePayload {
  course_offering: number;
  provider: LiveProviderKey;
  title: string;
  starts_at: string;
  duration_minutes: number;
  agenda?: string;
  student_recording_access?: boolean;
}

export const STATUS_STYLE: Record<LiveStatus, string> = {
  scheduled: 'bg-blue-100 text-blue-800',
  live: 'bg-green-100 text-green-800',
  ended: 'bg-neutral-100 text-neutral-600',
  cancelled: 'bg-neutral-100 text-neutral-500 line-through',
};

/** A room that can be entered right now. */
export function isJoinable(session: LiveSession): boolean {
  return session.status !== 'cancelled' && session.status !== 'ended';
}

/** Pull a `{code, detail, remediation}` out of a failed request. */
export function asLiveRefusal(error: unknown): LiveRefusal | null {
  const payload = (error as { response?: { data?: unknown } })?.response?.data;
  if (!payload || typeof payload !== 'object') return null;
  const body = payload as Partial<LiveRefusal>;
  if (typeof body.detail !== 'string') return null;
  return {
    code: typeof body.code === 'string' ? body.code : 'error',
    detail: body.detail,
    remediation: body.remediation ?? null,
  };
}

export function isPermissionRefusal(error: unknown): boolean {
  const status = (error as { response?: { status?: number } })?.response?.status;
  return status === 403;
}

export const liveSessionsApi = {
  list: (params?: { course_offering?: number }) =>
    apiClient.get<{ count: number; results: LiveSession[]; timezone: string }>(
      '/lti/live-sessions/',
      { params },
    ),

  /** The courses this caller may schedule into — same rule as the check. */
  offerings: () =>
    apiClient.get<{
      results: { id: number; course: string; code: string; section: string }[];
    }>('/lti/live-sessions/offerings/'),

  get: (id: number) => apiClient.get<LiveSession>(`/lti/live-sessions/${id}/`),

  schedule: (payload: SchedulePayload) =>
    apiClient.post<LiveSession>('/lti/live-sessions/', payload),

  /** Returns a signed launch url — one click, no second login. */
  join: (id: number) =>
    apiClient.post<{ room_url: string; launch_url: string }>(
      `/lti/live-sessions/${id}/join/`,
    ),

  end: (id: number) => apiClient.post<LiveSession>(`/lti/live-sessions/${id}/end/`),

  cancel: (id: number, reason = '') =>
    apiClient.post<LiveSession>(`/lti/live-sessions/${id}/cancel/`, { reason }),

  register: (id: number) => apiClient.get<LiveRegister>(`/lti/live-sessions/${id}/attendance/`),

  recordings: (id: number) =>
    apiClient.get<LiveRecording[]>(`/lti/live-sessions/${id}/recordings/`),

  providers: (onlyAvailable = false) =>
    apiClient.get<{ results: LiveProvider[] }>('/lti/live-providers/', {
      params: onlyAvailable ? { available: '1' } : undefined,
    }),
};
