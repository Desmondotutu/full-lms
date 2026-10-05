/**
 * The single source of truth for the term list.
 *
 * Four screens need the academic terms (course catalogue filter, Add
 * Offering, Course Copy, Reference Data admin). They previously each
 * declared their own `useQuery({ queryKey: ['terms'] })` and — the bug
 * this replaces — disagreed about what to cache: two stored the raw
 * paginated response and two stored the already-unpacked array.
 *
 * React Query dedupes by key alone, so the first writer wins and the
 * others receive the wrong shape. `terms?.map is not a function` is the
 * symptom: an object is truthy, so optional chaining does not save you,
 * and the course-detail overlay hit its error boundary.
 *
 * Caching the RAW response (not the array) keeps `count` available for a
 * future total, and `unpackList` is a cheap local call per consumer.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { termsApi } from '@/api/reference';
import { unpackList } from '@/api/pagination';
import type { Term } from '@/types/models';

export const TERMS_QUERY_KEY = ['terms', 'all'] as const;

/** Terms are reference data — slow-moving, safe to serve from cache. */
const STALE_MS = 5 * 60_000;

/**
 * Fetch every term.
 *
 * `page_size` is pinned here rather than passed per call: a query key
 * that ignores its parameters is the other half of the original bug —
 * one caller asking for 100 terms and another for the default 25 would
 * have shared a single cache entry and silently truncated whichever
 * asked second.
 */
export function useTerms() {
  const { data, isLoading, error } = useQuery({
    queryKey: TERMS_QUERY_KEY,
    queryFn: async () => {
      const res = await termsApi.list({ page_size: '100' });
      return res.data;
    },
    staleTime: STALE_MS,
  });

  return { terms: unpackList<Term>(data), isLoading, error };
}

/** Call after any term mutation so every screen refreshes together. */
export function useInvalidateTerms() {
  const queryClient = useQueryClient();
  return () =>
    queryClient.invalidateQueries({ queryKey: TERMS_QUERY_KEY });
}
