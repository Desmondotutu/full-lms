// ═══════════════════════════════════════════════════════════════════════════════
// Phase 5 types: SRS, diagnostics, analytics, AI, audio, rubrics
// ═══════════════════════════════════════════════════════════════════════════════

// ── TG-3.4: Language Test Framework (needed by speaking test) ──────────────────

export interface LanguageTestAttempt {
  id: number;
  language_test: number;
  test_title: string;
  student: number;
  student_name: string;
  assessment_attempt: number | null;
  started_at: string;
  completed_at: string | null;
  total_raw_score: string | null;
  total_scaled_score: string | null;
  total_percentage: string | null;
  cefr_level: string;
  cefr_evidence_level: string;
  skill_scores: Record<string, unknown>;
  status: 'in_progress' | 'completed' | 'abandoned';
}

// ── TG-5.1.4: SRS Practice Engine ─────────────────────────────────────────────

export interface CardItem {
  id: number;
  deck: number;
  item_type: 'vocabulary' | 'grammar' | 'pronunciation' | 'custom';
  content: Record<string, unknown>;
  tags: string[];
  difficulty: number;
  sort_order: number;
  is_active: boolean;
  created_at: string;
}

export interface CardItemListEntry {
  id: number;
  deck: number;
  item_type: string;
  difficulty: number;
  sort_order: number;
  is_active: boolean;
}

export interface Deck {
  id: number;
  title: string;
  description: string;
  deck_type: 'vocabulary' | 'grammar' | 'pronunciation' | 'custom' | 'mixed';
  language: string;
  course_offering: number | null;
  language_test: number | null;
  target_cefr: string;
  is_auto_generated: boolean;
  is_active: boolean;
  created_by: number;
  items: CardItem[];
  item_count: number;
  created_at: string;
  updated_at: string;
}

export interface DeckListEntry {
  id: number;
  title: string;
  deck_type: string;
  language: string;
  target_cefr: string;
  item_count: number;
  is_active: boolean;
  created_at: string;
}

export interface PracticeSession {
  id: number;
  student: number;
  student_name: string;
  deck: number;
  deck_title: string;
  started_at: string;
  completed_at: string | null;
  items_reviewed: number;
  items_correct: number;
  average_quality: number;
  duration_seconds: number | null;
}

export interface CardProgress {
  id: number;
  student: number;
  student_name: string;
  card: number;
  ease_factor: number;
  interval: number;
  repetitions: number;
  next_review_at: string;
  last_reviewed_at: string | null;
  consecutive_correct: number;
  total_reviews: number;
  total_correct: number;
  is_mastered: boolean;
  created_at: string;
  updated_at: string;
}

export interface ReviewLog {
  id: number;
  session: number;
  card: number;
  student: number;
  student_name: string;
  quality: number;
  response_time_ms: number | null;
  ease_before: number;
  ease_after: number;
  interval_before: number;
  interval_after: number;
  created_at: string;
}

export interface MasteryCurve {
  id: number;
  student: number;
  student_name: string;
  deck: number;
  deck_title: string;
  snapshot_date: string;
  items_seen: number;
  items_mastered: number;
  items_due_today: number;
  average_ease: number | null;
  average_quality: number | null;
  streak_days: number;
}

// ── TG-5.1.5: Diagnostic Assessments ────────────────────────────────────────

export interface DiagnosticTest {
  id: number;
  language_test: number;
  test_title: string;
  auto_generate_profile: boolean;
  min_questions_per_skill: number;
  weak_threshold_pct: number;
  strong_threshold_pct: number;
  created_at: string;
}

export interface SkillProfile {
  id: number;
  student: number;
  student_name: string;
  language: string;
  skills: Record<string, unknown>;
  primary_weakness: string;
  secondary_weakness: string;
  recommended_focus: string;
  generated_at: string;
  source_test: number | null;
}

export interface RecommendationRule {
  id: number;
  name: string;
  description: string;
  condition: Record<string, unknown>;
  action: string;
  action_params: Record<string, unknown>;
  priority: number;
  is_active: boolean;
  created_at: string;
}

export interface PathStep {
  id: number;
  path: number;
  step_number: number;
  title: string;
  description: string;
  target_skill: string;
  prerequisites: string[];
  decks: number[];
  completion_criteria: Record<string, unknown>;
  status: 'pending' | 'in_progress' | 'completed' | 'skipped';
  completed_at: string | null;
  created_at: string;
}

