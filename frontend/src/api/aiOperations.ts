/**
 * AI operations API (Phase 3, Sprint 18).
 *
 * Three refusal shapes come out of this module and the distinctions are load
 * bearing — the UI does different things for each:
 *
 * - **403** `{code, detail}` — about the *actor*. Not enrolled, not this
 *   course's staff, may not re-route a feature.
 * - **409** `{code, detail, remediation}` — about the *request or the state*.
 *   A budget ceiling, a draft that is not approved, output that failed
 *   validation. The `raw_response` field is the model's own rejected reply,
 *   and it is shown to the instructor verbatim rather than hidden: "the model
 *   got this wrong" is only actionable if you can see what it said.
 * - **503** `{code, detail}` — every provider is down. Distinct from 409 so the
 *   page can say "try again shortly" instead of "do something different".
 */
import apiClient from './client';

export type AIScope = 'provider' | 'institution' | 'course' | 'user';
export type DraftStatus = 'draft' | 'in_review' | 'approved' | 'published' | 'rejected';
export type DraftKind =
  | 'grading_feedback'
  | 'assessment'
  | 'course_design'
  | 'tutor_summary'
  | 'outcome'
  // Sprint 30/32 — aviation documents grounded in a pilot's training record.
  // The review desk below keeps serving them alongside the course kinds;
  // the flight-specific desk (FlightReviewDesk) filters this union down.
  | 'flight_briefing'
  | 'flight_debrief'
  | 'compliance_check'
  // C11 completion: publishing materialises an Announcement.
  | 'announcement';

export interface FeatureRoute {
  id: number;
  feature: string;
  model: number;
  model_display: string;
  provider: string;
  deployment_status: string;
  priority: number;
  is_active: boolean;
  skip_on_failure: boolean;
  notes: string;
}

export interface FeatureSummary {
  feature: string;
  label: string;
  models: number;
}

export interface BudgetAlert {
  level: 'warning' | 'blocked';
  spend_usd: string;
  limit_usd: string;
  message: string;
  created_at: string;
}

export interface Budget {
  id: number;
  scope: AIScope;
  scope_display: string;
  name: string;
  limit_usd: string;
  warning_threshold: string;
  hard_stop: boolean;
  model: number | null;
  model_display: string;
  course_offering: number | null;
  user: number | null;
  is_active: boolean;
  spend_usd: string;
  pct_used: number;
  alerts: BudgetAlert[];
}

export interface Incident {
  id: number;
  feature: string;
  provider: string;
  model_id: string;
  error: string;
  latency_ms: number;
  attempted_chain: string[];
  served_by: string;
  resolved_by: 'failover' | 'degraded' | 'none';
  all_providers_down: boolean;
  created_at: string;
}

export interface IncidentSummary {
  total: number;
  degraded: number;
  recovered_by_failover: number;
  last_degraded_at: string | null;
}

export interface DraftEvent {
  id: number;
  action: string;
  actor_name: string;
  from_status: string;
  to_status: string;
  code: string;
  detail: string;
  version: number;
  created_at: string;
}

