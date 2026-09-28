import apiClient from './client';
import type { PaginatedResponse } from './pagination';
import type {
  CardItem,
  CardItemListEntry,
  Deck,
  DeckListEntry,
  PracticeSession,
  CardProgress,
  ReviewLog,
  MasteryCurve,
  DiagnosticTest,
  SkillProfile,
  RecommendationRule,
  LearningPath,
  LearningPathListEntry,
  PathStep,
  PerformanceSnapshot,
  CohortPerformance,
  InstructorAnalytics,
  ItemAnalysis,
  AIModel,
  PromptTemplate,
  AIEvaluationResult,
  AIFeatureFlag,
  AIUsageLog,
  ModelCard,
} from '@/types/phase5';

// ── TG-5.1.4: SRS Practice Engine ────────────────────────────────────────────

export const decksApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<DeckListEntry>>('/srs/decks/', { params });
  },
  get(id: number) {
    return apiClient.get<Deck>(`/srs/decks/${id}/`);
  },
  create(data: Partial<Deck>) {
    return apiClient.post<Deck>('/srs/decks/', data);
  },
  update(id: number, data: Partial<Deck>) {
    return apiClient.patch<Deck>(`/srs/decks/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/srs/decks/${id}/`);
  },
  dueItems(id: number) {
    return apiClient.get<CardProgress[]>(`/srs/decks/${id}/due_items/`);
  },
  snapshotMastery(id: number) {
    return apiClient.post<MasteryCurve>(`/srs/decks/${id}/snapshot_mastery/`);
  },
};

export const cardsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CardItemListEntry>>('/srs/cards/', { params });
  },
  get(id: number) {
    return apiClient.get<CardItem>(`/srs/cards/${id}/`);
  },
  create(data: Partial<CardItem>) {
    return apiClient.post<CardItem>('/srs/cards/', data);
  },
  update(id: number, data: Partial<CardItem>) {
    return apiClient.patch<CardItem>(`/srs/cards/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/srs/cards/${id}/`);
  },
};

export const sessionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<PracticeSession>>('/srs/sessions/', { params });
  },
  get(id: number) {
    return apiClient.get<PracticeSession>(`/srs/sessions/${id}/`);
  },
  create(data: Partial<PracticeSession>) {
    return apiClient.post<PracticeSession>('/srs/sessions/', data);
  },
  complete(id: number, data?: { duration_seconds?: number }) {
    return apiClient.post<PracticeSession>(`/srs/sessions/${id}/complete/`, data);
  },
};

export const progressApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CardProgress>>('/srs/progress/', { params });
  },
  get(id: number) {
    return apiClient.get<CardProgress>(`/srs/progress/${id}/`);
  },
  review(id: number, data: { quality: number; session_id?: number; response_time_ms?: number }) {
    return apiClient.post<CardProgress>(`/srs/progress/${id}/review/`, data);
  },
};

export const reviewLogsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ReviewLog>>('/srs/reviews/', { params });
  },
  get(id: number) {
    return apiClient.get<ReviewLog>(`/srs/reviews/${id}/`);
  },
};

export const masteryCurvesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<MasteryCurve>>('/srs/mastery/', { params });
  },
  get(id: number) {
    return apiClient.get<MasteryCurve>(`/srs/mastery/${id}/`);
  },
};

// ── TG-5.1.5: Diagnostic Assessments ──────────────────────────────────────

export const diagnosticTestsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<DiagnosticTest>>('/diagnostics/tests/', { params });
  },
  get(id: number) {
    return apiClient.get<DiagnosticTest>(`/diagnostics/tests/${id}/`);
  },
  create(data: Partial<DiagnosticTest>) {
    return apiClient.post<DiagnosticTest>('/diagnostics/tests/', data);
  },
  update(id: number, data: Partial<DiagnosticTest>) {
    return apiClient.patch<DiagnosticTest>(`/diagnostics/tests/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/diagnostics/tests/${id}/`);
  },
};

export const skillProfilesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<SkillProfile>>('/diagnostics/profiles/', { params });
  },
  get(id: number) {
    return apiClient.get<SkillProfile>(`/diagnostics/profiles/${id}/`);
  },
  generatePath(id: number) {
    return apiClient.post<LearningPath>(`/diagnostics/profiles/${id}/generate_path/`);
  },
};

export const recommendationRulesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<RecommendationRule>>('/diagnostics/rules/', { params });
  },
  get(id: number) {
    return apiClient.get<RecommendationRule>(`/diagnostics/rules/${id}/`);
  },
  create(data: Partial<RecommendationRule>) {
    return apiClient.post<RecommendationRule>('/diagnostics/rules/', data);
  },
  update(id: number, data: Partial<RecommendationRule>) {
    return apiClient.patch<RecommendationRule>(`/diagnostics/rules/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/diagnostics/rules/${id}/`);
  },
};

