/**
 * Instructor availability & assignment API (Phase 3, Sprint 14).
 *
 * An assignment refusal is DATA: booking an instructor who is already
 * committed answers **409** with `{code, detail, clashes, absence,
 * outside_declaration, duty_warnings, alternatives}` so the coordinator
 * sees what clashes *and* who is actually free — never a dead end.
 */
import apiClient from './client';
import type { PaginatedResponse } from './pagination';

export type LiveStatus =
  | 'in_session' | 'on_leave' | 'available' | 'preferred' | 'unavailable';
export type Preference = 'preferred' | 'available' | 'unavailable';
export type AbsenceCategory =
  | 'leave' | 'sick' | 'training' | 'personal' | 'duty_rest';
export type AssignmentRole = 'lead' | 'assistant' | 'observer';
export type CommitmentSource =
  | 'flight' | 'simulator' | 'ground' | 'room';

export interface DeclaredWindow {
  id: number;
  instructor: number;
  weekday: number;
  weekday_name?: string;
  start_time: string;
  end_time: string;
  preference: Preference;
  effective_from: string;
  effective_to: string | null;
  note: string;
  is_active: boolean;
  minutes: number;
  declared_by: number | null;
  declared_by_name: string;
  declared_on_behalf: boolean;
}

export interface Absence {
  id: number;
  instructor: number;
  start_at: string;
  end_at: string;
  category: AbsenceCategory;
  category_display: string;
  reason: string;
  status: 'pending' | 'approved' | 'declined';
  substitute: number | null;
  substitute_name: string;
  duration_hours: number;
}

export interface Assignment {
  id: number;
  booking: number;
  instructor: number;
  instructor_name: string;
  instructor_role: string;
  role: AssignmentRole;
  assigned_by: number | null;
  assigned_by_name: string;
  assigned_at: string;
  start_at: string;
  end_at: string;
}

export interface Commitment {
  source: CommitmentSource;
  label: string;
  reference: string;
  start_at: string;
  end_at: string;
  claims_duty: boolean;
}

export interface DutyWarning {
  user_id: number | null;
  user: string;
  code: string;
  severity: 'warning' | 'blocked';
  window: string;
  message: string;
  used_hours: number;
  limit_hours: number;
  projected_hours: number;
  /** `hours` for the daily/weekly limits, `days` for the consecutive-days rule. */
  unit?: 'hours' | 'days';
}

export interface FreeInstructor {
  user_id: number;
  name: string;
  role: string;
  declared: boolean;
}

export interface AssignmentRefusal {
  code: 'assignment_refused';
  detail: string;
  clashes: Commitment[];
  absence: {
    id: number;
    category: AbsenceCategory;
    reason: string;
    start_at: string;
    end_at: string;
    substitute: string;
  } | null;
  outside_declaration: boolean;
  duty_warnings: DutyWarning[];
  alternatives: FreeInstructor[];
}

export interface StatusRow {
  user_id: number;
  name: string;
  status: LiveStatus;
  label: string;
  detail: string;
  until?: string | null;
  declared_today: {
    id: number;
    weekday: number;
    start_time: string;
    end_time: string;
    preference: Preference;
    label: string;
  }[];
}

export interface InstructorBoard {
  at: string;
  timezone: string;
  rows: StatusRow[];
  counts: Record<string, number>;
  total: number;
  scope?: string;
}

export interface Workload {
  user_id: number;
  name: string;
  week_from: string;
  week_to: string;
  timezone: string;
  teaching: {
    flight_sessions: number;
    simulator_sessions: number;
    ground_sessions: number;
    room_sessions: number;
    flight_hours: number;
    room_hours: number;
    total_hours: number;
  };
  days: { date: string; hours: number; items: Commitment[] }[];
  duty: {
    enforced: boolean;
    windows: Record<string, unknown>[];
    /** The ledger's own structured verdict — identical to `duty_warnings`. */
    issues: DutyWarning[];
    consecutive_days?: number;
  };
  duty_warnings: DutyWarning[];
  status: StatusRow;
}

