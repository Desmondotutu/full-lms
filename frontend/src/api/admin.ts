/**
 * Admin API client — generic CRUD operations for all admin models.
 *
 * Each model is accessed via its endpoint path. The generic functions
 * work with any DRF ModelViewSet that follows standard conventions.
 */
import apiClient from './client';
import { type PaginatedResponse } from './pagination';

// ---------------------------------------------------------------------------
// Generic CRUD helpers
// ---------------------------------------------------------------------------

export interface AdminListParams {
  search?: string;
  ordering?: string;
  page?: number;
  page_size?: number;
  [key: string]: any;
}

/** Build query string from params, stripping undefined/empty values. */
function qs(params: Record<string, any>): string {
  const entries = Object.entries(params).filter(
    ([, v]) => v !== undefined && v !== null && v !== '',
  );
  return entries.length ? '?' + new URLSearchParams(entries.map(([k, v]) => [k, String(v)])).toString() : '';
}

export async function adminList<T>(endpoint: string, params: AdminListParams = {}): Promise<PaginatedResponse<T>> {
  const res = await apiClient.get(`${endpoint}/${qs(params)}`);
  return res.data;
}

export async function adminGet<T>(endpoint: string, id: number | string): Promise<T> {
  const res = await apiClient.get(`${endpoint}/${id}/`);
  return res.data;
}

export async function adminCreate<T>(endpoint: string, data: Record<string, any>): Promise<T> {
  const res = await apiClient.post(`${endpoint}/`, data);
  return res.data;
}

export async function adminUpdate<T>(endpoint: string, id: number | string, data: Record<string, any>): Promise<T> {
  const res = await apiClient.put(`${endpoint}/${id}/`, data);
  return res.data;
}

export async function adminPatch<T>(endpoint: string, id: number | string, data: Record<string, any>): Promise<T> {
  const res = await apiClient.patch(`${endpoint}/${id}/`, data);
  return res.data;
}

export async function adminDelete(endpoint: string, id: number | string): Promise<void> {
  await apiClient.delete(`${endpoint}/${id}/`);
}

/** Fetch all pages of a paginated endpoint (for dropdowns). */
export async function adminListAll<T>(endpoint: string, params: Record<string, any> = {}): Promise<T[]> {
  const all: T[] = [];
  let url: string | null = `${endpoint}/${qs({ page_size: 100, ...params })}`;
  while (url) {
    const res = await apiClient.get(url);
    const data: PaginatedResponse<T> = res.data;
    if (Array.isArray(data)) {
      all.push(...data);
      break;
    }
    all.push(...(data.results || []));
    url = data.next;
    // Strip origin for the next request — and the `/api` prefix too, because
    // apiClient's baseURL already adds it (DRF's `next` is an absolute URL
    // that includes /api; keeping it produced /api/api/… 404s and silently
    // empty lists on any endpoint with more than one page).
    if (url && url.startsWith('http')) {
      const u = new URL(url);
      url = u.pathname + u.search;
    }
    if (url?.startsWith('/api/')) {
      url = url.slice('/api'.length);
    }
  }
  return all;
}

// ---------------------------------------------------------------------------
// Specific admin endpoints
// ---------------------------------------------------------------------------

export const adminEndpoints = {
  users: '/admin/users',
  groups: '/admin/groups',
  permissions: '/admin/permissions',
  enrollmentAudits: '/admin/enrollment-audits',
  // Academic models (already registered)
  institutions: '/institutions',
  departments: '/departments',
  programs: '/programs',
  sessions: '/sessions',
  terms: '/terms',
  courses: '/courses',
  offerings: '/offerings',
  modules: '/modules',
  contentItems: '/content-items',
  courseVersions: '/course-versions',
  enrollments: '/enrollments',
  addDropRequests: '/add-drop-requests',
  assessmentComponents: '/assessment-components',
  scoreEntries: '/score-entries',
  gradeRecords: '/grade-records',
  gradingScales: '/grading-scales',
  gradePoints: '/grade-points',
  // AI models
  aiModels: '/ai/models',
  aiPrompts: '/ai/prompts',
  aiEvaluations: '/ai/evaluations',
  aiFeatureFlags: '/ai/feature-flags',
  aiUsage: '/ai/usage',
  aiModelCards: '/ai/model-cards',
} as const;
