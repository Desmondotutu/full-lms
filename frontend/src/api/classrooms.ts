/**
 * Classroom & session management API (Phase 3, Sprint 13).
 *
 * A room clash is DATA, not a transport error: booking a taken room answers
 * **409** with `{code, detail, overlapping, alternatives}` so the UI can show
 * the clash *and* a one-click way out, never a dead end.
 */
import apiClient from './client';
import type { Assignment } from './instructors';
import type { PaginatedResponse } from './pagination';

export type RoomType = 'physical' | 'virtual' | 'hybrid';
export type SessionType =
  | 'lecture' | 'exam' | 'simulator_briefing' | 'group'
  | 'live_online' | 'practical' | 'tutorial';
export type BookingStatus = 'scheduled' | 'cancelled' | 'completed';

export interface Classroom {
  id: number;
  institution: number;
  code: string;
  name: string;
  room_type: RoomType;
  location: string;
  capacity: number;
  equipment: string[];
  accessibility_features: string[];
  is_active: boolean;
  is_virtual: boolean;
  notes: string;
  booking_count: number;
  upcoming_count: number;
  created_at: string;
  updated_at: string;
}

export interface ClassroomBooking {
  id: number;
  classroom: number;
  classroom_code: string;
  classroom_name: string;
  title: string;
  session_type: SessionType;
  session_type_display: string;
  start_at: string;
  end_at: string;
  course_offering: number | null;
  instructor: number | null;
  instructor_name: string;
  expected_attendance: number;
  meeting_url: string;
  status: BookingStatus;
  notes: string;
  duration_minutes: number;
  is_active: boolean;
  created_by: number | null;
  created_at: string;
  updated_at: string;
  cancelled_at: string | null;
  cancelled_by: number | null;
  cancellation_reason: string;
  /** Everyone attached to the session (Sprint 14), prefetched with the booking. */
  assignments?: Assignment[];
}

export interface AvailabilitySlot {
  hour: number;
  start_at: string;
  end_at: string;
  state: 'free' | 'in_use';
  booking: {
    id: number;
    title: string;
    session_type: SessionType;
    start_at: string;
    end_at: string;
  } | null;
}

export interface RoomAvailability {
  classroom: { id: number; code: string; name: string };
  date: string;
  /** Rooms are booked in campus time — render in this, not the laptop's. */
  timezone: string;
  bookings: {
    id: number;
    title: string;
    session_type: SessionType;
    start_at: string;
    end_at: string;
    instructor: string;
    expected_attendance: number;
  }[];
  slots: AvailabilitySlot[];
  booked_hours: number;
  utilisation_percent: number;
}

export interface Alternative {
  kind: 'room' | 'slot';
  classroom_id: number;
  code: string;
  name: string;
  capacity: number;
  location: string;
  start_at: string;
  end_at: string;
}

export interface OverlappingBooking {
  id: number;
  title: string;
  session_type: string;
  start_at: string;
  end_at: string;
  instructor: string;
}

export interface BookingConflict {
  code: 'conflict';
  detail: string;
  timezone: string;
  overlapping: OverlappingBooking;
  alternatives: Alternative[];
}

export interface DayConflict {
  classroom_id: number;
  code: string;
  earlier: { id: number; title: string; end_at: string };
  later: { id: number; title: string; start_at: string };
}

export interface CalendarEntry {
  resource: 'classroom';
  resource_id: number;
  label: string;
  session_type: SessionType;
  location: string;
  instructor: string;
  start_at: string;
  end_at: string;
  booking_id: number;
}

export interface BookRequest {
  classroom_id: number;
  title: string;
  start_at: string;
  end_at: string;
  session_type: SessionType;
  instructor_id?: number | null;
  expected_attendance?: number;
  meeting_url?: string;
  notes?: string;
}

export const classroomsApi = {
  list: (params: {
    room_type?: string;
    active?: string;
    search?: string;
  } = {}) => apiClient.get<PaginatedResponse<Classroom>>('/operations/classrooms/', { params }),

  get: (id: number) => apiClient.get<Classroom>(`/operations/classrooms/${id}/`),

  create: (data: Partial<Classroom>) => apiClient.post<Classroom>('/operations/classrooms/', data),

  update: (id: number, data: Partial<Classroom>) =>
    apiClient.patch<Classroom>(`/operations/classrooms/${id}/`, data),

  remove: (id: number) => apiClient.delete(`/operations/classrooms/${id}/`),

  availability: (id: number, date: string) =>
    apiClient.get<RoomAvailability>(`/operations/classrooms/${id}/availability/`, {
      params: { date },
    }),

  bookings: (params: {
    classroom?: number;
    instructor?: number;
    status?: string;
    upcoming?: string;
  } = {}) =>
    apiClient.get<PaginatedResponse<ClassroomBooking>>('/operations/classroom-bookings/', { params }),

  book: (data: BookRequest) =>
    apiClient.post<ClassroomBooking>('/operations/classroom-bookings/book/', data),

  cancel: (id: number, reason: string) =>
    apiClient.post<ClassroomBooking>(`/operations/classroom-bookings/${id}/cancel/`, { reason }),

  complete: (id: number) =>
    apiClient.post<ClassroomBooking>(`/operations/classroom-bookings/${id}/complete/`, {}),

  conflicts: (date: string) =>
    apiClient.get<{ date: string; timezone: string; count: number; conflicts: DayConflict[] }>(
      '/operations/classroom-conflicts/',
      { params: { date } },
    ),

  calendar: (days = 30) =>
    apiClient.get<{ days: number; timezone: string; entries: CalendarEntry[]; count: number }>(
      '/operations/room-calendar/',
      { params: { days } },
    ),
};

/** A 409 from the booking engine carries the clash and its alternatives. */
export function asBookingConflict(error: unknown): BookingConflict | null {
  const data = (error as { response?: { data?: BookingConflict } })?.response?.data;
  if (data && typeof data === 'object' && data.code === 'conflict' && 'alternatives' in data) {
    return data;
  }
  return null;
}

export const SESSION_TYPE_LABELS: Record<SessionType, string> = {
  lecture: 'Lecture',
  exam: 'Examination',
  simulator_briefing: 'Simulator briefing',
  group: 'Group session',
  live_online: 'Live online session',
  practical: 'Practical / workshop',
  tutorial: 'Tutorial',
};

export { unpackList } from './pagination';
