/**
 * The single source of truth for the course list.
 *
 * Same shape as `useTerms`, for the same reason: Courses and Catalog both
 * read `useQuery({ queryKey: ['courses'] })` but asked for different page
 * sizes ('500' and the API default of 25). React Query dedupes by key alone,
 * so whichever mounted first decided the other's page size — the Catalog
 * would silently show 25 courses after visiting /courses, and the course
 * picker would show 25 after visiting the catalogue.
 *
 * `page_size` is therefore pinned here, not passed per call.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { coursesApi } from '@/api/courses';
import { unpackList } from '@/api/pagination';
import type { CourseListEntry } from '@/types/models';

export const COURSES_QUERY_KEY = ['courses', 'all'] as const;

/** Every course the caller can see. The server filters by membership. */
const PAGE_SIZE = '500';

export function useCourses() {
  const { data, isLoading, error } = useQuery({
    queryKey: COURSES_QUERY_KEY,
    queryFn: async () => {
      const res = await coursesApi.list({ page_size: PAGE_SIZE });
      return res.data;
    },
  });

  return { courses: unpackList<CourseListEntry>(data), isLoading, error };
}

/**
 * Call after any course mutation so every screen refreshes together.
 *
 * invalidateQueries matches by key prefix, so the existing
 * `invalidateQueries({ queryKey: ['courses'] })` call sites still reach
 * `['courses', 'all']`. The per-course detail key is `['course', id]`
 * (singular) and is a separate entry, refetched on open.
 */
export function useInvalidateCourses() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: COURSES_QUERY_KEY });
}