export interface LearningPath {
  id: number;
  student: number;
  student_name: string;
  language: string;
  title: string;
  description: string;
  source_profile: number | null;
  status: string;
  steps: PathStep[];
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface LearningPathListEntry {
  id: number;
  student: number;
  student_name: string;
  language: string;
  title: string;
  status: string;
  step_count: number;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

// ── TG-5.3: Analytics Engine ────────────────────────────────────────────────

export interface PerformanceSnapshot {
  id: number;
  student: number;
  student_name: string;
  language_test: number;
  test_title: string;
  snapshot_date: string;
  overall_cefr: string;
  overall_score_pct: string;
  skill_scores: Record<string, unknown>;
  cefr_change: string;
  score_change_pct: string | null;
  attempt_count: number;
  average_score: string;
  best_score: string;
  total_time_minutes: number;
  created_at: string;
}

export interface CohortPerformance {
  id: number;
  course_offering: number;
  offering_name: string;
  language_test: number;
  snapshot_date: string;
  student_count: number;
  completed_count: number;
  average_score_pct: string;
  median_score_pct: string;
  std_dev_score: string;
  min_score_pct: string;
  max_score_pct: string;
  cefr_distribution: Record<string, unknown>;
  skill_averages: Record<string, unknown>;
  pass_rate_pct: string;
  created_at: string;
}

export interface InstructorAnalytics {
  id: number;
  instructor: number;
  instructor_name: string;
  course_offering: number;
  snapshot_date: string;
  active_students: number;
  average_attendance_pct: string;
  assessments_created: number;
  average_completion_rate_pct: string;
  average_turnaround_hours: string;
  struggling_students: number;
  at_risk_count: number;
  created_at: string;
}

export interface ItemAnalysis {
  id: number;
  question_version: number;
  assessment: number;
  snapshot_date: string;
  total_attempts: number;
  attempts_answered: number;
  difficulty_index: string;
  discrimination_index: string;
  distractor_distribution: Record<string, unknown>;
  point_biserial: string | null;
  average_time_seconds: string;
  created_at: string;
}

// ── TG-5.2 + TG-5.4: AI Infrastructure ──────────────────────────────────────

export interface AIModel {
  id: number;
  provider: string;
  model_id: string;
  display_name: string;
  version: string;
  capabilities: string[];
  deployment_status: 'development' | 'testing' | 'production' | 'deprecated';
  cost_per_1k_input_tokens: string;
  cost_per_1k_output_tokens: string;
  average_latency_ms: number;
  p95_latency_ms: number;
  release_notes: string;
  model_card_url: string;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface PromptTemplate {
  id: number;
  name: string;
  description: string;
  capability: string;
  template_body: string;
  variables: string[];
  version: number;
  is_active: boolean;
  created_by: number;
  created_by_name: string;
  created_at: string;
}

export interface AIEvaluationResult {
  id: number;
  evaluation_type: string;
  attempt_answer: number | null;
  language_attempt: number | null;
  input_hash: string;
  input_length: number;
  score: string | null;
  per_criterion_scores: Record<string, unknown>;
  feedback_text: string;
  analysis_data: Record<string, unknown>;
  model: number;
  model_display: string;
  prompt_template: number;
  prompt_name: string;
  rubric_version: string;
  confidence_score: string;
  confidence_threshold_met: boolean;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_estimate: string;
  request_id: string;
  prompt_hash: string;
  output_hash: string;
  status: 'pending' | 'in_progress' | 'completed' | 'failed' | 'overridden';
  error_message: string;
  overridden_by: number | null;
  overridden_by_name: string;
  overridden_at: string | null;
  override_reason: string;
  original_score: string | null;
  created_at: string;
  updated_at: string;
}

export interface AIFeatureFlag {
  id: number;
  scope: 'institution' | 'course' | 'assessment';
  scope_id: number;
  capability: string;
  enabled: boolean;
  changed_by: number;
  changed_by_name: string;
  changed_at: string;
  reason: string;
}

export interface AIUsageLog {
  id: number;
  model: number;
  model_display: string;
  evaluation_result: number | null;
  tenant_schema: string;
  capability: string;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  cost: string;
  success: boolean;
  error_type: string;
  cached: boolean;
  created_at: string;
}

export interface ModelCard {
  id: number;
  model: number;
  model_display: string;
  purpose: string;
  training_data_summary: string;
  evaluation_results: Record<string, unknown>;
  limitations: string;
  bias_analysis: string;
  appropriate_use_cases: string;
  human_oversight_required: boolean;
  reviewed_by_legal: boolean;
  reviewed_by_privacy: boolean;
  published_at: string | null;
  created_at: string;
  updated_at: string;
}