export const learningPathsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<LearningPathListEntry>>('/diagnostics/paths/', { params });
  },
  get(id: number) {
    return apiClient.get<LearningPath>(`/diagnostics/paths/${id}/`);
  },
};

export const pathStepsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<PathStep>>('/diagnostics/steps/', { params });
  },
  get(id: number) {
    return apiClient.get<PathStep>(`/diagnostics/steps/${id}/`);
  },
  update(id: number, data: Partial<PathStep>) {
    return apiClient.patch<PathStep>(`/diagnostics/steps/${id}/`, data);
  },
};

// ── TG-5.3: Analytics Engine ──────────────────────────────────────────────

export const performanceSnapshotsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<PerformanceSnapshot>>('/analytics/snapshots/', { params });
  },
  get(id: number) {
    return apiClient.get<PerformanceSnapshot>(`/analytics/snapshots/${id}/`);
  },
  regenerate(data: { student_id: number; language_test_id: number }) {
    return apiClient.post<PerformanceSnapshot>('/analytics/snapshots/regenerate/', data);
  },
};

export const cohortPerformanceApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CohortPerformance>>('/analytics/cohorts/', { params });
  },
  get(id: number) {
    return apiClient.get<CohortPerformance>(`/analytics/cohorts/${id}/`);
  },
};

export const instructorAnalyticsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<InstructorAnalytics>>('/analytics/instructor/', { params });
  },
  get(id: number) {
    return apiClient.get<InstructorAnalytics>(`/analytics/instructor/${id}/`);
  },
};

export const itemAnalysisApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ItemAnalysis>>('/analytics/items/', { params });
  },
  get(id: number) {
    return apiClient.get<ItemAnalysis>(`/analytics/items/${id}/`);
  },
};

// ── TG-5.2 + TG-5.4: AI Infrastructure ──────────────────────────────────

export const aiModelsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AIModel>>('/ai/models/', { params });
  },
  get(id: number) {
    return apiClient.get<AIModel>(`/ai/models/${id}/`);
  },
};

export const promptsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<PromptTemplate>>('/ai/prompts/', { params });
  },
  get(id: number) {
    return apiClient.get<PromptTemplate>(`/ai/prompts/${id}/`);
  },
  create(data: Partial<PromptTemplate>) {
    return apiClient.post<PromptTemplate>('/ai/prompts/', data);
  },
  update(id: number, data: Partial<PromptTemplate>) {
    return apiClient.patch<PromptTemplate>(`/ai/prompts/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/ai/prompts/${id}/`);
  },
};

export const aiEvaluationsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AIEvaluationResult>>('/ai/evaluations/', { params });
  },
  get(id: number) {
    return apiClient.get<AIEvaluationResult>(`/ai/evaluations/${id}/`);
  },
  requestEvaluation(data: {
    evaluation_type: string;
    input_content: string;
    capability: string;
    context?: Record<string, unknown>;
  }) {
    return apiClient.post<AIEvaluationResult>('/ai/evaluations/request_evaluation/', data);
  },
  override(id: number, data: { score: string; reason?: string }) {
    return apiClient.post<AIEvaluationResult>(`/ai/evaluations/${id}/override/`, data);
  },
};

export const featureFlagsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AIFeatureFlag>>('/ai/feature-flags/', { params });
  },
  get(id: number) {
    return apiClient.get<AIFeatureFlag>(`/ai/feature-flags/${id}/`);
  },
  create(data: Partial<AIFeatureFlag>) {
    return apiClient.post<AIFeatureFlag>('/ai/feature-flags/', data);
  },
  update(id: number, data: Partial<AIFeatureFlag>) {
    return apiClient.patch<AIFeatureFlag>(`/ai/feature-flags/${id}/`, data);
  },
  check(params: { capability: string; tenant?: string }) {
    return apiClient.get<{ capability: string; enabled: boolean }>('/ai/feature-flags/check/', { params });
  },
};

export const usageLogsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AIUsageLog>>('/ai/usage/', { params });
  },
  get(id: number) {
    return apiClient.get<AIUsageLog>(`/ai/usage/${id}/`);
  },
};

export const modelCardsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ModelCard>>('/ai/model-cards/', { params });
  },
  get(id: number) {
    return apiClient.get<ModelCard>(`/ai/model-cards/${id}/`);
  },
};
