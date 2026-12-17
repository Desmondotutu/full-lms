/**
 * Simulator fleet API (Phase 3, Sprint 15).
 *
 * A busy simulator answers **409** with `{code, detail, alternatives}` where
 * the alternatives are the *other units of the same type* that are free —
 * not just another hour. A session can only be logged once, and logging is
 * what writes the hours into the Phase 2 training record.
 */
import apiClient from './client';
import type { DutyWarning } from './instructors';
import type { PaginatedResponse } from './pagination';

export type QualificationLevel = 'atd' | 'fnpt' | 'ffs';
export type UnitStatus = 'available' | 'in_use' | 'maintenance' | 'reserved' | 'retired';
export type MaintenanceKind =
  | 'inspection' | 'calibration' | 'qualification_check' | 'repair' | 'upgrade';
export type MaintenanceStatus =
  | 'scheduled' | 'in_progress' | 'completed' | 'cancelled';

export interface Simulator {
  id: number;
  institution: number;
  code: string;
  name: string;
  aircraft_type: number;
  aircraft_type_code: string;
  manufacturer: string;
  model: string;
  serial_number: string;
  qualification_level: QualificationLevel;
  qualification_level_display: string;
  location: string;
  status: 'available' | 'maintenance' | 'retired';
  status_display: string;
  notes: string;
  is_active: boolean;
}

export interface SimulatorRow {
  id: number;
  code: string;
  name: string;
  aircraft_type: number;
  aircraft_type_code: string;
  qualification_level: QualificationLevel;
  qualification_level_display: string;
  location: string;
  status: UnitStatus;
  label: string;
  detail: string;
  until?: string | null;
  is_active: boolean;
  next_booking?: {
    booking: number;
    start_at: string;
    end_at: string;
    student: string;
  } | null;
  next_due?: string | null;
  open_maintenance: number;
}

export interface SimulatorBoard {
  at: string;
  timezone: string;
  date: string;
  rows: SimulatorRow[];
  counts: Record<string, number>;
  total: number;
  today: {
    sessions: number;
    booked_hours: number;
    by_unit: Record<string, number>;
  };
  open_maintenance: number;
}

export interface MaintenanceRecord {
  id: number;
  simulator: number;
  simulator_code: string;
  kind: MaintenanceKind;
  kind_display: string;
  status: MaintenanceStatus;
  status_display: string;
  scheduled_for: string;
  completed_at: string | null;
  next_due: string | null;
  duration_minutes: number;
  reference: string;
  performed_by: number | null;
  performed_by_name: string;
  notes: string;
  is_open: boolean;
  is_out_of_service: boolean;
  created_at: string;
  updated_at: string;
}

export interface SimulatorSession {
  id: number;
  booking: number;
  simulator: number;
  simulator_code: string;
  log_entry: number;
  date: string;
  /** The delivered window — the record's date alone loses the time. */
  start_at: string;
  end_at: string;
  duration_minutes: number;
  scenario: string;
  student_name: string;
  instructor_name: string;
  logged_by: number | null;
  logged_at: string;
}

/** A booked session that has not been logged yet — the logging worklist. */
export interface BookableSession {
  booking: number;
  unit: string;
  start_at: string;
  end_at: string;
  student: string;
  instructor: string;
  purpose: string;
  status: string;
}

export interface Utilisation {
  date: string;
  units: {
    date: string;
    unit: string;
    booked_hours: number;
    open_hours: number;
    utilisation_percent: number;
  }[];
  booked_hours: number;
  open_hours: number;
  utilisation_percent: number;
}

export interface SimulatorCompliance {
  user_id: number;
  name: string;
  authority: string;
  authorities: string[];
  simulator_hours: number;
  sessions: number;
  by_type: { aircraft_type_id: number; code: string; hours: number; count: number }[];
  total_hours: number;
  authority_hours: {
    key: string;
    label: string;
    reference: string;
    met: boolean;
    simulator_hours: number | null;
    minimum: number | null;
  }[];
  /** The rows behind those hours, newest first. */
  session_log: {
    session_id: number;
    simulator: string;
    simulator_name: string;
    qualification_level: string;
    booking: number;
    log_entry: number;
    date: string;
    start_at: string;
    end_at: string;
    duration_minutes: number;
    scenario: string;
    instructor: string;
  }[];
  duty_warnings?: DutyWarning[];
}

/** A 409: the unit is taken, out of service, or the people are busy. */
export interface SimulatorRefusal {
  code: string;
  detail: string;
  /** Either other units (`code`/`location`) or free slots (`start_at`). */
  alternatives: (
    | { id: number; code: string; name: string; location: string }
    | { start_at: string; end_at: string }
  )[];
}

