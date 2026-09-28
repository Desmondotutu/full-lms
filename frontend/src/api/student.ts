import apiClient from './client';
import type { MyCoursesResponse } from '@/types/models';

export interface DashboardData {
  student_name: string;
  student_email: string;
  current_term: {
    name: string | null;
    code: string | null;
    start_date: string | null;
    end_date: string | null;
  };
  active_courses: Array<{
    enrollment_id: number;
    course_code: string;
    course_title: string;
    section: string;
    credits: number;
    term: string;
    status: string;
    enrolled_at: string;
  }>;
  grades_summary: {
    total_courses_completed: number;
    gpa: string | null;
    grades: Array<{
      course_code: string;
      course_title: string;
      total_score: string;
      letter_grade: string;
      state: string;
      published_at: string | null;
    }>;
  };
  upcoming_deadlines: Array<{
    type: string;
    course_code: string;
    date: string;
    label: string;
  }>;
}

export const studentApi = {
  dashboard() {
    return apiClient.get<DashboardData>('/student/dashboard/');
  },
  myCourses() {
    return apiClient.get<MyCoursesResponse>('/student/my_courses/');
  },
  transcript() {
    return apiClient.get('/student/transcript/', { responseType: 'blob' });
  },
  transcriptFor(studentId: number) {
    return apiClient.get(`/student/transcript/${studentId}/`, { responseType: 'blob' });
  },
  exportCsv() {
    return apiClient.get('/student/export_csv/', { responseType: 'blob' });
  },
};
