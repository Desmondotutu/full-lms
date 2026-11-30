import apiClient from './client';

export interface CourseMapModule {
  id: number;
  title: string;
  order: number;
  status: 'covered' | 'remaining';
  remaining_work: string[];
}

export interface CourseMapData {
  course_id: number;
  course_code: string;
  course_title: string;
  student_id?: number;
  covered_rule: string;
  modules: CourseMapModule[];
  summary: {
    covered: number;
    remaining: number;
    total: number;
  };
  learners?: Array<{
    student_id: number;
    student_name: string;
    modules: CourseMapModule[];
    summary: CourseMapData['summary'];
  }>;
  cohort?: {
    modules: Array<{
      id: number;
      title: string;
      covered_count: number;
      remaining_count: number;
      total: number;
      covered_proportion: number;
    }>;
  };
}

export const courseMapApi = {
  student(courseId: number, rule = 'optionA') {
    return apiClient.get<CourseMapData>('/course-map/student/', {
      params: { course_id: courseId, covered_rule: rule },
    });
  },
  instructor(courseId: number, rule = 'optionA') {
    return apiClient.get<CourseMapData>('/course-map/instructor/', {
      params: { course_id: courseId, covered_rule: rule },
    });
  },
  cohort(courseId: number, rule = 'optionA') {
    return apiClient.get<CourseMapData>('/course-map/cohort/', {
      params: { course_id: courseId, covered_rule: rule },
    });
  },
};
