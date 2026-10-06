import apiClient from './client';

export type SessionType =
  | 'classroom'
  | 'flight'
  | 'simulator'
  | 'briefing';

export interface AttendanceMeeting {
  id: number;
  offering: number;
  meeting_date: string;
  topic: string;
  notes: string;
  // Sprint 27 (rows #17–18) — what a session credits.
  session_type: SessionType;
  session_type_display: string;
  aircraft_type: number | null;
  instructor: number | null;
  credited_hours: number | null;
  records_locked: boolean;
  marked_count: number;
}

export interface RegulatoryAttendanceRow {
  enrollment_id: number;
  student_id: number;
  student_name: string;
  staff_id: string;
  course_code: string;
  course_title: string;
  term: string;
  enrollment_status: string;
  sessions_attended: number;
  flight_hours: number;
  simulator_hours: number;
  ground_hours: number;
  total_hours: number;
  sessions_without_duration: number;
  attendance_ratio: number;
}

export interface RegulatoryAttendanceReport {
  format: string;
  generated_at: string;
  scope: 'offering' | 'student';
  rows: RegulatoryAttendanceRow[];
  totals: {
    students: number;
    flight_hours: number;
    simulator_hours: number;
    ground_hours: number;
    sessions_without_duration: number;
  };
  caveat: string;
}

export interface AttendanceGridRow {
  enrollment_id: number;
  student_id: number;
  student_name: string;
  avatar_url?: string | null;
  status: '' | 'present' | 'late' | 'absent' | 'excused';
  total_meetings: number;
  attendance_ratio: number;
}

export interface AttendanceGrid {
  meeting_id: number;
  meeting_date: string;
  locked: boolean;
  rows: AttendanceGridRow[];
}

export const attendanceApi = {
  list(offeringId: number) {
    return apiClient.get<AttendanceMeeting[]>('/attendance-meetings/', {
      params: { offering: String(offeringId) },
    });
  },
  create(data: {
    offering: number;
    meeting_date: string;
    topic?: string;
    session_type?: SessionType;
    aircraft_type?: number | null;
    instructor?: number | null;
    duration_minutes?: number | null;
  }) {
    return apiClient.post<AttendanceMeeting>('/attendance-meetings/', data);
  },
  // Mapping §15.3 row #19 — flight/simulator/ground hours per candidate.
  regulatoryReport(offeringId: number) {
    return apiClient.get<RegulatoryAttendanceReport>(
      `/courses/${offeringId}/attendance/regulatory/`,
    );
  },
  regulatoryReportCsvUrl(offeringId: number) {
    return `/api/courses/${offeringId}/attendance/regulatory/?format=csv`;
  },
  remove(id: number) {
    return apiClient.delete(`/attendance-meetings/${id}/`);
  },
  grid(id: number) {
    return apiClient.get<AttendanceGrid>(`/attendance-meetings/${id}/grid/`);
  },
  mark(id: number, records: Array<{ enrollment_id: number; status: string }>) {
    return apiClient.post<AttendanceGridRow[]>(
      `/attendance-meetings/${id}/mark/`,
      { records },
    );
  },
  lock(id: number) {
    return apiClient.post(`/attendance-meetings/${id}/lock/`);
  },
  unlock(id: number) {
    return apiClient.post(`/attendance-meetings/${id}/unlock/`);
  },
  syncGradebook(offeringId: number, weight = 10) {
    return apiClient.post('/attendance-meetings/sync_gradebook/', {
      offering_id: offeringId,
      weight,
    });
  },
};
