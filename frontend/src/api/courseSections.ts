import client from './client';
import { unpackList, type PaginatedResponse } from './pagination';

export interface CourseSection {
  id: number;
  course: number;
  title: string;
  order: number;
  is_visible: boolean;
}

export const courseSectionsApi = {
  async list(courseId: number): Promise<CourseSection[]> {
    const res = await client.get<PaginatedResponse<CourseSection> | CourseSection[]>(
      '/course-sections/',
      { params: { course_id: String(courseId) } },
    );
    return unpackList(res.data) as CourseSection[];
  },
};