export interface UnifiedEntry {
  resource: 'classroom' | 'aircraft';
  resource_id: number | null;
  label: string;
  kind: string;
  location: string;
  instructor: string;
  start_at: string;
  end_at: string;
  reference: string;
}

export interface CoverageGap {
  date: string;
  start_time: string;
  hours: string[];
  uncovered_hours: number;
  free_instructors: { user_id: number; name: string; preference: Preference }[];
}

export const instructorsApi = {
  availability: (params: { instructor?: number; weekday?: number; active?: string } = {}) =>
    apiClient.get<PaginatedResponse<DeclaredWindow>>(
      '/operations/instructor-availability/',
      { params },
    ),

  declareWindow: (data: {
    instructor?: number;
    weekday: number | string;
    start_time: string;
    end_time: string;
    preference?: Preference;
    note?: string;
  }) => apiClient.post<DeclaredWindow>('/operations/instructor-availability/', data),

  removeWindow: (id: number) =>
    apiClient.delete(`/operations/instructor-availability/${id}/`),

  absences: (params: { instructor?: number; status?: string } = {}) =>
    apiClient.get<PaginatedResponse<Absence>>('/operations/instructor-absences/', { params }),

  recordAbsence: (data: {
    instructor: number;
    start_at: string;
    end_at: string;
    category?: AbsenceCategory;
    reason?: string;
    status?: string;
  }) => apiClient.post<Absence>('/operations/instructor-absences/', data),

  approveAbsence: (id: number) =>
    apiClient.post<Absence>(`/operations/instructor-absences/${id}/approve/`, {}),

  board: () => apiClient.get<InstructorBoard>('/operations/instructor-board/'),

  workload: (id: number, weekOf?: string) =>
    apiClient.get<Workload>(`/operations/instructors/${id}/workload/`, {
      params: weekOf ? { week_of: weekOf } : {},
    }),

  commitments: (id: number, from?: string, to?: string) =>
    apiClient.get<{
      commitments: Commitment[];
      duty_warnings: DutyWarning[];
      timezone: string;
    }>(`/operations/instructors/${id}/commitments/`, {
      params: { from, to },
    }),

  assign: (bookingId: number, data: {
    instructor: number;
    role?: AssignmentRole;
    enforce_declaration?: boolean;
  }) =>
    apiClient.post<Assignment>(
      `/operations/classroom-bookings/${bookingId}/assign/`,
      data,
    ),

  unassign: (assignmentId: number) =>
    apiClient.delete(`/operations/classroom-assignments/${assignmentId}/`),

  unifiedCalendar: (days = 30) =>
    apiClient.get<{
      days: number;
      timezone: string;
      entries: UnifiedEntry[];
      count: number;
      by_resource: Record<string, number>;
    }>('/operations/unified-calendar/', { params: { days } }),

  coverageGaps: (from: string, to: string) =>
    apiClient.get<{
      from: string;
      to: string;
      timezone: string;
      gaps: CoverageGap[];
      count: number;
    }>('/operations/coverage-gaps/', { params: { from, to } }),
};

/** A 409 from the assignment engine: the clash plus who is actually free. */
export function asAssignmentRefusal(error: unknown): AssignmentRefusal | null {
  const data = (error as { response?: { data?: AssignmentRefusal } })?.response?.data;
  if (data && typeof data === 'object' && data.code === 'assignment_refused') {
    return data;
  }
  return null;
}

export const STATUS_STYLE: Record<LiveStatus, string> = {
  in_session: 'bg-indigo-100 text-indigo-800',
  on_leave: 'bg-amber-100 text-amber-800',
  available: 'bg-green-100 text-green-800',
  preferred: 'bg-teal-100 text-teal-800',
  unavailable: 'bg-neutral-100 text-neutral-500',
};

export const PREFERENCE_LABEL: Record<Preference, string> = {
  preferred: 'Preferred',
  available: 'Available',
  unavailable: 'Not available',
};

export const CATEGORY_LABEL: Record<AbsenceCategory, string> = {
  leave: 'Annual leave',
  sick: 'Sick leave',
  training: 'Training',
  personal: 'Personal',
  duty_rest: 'Duty rest',
};
