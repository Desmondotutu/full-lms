import apiClient from './client';
import type { PaginatedResponse } from './pagination';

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
  /** The same figure read against the chosen grading scale (§5.3.4). */
  attendance_grade?: AttendanceGrade;
}

/** One band of a grading scale: the span a grade covers. */
export interface AttendanceGradeBand {
  letter_grade: string;
  grade_point: string;
  min_percentage: string;
  max_percentage: string;
  is_passing: boolean;
}

/**
 * A student's overall attendance figure converted into the offering's scale.
 *
 * `display` is what to render (a letter, a grade point, Complete/Incomplete,
 * or the percentage itself when no scale converts it); the raw `percentage`
 * and the band it fell in always come along, so the conversion never hides
 * the figure it came from.
 */
export interface AttendanceGrade {
  percentage: number;
  display: string;
  scale_id: number | null;
  scale_name: string | null;
  scale_type: 'letter' | 'percentage' | 'pass_fail' | 'competence' | 'custom';
  scale_type_display: string | null;
  letter_grade: string | null;
  grade_point: string | null;
  is_passing: boolean | null;
  band: { min_percentage: string; max_percentage: string } | null;
}

export interface AttendanceGrid {
  meeting_id: number;
  meeting_date: string;
  locked: boolean;
  rows: AttendanceGridRow[];
}

export interface AttendanceGradingScale {
  id: number;
  name: string;
  scale_type: 'letter' | 'percentage' | 'pass_fail' | 'competence' | 'custom';
  scale_type_display: string;
  is_default: boolean;
  /** The bands this scale converts a percentage with (may be empty). */
  grade_points: AttendanceGradeBand[];
}

/** One session column of the §5.2 overall grid. */
export interface AttendanceOverviewMeeting {
  id: number;
  date: string;
  topic: string;
}

/** One student's row: their figure for the term plus every session's mark. */
export interface AttendanceOverviewRow {
  enrollment_id: number;
  student_id: number;
  student_name: string;
  total_meetings: number;
  present: number;
  late: number;
  absent: number;
  excused: number;
  attendance_ratio: number;
  attendance_grade: AttendanceGrade;
  /** Status per meeting id; "" where that session is not yet marked. */
  cells: Record<string, '' | 'present' | 'late' | 'absent' | 'excused'>;
}

/** The §5.2 stats bar. Shares are whole percents of the class. */
export interface AttendanceOverviewStats {
  students: number;
  sessions: number;
  has_sessions: boolean;
  average_ratio: number;
  perfect: number;
  at_or_above: number;
  below: number;
  perfect_share: number;
  at_or_above_share: number;
  below_share: number;
}

export interface AttendanceOverview {
  offering_id: number;
  course_code: string;
  course_title: string;
  section: string;
  term: string;
  meetings: AttendanceOverviewMeeting[];
  students: AttendanceOverviewRow[];
  stats: AttendanceOverviewStats;
}

/** The saved attendance values + grading settings for one offering (§5.3). */
export interface AttendancePolicySettings {
  id?: number;
  present_value: string;
  late_value: string;
  absent_value: string;
  excused_value: string | null;
  include_excused: boolean;
  use_as_grade: boolean;
  gradebook_weight: string;
  grading_scale: number | null;
  grading_scale_name?: string | null;
  updated_at?: string;
}

/** What a settings save is allowed to change. */
export interface AttendancePolicyPayload {
  present_value?: string;
  late_value?: string;
  absent_value?: string;
  excused_value?: string | null;
  include_excused?: boolean;
  use_as_grade?: boolean;
  gradebook_weight?: string;
  grading_scale?: number | null;
}

export interface AttendanceSettings {
  offering_id: number;
  settings: AttendancePolicySettings;
  effective_grading_scale_id: number | null;
  course_grading_scale_id: number | null;
  grading_scales: AttendanceGradingScale[];
  gradebook: {
    exists: boolean;
    component_id: number | null;
    component_name?: string;
    weight: string | null;
    students_graded: number;
  };
}

export const attendanceApi = {
  list(offeringId: number) {
    // DRF paginates this viewset, so the wire shape is a page object —
    // callers unwrap it with `unpackList` (see components/Attendance.tsx).
    return apiClient.get<AttendanceMeeting[] | PaginatedResponse<AttendanceMeeting>>(
      '/attendance-meetings/',
      { params: { offering: String(offeringId) } },
    );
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
  /**
   * §5.2 overall view — every session × every student, plus the stats bar.
   *
   * One request for the whole grid: a per-session grid would cost one round
   * trip per session on a full term.
   */
  overall(offeringId: number) {
    return apiClient.get<AttendanceOverview>('/attendance-meetings/overall/', {
      params: { offering: String(offeringId) },
    });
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
  /**
   * Re-push attendance into the gradebook.
   *
   * Omit `weight` to keep the weight saved in the attendance settings
   * panel — sending a number here writes it over the instructor's choice.
   */
  syncGradebook(offeringId: number, weight?: number) {
    return apiClient.post('/attendance-meetings/sync_gradebook/', {
      offering_id: offeringId,
      ...(weight == null ? {} : { weight }),
    });
  },
  // §5.3 — the instructor's attendance settings panel.
  settings(offeringId: number) {
    return apiClient.get<AttendanceSettings>(
      `/courses/${offeringId}/attendance/settings/`,
    );
  },
  saveSettings(offeringId: number, payload: AttendancePolicyPayload) {
    return apiClient.patch<AttendanceSettings>(
      `/courses/${offeringId}/attendance/settings/`,
      payload,
    );
  },
};
