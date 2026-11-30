/**
 * Scheduling & resource management API (Phase 2, Sprint 10).
 *
 * Bookings over aircraft/instructors/students, duty-time policies and the
 * personal duty ledger, plus the dispatcher roster.
 *
 * A scheduling refusal is DATA, not a transport error: the backend answers
 * 409 with `{code, detail, alternatives}` (code ∈ conflict | duty |
 * type_certificate | prerequisite) so the UI can offer the alternative
 * slots instead of showing a dead end.
 */
import apiClient from './client';
import type { PaginatedResponse } from './pagination';

export type BookingType = 'flight' | 'simulator' | 'ground';
export type BookingStatus = 'scheduled' | 'completed' | 'cancelled';

export interface ResourceBooking {
  id: number;
  institution: number;
  booking_type: BookingType;
  aircraft_type: number | null;
  aircraft_type_code: string;
  tail_number: string;
  student: number | null;
  student_name: string;
  student_email: string;
  instructor: number | null;
  instructor_name: string;
  instructor_email: string;
  stage: number | null;
  start_at: string;
  end_at: string;
  duration_minutes: number;
  purpose: string;
  status: BookingStatus;
  notes: string;
  created_at: string;
  /** Present only on create/update responses. */
  duty_warnings?: DutyIssue[];
}

export interface DutyIssue {
  user_id: number;
  user: string;
  code: string;
  severity: 'warning' | 'blocked';
  window: string;
  message: string;
  used_hours: number;
  limit_hours: number;
  projected_hours: number;
  /** `hours` for the daily/weekly limits, `days` for the consecutive-days rule. */
  unit: 'hours' | 'days';
}

export interface SchedulingAlternative {
  start_at: string;
  end_at: string;
}

export type RefusalCode = 'conflict' | 'duty' | 'type_certificate' | 'prerequisite';

export interface SchedulingRefusal {
  code: RefusalCode;
  detail: string;
  alternatives: SchedulingAlternative[];
}

export interface BookingInput {
  booking_type: BookingType;
  aircraft_type?: number | null;
  tail_number?: string;
  student?: number | null;
  instructor?: number | null;
  stage?: number | null;
  start_at: string;
  end_at: string;
  purpose?: string;
}

export interface DutyTimePolicy {
  id: number;
  institution: number;
  name: string;
  authority: string;
  max_flight_hours_day: string;
  max_flight_hours_week: string;
  max_consecutive_days: number;
  warn_at_percent: number;
  hard_block: boolean;
  is_active: boolean;
}

export interface DutyWindow {
  name: 'day' | 'week' | 'consecutive_days';
  unit?: 'hours' | 'days';
  /** Uniform view of the numbers; the per-window keys below are kept too. */
  used?: number;
  severity?: 'warning' | 'blocked' | null;
  code?: string;
  date?: string;
  week_start?: string;
  week_end?: string;
  used_hours?: number;
  limit_hours?: number;
  percent?: number;
  days?: number;
  limit?: number;
  warned: boolean;
  breached: boolean;
}

export interface DutyReport {
  user_id: number;
  user?: string;
  date: string;
  enforced: boolean;
  policy: {
    id: number;
    name: string;
    authority: string;
    max_flight_hours_day: number;
    max_flight_hours_week: number;
    max_consecutive_days: number;
    warn_at_percent: number;
    hard_block: boolean;
  } | null;
  windows: DutyWindow[];
  /**
   * The ledger's structured verdict, one entry per rule that fired.
   *
   * This replaced a parallel list of prose strings: two representations of
   * the same rule drift apart, and only one of them could be styled.
   */
  issues: DutyIssue[];
  consecutive_days: number;
}

export interface SchedulePerson {
  id: number;
  email: string;
  name: string;
  role: string;
  type_codes: string[];
}

export const bookingsApi = {
  list(params?: Record<string, string>) {
    // `timezone` rides alongside the page envelope: the zone the instants in
    // `results` are to be read in, so the board and the booking form agree.
    return apiClient.get<PaginatedResponse<ResourceBooking> & { timezone?: string }>(
      '/aviation/bookings/',
      { params },
    );
  },
  create(data: BookingInput) {
    return apiClient.post<ResourceBooking>('/aviation/bookings/', data);
  },
  update(id: number, data: Partial<BookingInput & { status: BookingStatus }>) {
    return apiClient.patch<ResourceBooking>(`/aviation/bookings/${id}/`, data);
  },
  cancel(id: number, reason?: string) {
    return apiClient.post<ResourceBooking>(`/aviation/bookings/${id}/cancel/`, { reason });
  },
};

export const dutyStatusApi = {
  get(params?: { user?: string; date?: string }) {
    return apiClient.get<DutyReport>('/aviation/duty-status/', { params });
  },
};

export const dutyPoliciesApi = {
  list() {
    return apiClient.get<PaginatedResponse<DutyTimePolicy>>('/aviation/duty-policies/');
  },
  create(data: Partial<DutyTimePolicy>) {
    return apiClient.post<DutyTimePolicy>('/aviation/duty-policies/', data);
  },
  update(id: number, data: Partial<DutyTimePolicy>) {
    return apiClient.patch<DutyTimePolicy>(`/aviation/duty-policies/${id}/`, data);
  },
};

export const schedulePeopleApi = {
  list(params?: { role?: string; search?: string }) {
    return apiClient.get<{ count: number; results: SchedulePerson[] }>(
      '/aviation/schedule-people/', { params },
    );
  },
};

/** True when an axios error carries a structured scheduling refusal. */
export function asRefusal(error: unknown): SchedulingRefusal | null {
  const data = (error as { response?: { data?: SchedulingRefusal } })?.response?.data;
  if (data && typeof data === 'object' && 'code' in data && 'detail' in data) {
    return data as SchedulingRefusal;
  }
  return null;
}
