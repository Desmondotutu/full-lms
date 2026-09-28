/** Standard DRF PageNumberPagination response shape. */
export interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

/** Extract just the results array from a potentially paginated response.
 *  Backend with DEFAULT_PAGINATION_CLASS will return {count, next, previous, results}.
 *  Backend without it (or for non-list endpoints) returns the array direct.
 */
export function unpackList<T>(data: T[] | PaginatedResponse<T> | undefined): T[] {
  if (!data) return [];
  if (Array.isArray(data)) return data;
  if ('results' in data) {
    return (data as PaginatedResponse<T>).results;
  }
  return [];
}

/** Return the total count from a paginated response, or 0 if unpaginated. */
export function totalCount<T>(data: T[] | PaginatedResponse<T> | undefined): number {
  if (!data) return 0;
  if (Array.isArray(data)) return data.length;
  if ('count' in data) {
    return (data as PaginatedResponse<T>).count;
  }
  return 0;
}
