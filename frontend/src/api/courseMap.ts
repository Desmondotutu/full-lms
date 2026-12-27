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

/** Shape of the routed learner endpoint, GET /course-map/?course_id=<id>
 *  (academic.api.views.CourseMapView → learner_course_map). A course with
 *  no modules — or a learner with no active enrollment in it — returns
 *  200 with modules: [] and zero counts, never an error. */
export interface LearnerCourseMap {
  course_id: number;
  user_id: number | null;
  modules: Array<{
    id: number;
    title: string;
    order: number;
    status: 'covered' | 'remaining';
    items: Array<{ id: number; title: string; status: string }>;
  }>;
  covered_count: number;
  total_count: number;
  next_remaining_module_id: number | null;
}

export const courseMapApi = {
  learner(courseId: number) {
    return apiClient.get<LearnerCourseMap>('/course-map/', {
      params: { course_id: courseId },
    });
  },
  // NOTE: student/instructor/cohort below target CourseMapViewSet actions
  // that academic/api/urls.py does not route (only course-map/ and
  // course-map/admin/ exist) — they would 404 today. Kept for when those
  // routes land; do not call them until then.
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
