import apiClient from './client';

export interface AttendanceMeeting {
  id: number;
  offering: number;
  meeting_date: string;
  topic: string;
  notes: string;
  records_locked: boolean;
  marked_count: number;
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
  create(data: { offering: number; meeting_date: string; topic?: string }) {
    return apiClient.post<AttendanceMeeting>('/attendance-meetings/', data);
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