export const simulatorsApi = {
  list: (params: Record<string, string> = {}) =>
    apiClient.get<PaginatedResponse<Simulator>>('/aviation/simulators/', { params }),

  create: (data: Partial<Simulator>) =>
    apiClient.post<Simulator>('/aviation/simulators/', data),

  update: (id: number, data: Partial<Simulator>) =>
    apiClient.patch<Simulator>(`/aviation/simulators/${id}/`, data),

  board: () => apiClient.get<SimulatorBoard>('/aviation/simulators/board/'),

  utilisation: (date?: string) =>
    apiClient.get<Utilisation>('/aviation/simulators/utilisation/', {
      params: date ? { date } : {},
    }),

  book: (id: number, data: {
    student?: number | null;
    instructor?: number | null;
    stage?: number | null;
    start_at: string;
    end_at: string;
    purpose?: string;
    notes?: string;
  }) => apiClient.post<Record<string, unknown>>(`/aviation/simulators/${id}/book/`, data),

  sessions: (params: Record<string, string> = {}) =>
    apiClient.get<PaginatedResponse<SimulatorSession>>('/aviation/simulator-sessions/', {
      params,
    }),

  logSession: (bookingId: number, data: {
    duration_minutes?: number;
    scenario?: string;
    remarks?: string;
    role?: string;
  }) => apiClient.post<SimulatorSession>(`/aviation/simulator-sessions/${bookingId}/log/`, data),

  /**
   * Sessions booked but not yet logged.
   *
   * Read from the Sprint 10 bookings endpoint rather than a second list here:
   * a simulator session *is* a booking, and one table answers both.
   */
  bookable: async (): Promise<BookableSession[]> => {
    const response = await apiClient.get<PaginatedResponse<{
      id: number;
      tail_number: string;
      start_at: string;
      end_at: string;
      student_name: string;
      instructor_name: string;
      purpose: string;
      status: string;
    }>>('/aviation/bookings/', {
      params: { booking_type: 'simulator', status: 'scheduled', page_size: 100 },
    });
    const rows = response.data.results ?? [];
    return rows.map((row) => ({
      booking: row.id,
      unit: row.tail_number,
      start_at: row.start_at,
      end_at: row.end_at,
      student: row.student_name,
      instructor: row.instructor_name,
      purpose: row.purpose,
      status: row.status,
    }));
  },

  cancelSession: (bookingId: number, reason?: string) =>
    apiClient.post<Record<string, unknown>>(
      `/aviation/simulator-sessions/${bookingId}/cancel/`,
      { reason },
    ),

  maintenance: (params: Record<string, string> = {}) =>
    apiClient.get<PaginatedResponse<MaintenanceRecord>>('/aviation/simulator-maintenance/', {
      params,
    }),

  createMaintenance: (data: {
    simulator: number;
    kind: MaintenanceKind;
    scheduled_for: string;
    next_due?: string | null;
    duration_minutes?: number;
    reference?: string;
    notes?: string;
  }) => apiClient.post<MaintenanceRecord>('/aviation/simulator-maintenance/', data),

  completeMaintenance: (id: number, data: {
    completed_at?: string;
    next_due?: string | null;
    duration_minutes?: number;
    reference?: string;
    notes?: string;
  }) => apiClient.post<MaintenanceRecord>(`/aviation/simulator-maintenance/${id}/complete/`, data),

  compliance: (params: { user?: number; authority?: string } = {}) =>
    apiClient.get<SimulatorCompliance>('/aviation/simulator-compliance/', { params }),
};

/** A 409 from the fleet: the unit is taken or out of service. */
export function asSimulatorRefusal(error: unknown): SimulatorRefusal | null {
  const data = (error as { response?: { data?: SimulatorRefusal } })?.response?.data;
  if (data && typeof data === 'object' && typeof data.code === 'string') {
    return data;
  }
  return null;
}

/** One-click way out of a refusal: another unit of the same type. */
export function unitAlternative(
  alternative: SimulatorRefusal['alternatives'][number],
): alternative is { id: number; code: string; name: string; location: string } {
  return typeof (alternative as { id?: number }).id === 'number';
}

export const STATUS_STYLE: Record<UnitStatus, string> = {
  in_use: 'bg-indigo-100 text-indigo-800',
  maintenance: 'bg-amber-100 text-amber-800',
  reserved: 'bg-blue-100 text-blue-800',
  available: 'bg-green-100 text-green-800',
  retired: 'bg-neutral-100 text-neutral-500',
};

export const KIND_LABEL: Record<MaintenanceKind, string> = {
  inspection: 'Inspection',
  calibration: 'Calibration',
  qualification_check: 'Qualification check',
  repair: 'Repair',
  upgrade: 'Upgrade',
};