export interface Draft {
  id: number;
  kind: DraftKind;
  kind_display: string;
  feature: string;
  status: DraftStatus;
  title: string;
  body: Record<string, unknown>;
  target: Record<string, unknown>;
  course_offering: number | null;
  course_offering_label: string;
  version: number;
  parent: number | null;
  latest: boolean;
  model_name: string;
  provider_name: string;
  is_ai_generated: boolean;
  visible_to_student: boolean;
  version_count: number;
  requested_by_name: string;
  approved_by_name: string;
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

/** Envelope every generator returns alongside the created draft. */
export interface GenerationResult {
  draft: Draft;
  model_name: string;
  provider: string;
  degraded: boolean;
  estimated_cost_usd: string;
}

export interface ModelOption {
  id: number;
  display_name: string;
  provider: string;
  recommended: boolean;
  reason: string;
  priority: number;
  estimated_cost_usd: string;
}

export interface TutorMessage {
  id: number;
  role: 'student' | 'assistant';
  body: string;
  citations: { content_item: number; title: string }[];
  was_redacted: boolean;
  redactions: { label: string; count: number }[];
  blocked: boolean;
  guardrail: string;
  model_name: string;
  provider_name: string;
  degraded: boolean;
  created_at: string;
}

export interface TutorThread {
  conversation_id: number;
  /** C12: set when the thread belongs to a placeable AI Conversation item. */
  content_item_id?: number | null;
  student_name: string;
  title: string;
  message_count: number;
  blocked_count: number;
  reviewed: boolean;
  reviewed_by_name: string;
  created_at: string;
}

export interface TutorThreadsResponse {
  threads: TutorThread[];
  guardrails: { total_blocked: number; by_guardrail: Record<string, number> };
}

export interface CostReport {
  period_start: string;
  total_usd: string;
  call_count: number;
  rows: {
    provider: string;
    model: string;
    feature: string;
    cost_usd: string;
    calls: number;
    tokens: number | null;
  }[];
  by_feature: Record<string, { cost_usd: string; calls: number }>;
}

// ── Refusal parsing ─────────────────────────────────────────────────────────

export interface Refusal {
  code: string;
  detail: string;
  remediation?: Record<string, unknown>;
  status: number;
  /** The model's rejected reply, when the backend attached one. */
  rawResponse?: string;
}

/**
 * Turn any failed response into a Refusal.
 *
 * The fallback matters: a 500 with an HTML body has no `detail`, and showing
 * "Something went wrong" for every one of them would hide the refusals that
 * *do* have an explanation.
 */
export function asRefusal(error: unknown): Refusal {
  const response = (error as { response?: { status?: number; data?: Record<string, unknown> } })
    ?.response;
  const data = response?.data ?? {};
  return {
    code: typeof data.code === 'string' ? data.code : 'error',
    detail:
      typeof data.detail === 'string' && data.detail
        ? data.detail
        : 'Something went wrong talking to the AI service.',
    remediation: (data.remediation as Record<string, unknown>) ?? {},
    status: response?.status ?? 0,
    rawResponse: typeof data.raw_response === 'string' ? data.raw_response : undefined,
  };
}

/** True when the request was refused because the actor may not do it. */
export function isPermissionRefusal(refusal: Refusal): boolean {
  return refusal.status === 403;
}

/** True when every provider was unavailable — "try again", not "do something else". */
export function isOutage(refusal: Refusal): boolean {
  return refusal.status === 503;
}

export const aiOperationsApi = {
  // Routing (task 1)
  featureRoutes: () => apiClient.get<FeatureRoute[]>('/ai/feature-routes/'),
  featureSummary: () => apiClient.get<{ features: FeatureSummary[] }>('/ai/feature-routes/features/'),

  // Budgets (task 2)
  budgets: () => apiClient.get<Budget[]>('/ai/budgets/'),
  costReport: () => apiClient.get<CostReport>('/ai/budgets/cost-report/'),

  // Incidents (task 3)
  incidents: () => apiClient.get<Incident[]>('/ai/incidents/'),
  incidentSummary: () => apiClient.get<IncidentSummary>('/ai/incidents/summary/'),

  // The approval desk (task 8)
  drafts: () => apiClient.get<Draft[]>('/ai/drafts/'),
  draft: (id: number) => apiClient.get<Draft>(`/ai/drafts/${id}/`),
  draftHistory: (id: number) =>
    apiClient.get<{ versions: Draft[]; events: DraftEvent[] }>(`/ai/drafts/${id}/history/`),
  draftDiff: (id: number) =>
    apiClient.get<{ changed: boolean; versions: number[]; fields_changed: string[]; text_diff?: string[] }>(
      `/ai/drafts/${id}/diff/`,
    ),
  submitDraft: (id: number) => apiClient.post<Draft>(`/ai/drafts/${id}/submit/`),
  approveDraft: (id: number) => apiClient.post<Draft>(`/ai/drafts/${id}/approve/`),
  publishDraft: (id: number) => apiClient.post<Draft>(`/ai/drafts/${id}/publish/`),
  rejectDraft: (id: number, reason: string) =>
    apiClient.post<Draft>(`/ai/drafts/${id}/reject/`, { reason }),
  reviseDraft: (id: number, body: Record<string, unknown>, title?: string) =>
    apiClient.post<Draft>(`/ai/drafts/${id}/revise/`, { body, title }),

  // Tutor (task 4)
  askTutor: (
    courseOffering: number,
    question: string,
    conversation?: number,
    contentItem?: number,
  ) =>
    apiClient.post<{
      conversation_id: number;
      content_item_id?: number | null;
      answer: TutorMessage;
    }>('/ai/tutor/ask/', {
      course_offering: courseOffering,
      question,
      conversation,
      content_item: contentItem,
    }),
  tutorThreads: (courseOffering: number, contentItem?: number) =>
    apiClient.get<TutorThreadsResponse>('/ai/tutor/threads/', {
      params: { course_offering: courseOffering, content_item: contentItem },
    }),
  reviewTutorThread: (id: number) =>
    apiClient.post<{ conversation_id: number; reviewed: boolean }>(
      `/ai/tutor/threads/${id}/review/`,
    ),
  tutorTranscript: (id: number) =>
    apiClient.get<{ messages: TutorMessage[] }>(`/ai/tutor/threads/${id}/`),

  // Generators and selector (tasks 5, 6, 7). Every generator returns the
  // same envelope; generating only ever creates a draft — approval (the
  // requester may approve their own) and then publish are separate
  // transitions above.
  designCourse: (courseOffering: number, brief: string, weeks: number, title?: string) =>
    apiClient.post<GenerationResult>('/ai/design/course/', {
      course_offering: courseOffering,
      brief,
      weeks,
      ...(title?.trim() ? { title: title.trim() } : {}),
    }),
  generateAnnouncement: (courseOffering: number, brief: string) =>
    apiClient.post<GenerationResult>('/ai/generate/announcement/', {
      course_offering: courseOffering,
      brief,
    }),
  generateAssessment: (payload: {
    course_offering: number;
    outcomes: string[];
    count: number;
    difficulty: string;
    bloom_levels?: string[];
    kinds?: string[];
    /**
     * Target question bank. Always send it from bank flows: with it,
     * publish materialises draft questions into that category; without
     * it, publish is status-only and creates nothing.
     */
    category_id?: number;
  }) => apiClient.post<GenerationResult>('/ai/generate/assessment/', payload),
  modelOptions: (feature: string, tokens = 2000) =>
    apiClient.get<{ feature: string; estimate_tokens: number; options: ModelOption[] }>(
      '/ai/model-options/',
      { params: { feature, tokens } },
    ),

  // What a student may see (task 8's read path)
  visibleContent: (kind: string, courseOffering?: number) =>
    apiClient.get<{ items: { id: number; kind: string; title: string; body: Record<string, unknown>; model_name: string; approved_by: string }[] }>(
      '/ai/content/',
      { params: { kind, course_offering: courseOffering } },
    ),
};