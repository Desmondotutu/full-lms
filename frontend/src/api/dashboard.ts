import apiClient from './client';

export interface PlatformDashboardData {
  role: 'platform_admin';
  counts: {
    total_users: number;
    total_courses: number;
    total_offerings: number;
    total_enrollments: number;
    active_enrollments: number;
  };
  recent_users: Array<{
    id: number;
    email: string;
    role: string;
    is_active: boolean;
  }>;
}

export interface AdminDashboardData {
  role: 'institution_admin';
  counts: {
    total_users: number;
    users_by_role: Record<string, number>;
    total_courses: number;
    total_offerings: number;
    total_enrollments: number;
    active_enrollments: number;
  };
  offerings: Array<{
    id: number;
    course_id: number;
    course_code: string;
    course_title: string;
    section: string;
    instructor_name: string | null;
    status: string;
    enrollment_count: number;
    capacity: number;
  }>;
  recent_enrollments: Array<{
    id: number;
    student_name: string;
    course_code: string;
    course_title: string;
    status: string;
    enrolled_at: string;
  }>;
}

export interface InstructorDashboardData {
  role: 'instructor';
  instructor_name: string;
  total_offerings: number;
  total_students: number;
  my_courses: Array<{
    offering_id: number;
    course_id: number;
    course_code: string;
    course_title: string;
    section: string;
    term: string;
    status: string;
    enrollment_count: number;
    capacity: number;
    schedule: string;
    location: string;
  }>;
  students: Array<{
    enrollment_id: number;
    student_id: number;
    student_name: string;
    course_code: string;
    course_title: string;
    status: string;
  }>;
}

export interface StudentDashboardData {
  role: 'student';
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
    course_id: number;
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

export type DashboardData = PlatformDashboardData | AdminDashboardData | InstructorDashboardData | StudentDashboardData;

export const dashboardApi = {
  summary() {
    return apiClient.get<DashboardData>('/dashboard/summary/');
  },
};
