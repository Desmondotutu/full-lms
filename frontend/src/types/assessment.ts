// ── TG-3.1: Question Bank ─────────────────────────────────────────────────

export interface QuestionCategory {
  id: number;
  name: string;
  code: string;
  parent_id: number | null;
  parent_code: string;
  description: string;
  sort_order: number;
  is_active: boolean;
  children_count: number;
  question_count?: number;
  children?: QuestionCategory[];
  created_at: string;
  updated_at: string;
}

export type QuestionType =
  | 'mcq_single' | 'mcq_multi' | 'true_false' | 'fill_blank'
  | 'essay' | 'passage_based' | 'ordering' | 'matching'
  // Sprint 27 aviation scenario types (mapping rows #11–13).
  | 'flight_scenario' | 'simulator_scenario' | 'regulatory_interpretation'
  // P2 Blackboard parity types (audit E4/E5).
  | 'calculated_formula' | 'calculated_numeric'
  | 'hotspot' | 'jumbled_sentence'
  | 'informationitem';

// ── P2 question-type content shapes ─────────────────────────────────────
// Authored content / answer key / answer_data per type; the backend
// definitions live in assessment/services/question_types.py. Delivery
// (RenderedQuestion.content) is sanitized: formula + ranges, hotspot
// regions and correct flags never reach the learner.

export type ToleranceType = 'absolute' | 'percent';

export interface CalculatedVariable {
  name: string;
  min: number;
  max: number;
  decimals: number;
}

export interface CalculatedFormulaContent {
  stem: string;
  variables: CalculatedVariable[];
  formula: string;
  unit?: string;
}

export interface CalculatedNumericContent {
  stem: string;
  unit?: string;
}

export interface HotspotRegion {
  id: string;
  /** Percentages of the image dimensions, 0–100. */
  x: number;
  y: number;
  width: number;
  height: number;
  is_correct: boolean;
  label?: string;
}

export interface HotspotContent {
  stem: string;
  image_url: string;
  image_file_key?: string;
  image_alt?: string;
  regions: HotspotRegion[];
}

export interface JumbledBlank {
  name: string;
  options: Array<{ id: string; text: string; is_correct: boolean }>;
}

export interface JumbledSentenceContent {
  stem: string;
  blanks: JumbledBlank[];
}

/** Sanitized calculated-formula delivery: substituted stem + values. */
export interface CalculatedFormulaDelivery {
  stem: string;
  variable_values: Record<string, number>;
  unit?: string;
}

export interface HotspotDelivery {
  stem: string;
  image_url: string;
  image_alt: string;
}

export interface JumbledSentenceDelivery {
  stem: string;
  blanks: Array<{
    name: string;
    options: Array<{ id: string; text: string }>;
  }>;
}

export interface QuestionMediaUpload {
  file_key: string;
  url: string;
  original_filename: string;
  id?: number;
  question?: number;
}

export interface Question {
  id: number;
  title: string;
  question_type: QuestionType;
  difficulty:
    | 'beginner' | 'elementary' | 'intermediate'
    | 'upper_intermediate' | 'advanced' | 'expert';
  categories: number[];
  categories_ids?: number[];
  language: string;
  current_version_number: number;
  status: 'draft' | 'review' | 'published' | 'retired';
  versions: QuestionVersion[];
  media: QuestionMedia[];
  owner: number;
  owner_name: string;
  times_used: number;
  average_score_pct: number | null;
  created_at: string;
  updated_at: string;
}

export interface QuestionVersion {
  id: number;
  question: number;
  version_number: number;
  content: Record<string, unknown>;
  points: string;
  partial_credit: boolean;
  negative_marking: boolean;
  negative_marking_penalty: string;
  answer_key: ObjectiveAnswerKey | null;
  published_by: number;
  published_by_name: string;
  published_at: string | null;
  change_summary: string;
}

export interface QuestionMedia {
  id: number;
  question: number;
  media_type: 'image' | 'audio' | 'video' | 'diagram';
  file_key: string;
  original_filename: string;
  alt_text: string;
  sort_order: number;
  uploaded_by: number;
  uploaded_by_name: string;
  created_at: string;
}

export interface ObjectiveAnswerKey {
  id: number;
  question_version: number;
  correct_answer: Record<string, unknown>;
  partial_credit_rules: Record<string, unknown>;
  explanation: string;
  created_at: string;
  updated_at: string;
}

// ── TG-3.2: Assessment Delivery ──────────────────────────────────────────────

export interface Assessment {
  id: number;
  course_offering: number;
  title: string;
  description: string;
  instructions: string;
  time_limit_minutes: number | null;
  navigation_mode: 'linear' | 'free' | 'section_locked';
  allow_backtracking: boolean;
  max_attempts: number;
  cooldown_minutes: number;
  deadline: string | null;
  total_points: string;
  passing_score_pct: string;
  show_results_after: boolean;
  show_correct_answers: boolean;
  shuffle_questions: boolean;
  shuffle_options: boolean;
  requires_access_code?: boolean;
  access_code?: string;
  anonymous_grading?: 'none' | 'blind' | 'double';
  peer_review_enabled?: boolean;
  peer_review_count?: number;
  class_conversations_enabled?: boolean;
  /** P0c: requester's own accommodations (detail serializer only). */
  my_accommodations?: Array<{ accommodation_type: string; value: string }>;
  effective_time_limit_minutes?: number | null;
  // Sprint 27 — gradebook category and shared group attempts (row #5).
  assignment_type:
    | 'knowledge' | 'flight_training' | 'simulator_session'
    | 'briefing' | 'competency';
  group_assignment: boolean;
  group_set: number | null;
  group_max_attempts: number | null;
  status: 'draft' | 'published' | 'closed';
  sections: AssessmentSection[];
  created_by: number;
  created_by_name: string;
  created_at: string;
  updated_at: string;
}

export interface AssessmentSection {
  id: number;
  assessment: number;
  title: string;
  description: string;
  instructions: string;
  order: number;
  time_limit_minutes: number | null;
  randomize_questions: boolean;
  pool_count: number | null;
  page_breaks: number;
  assigned_questions: AssessmentSectionQuestion[];
  question_count: number;
  created_at: string;
  updated_at: string;
}

export interface AssessmentSectionQuestion {
  id: number;
  section: number;
  question_version: number;
  order: number;
  override_points: string | null;
  effective_points: string;
  question_title: string;
  question_type: string;
}

export interface AssessmentAccommodation {
  id: number;
  assessment: number;
  student: number;
  student_name: string;
  accommodation_type:
    | 'extra_time_pct' | 'extra_time_fixed' | 'separate_room'
    | 'screen_reader' | 'large_print' | 'color_blind' | 'custom'
    | 'medical_certificate' | 'flight_currency';
  value: string;
  reason: string;
  // Rows #23–24 — the credential that justifies an aviation accommodation.
  credential_kind: '' | 'licence' | 'medical' | 'type_rating';
  credential_id: number | null;
  credential_reference: string;
  is_aviation: boolean;
  approved_by: number;
  approved_by_name: string;
  approved_at: string | null;
  created_at: string;
}

export interface AssessmentAttempt {
  id: number;
  assessment: number;
  assessment_title?: string;
  student: number;
  student_name?: string;
  is_preview?: boolean;
  // Set on shared group attempts; every member of the group can work it.
  group: number | null;
  attempt_number: number;
  started_at: string;
  deadline_at: string;
  last_activity_at: string;
  accumulated_time_seconds: number;
  grace_period_minutes: number;
  current_section_order: number;
  current_question_order: number;
  status: 'in_progress' | 'submitted' | 'timed_out' | 'abandoned';
  submitted_at: string | null;
  idempotency_key: string | null;
  total_score: string | null;
  percentage: string | null;
  passed: boolean | null;
  remaining_seconds: number;
  is_timed_out: boolean;
  answers: AttemptAnswer[];
  snapshot: AttemptSnapshot | null;
  receipt: SubmissionReceipt | null;
  created_at: string;
  updated_at: string;
}

export interface AttemptSnapshot {
  id: number;
  attempt: number;
  assessment_data: Record<string, unknown>;
  randomization_seed: string;
  created_at: string;
}

export interface AttemptAnswer {
  id: number;
  attempt: number;
  question_version: number;
  section_order: number;
  question_order: number;
  answer_data: Record<string, unknown> | null;
  status: 'unanswered' | 'saved' | 'submitted' | 'flagged';
  // Sprint 27 — objective auto-grading per answer.
  score: string | null;
  is_correct: boolean | null;
  time_spent_seconds: number;
  save_version: number;
  last_saved_at: string | null;
  question_stem: string;
  created_at: string;
  updated_at: string;
}

export interface SubmissionReceipt {
  id: number;
  attempt: number;
  receipt_id: string;
  submitted_at: string;
  sections_completed: number;
  total_questions: number;
  questions_answered: number;
  questions_flagged: number;
  time_spent_total_seconds: number;
  email_sent: boolean;
  email_sent_at: string | null;
}

// ── TG-3.3: Scoring & Marking ─────────────────────────────────────────────────

export interface Rubric {
  id: number;
  title: string;
  description: string;
  assessment: number | null;
  question_version: number | null;
  total_max_score: string;
  is_active: boolean;
  criteria: RubricCriterion[];
  created_by: number;
  created_by_name: string;
  created_at: string;
  updated_at: string;
}

export interface RubricCriterion {
  id: number;
  rubric: number;
  name: string;
  description: string;
  max_score: string;
  weight: string;
  sort_order: number;
  levels: RubricLevel[];
}

export interface RubricLevel {
  level: number;
  label: string;
  range: string;
  description: string;
}

export interface ManualMarking {
  id: number;
  attempt_answer: number;
  marker: number;
  marker_name: string;
  score: string | null;
  max_score: string;
  rubric_scores: Record<string, string>;
  general_comment: string;
  inline_comments: Record<string, string>;
  is_blind: boolean;
  is_secondary: boolean;
  discrepancy_flagged: boolean;
  discrepancy_threshold_pct: string;
  moderation_actions: ModerationAction[];
  marked_at: string;
  created_at: string;
}

export interface ManualMarkingQueue {
  id: number;
  assessment: number;
  assessment_title: string;
  section: number | null;
  section_title: string;
  marker: number | null;
  marker_name: string;
  status: 'pending' | 'assigned' | 'in_progress' | 'completed';
  total_items: number;
  completed_items: number;
  created_at: string;
  updated_at: string;
}

export interface ModerationAction {
  id: number;
  manual_marking: number;
  moderator: number;
  moderator_name: string;
  action: 'approve' | 'return' | 'override';
  reason: string;
  score_before: string | null;
  score_after: string | null;
  taken_at: string;
}

export interface GradeAppeal {
  id: number;
  attempt: number;
  assessment_title: string;
  student: number;
  student_name: string;
  reason: string;
  appealed_answers: number[];
  status: 'pending' | 'under_review' | 'upheld' | 'denied' | 'withdrawn';
  reviewed_by: number | null;
  reviewed_by_name: string;
  review_notes: string;
  reviewed_at: string | null;
  appeal_deadline: string;
  original_score: string | null;
  revised_score: string | null;
  created_at: string;
  updated_at: string;
}

// ── P0b: authoring / delivery payloads ────────────────────────────────────

/** Compact row from GET /api/questions/ (QuestionListSerializer). */
export interface QuestionListEntry {
  id: number;
  title: string;
  question_type: QuestionType;
  difficulty: Question['difficulty'];
  language: string;
  current_version_number: number;
  status: Question['status'];
  categories: number[];
  categories_names: string[];
  latest_version_id: number | null;
  points: string | null;
  times_used: number;
  average_score_pct: number | null;
  updated_at: string;
}

/** One-request authoring payload; backend freezes a version + key. */
export interface QuestionWritePayload {
  title: string;
  question_type: QuestionType;
  difficulty?: Question['difficulty'];
  categories_ids?: number[];
  language?: string;
  content?: Record<string, unknown>;
  points?: string;
  partial_credit?: boolean;
  correct_answer?: Record<string, unknown> | null;
  explanation?: string;
  change_summary?: string;
  publish_question?: boolean;
}

export interface AssessmentSlot {
  id: number;
  assessment: number;
  section: number | null;
  slot_number: number;
  page: number;
  display_number: string;
  require_previous: boolean;
  max_mark: string | null;
  reference_mode: 'specific' | 'latest' | 'random';
  question_version: number | null;
  bank_entry: number | null;
  set_reference: number | null;
  random_count: number | null;
  sort_order: number;
  question_title: string;
  question_type: string;
  created_at: string;
}

export interface QuestionSetReference {
  id: number;
  using_context_type: string;
  using_context_id: number | null;
  component: string;
  area: string;
  item_id: number | null;
  source_category: number;
  filter_condition: Record<string, unknown>;
  count: number;
  sort_order: number;
  created_at: string;
}

export interface SetReferencePreview {
  count: number;
  sample: Array<{
    bank_entry: number;
    title: string;
    question_type: string;
  }>;
}

/** Sanitized question as delivered in layout / review payloads. */
export interface RenderedQuestion {
  id: number;
  question_type: QuestionType;
  stem: string;
  content: Record<string, unknown>;
  points: string;
  default_mark: string | null;
  penalty: string;
  general_feedback: string;
  hints: Array<{ order: number; text: string }>;
}

export interface AttemptLayoutSlot {
  slot_number: number;
  page: number;
  max_mark: string;
  question: RenderedQuestion;
  state: string;
  flagged: boolean;
  answer_data: Record<string, unknown> | null;
  fraction: string | null;
}

export interface AttemptLayout {
  attempt: number;
  assessment: number;
  assessment_title: string;
  status: AssessmentAttempt['status'];
  is_preview: boolean;
  deadline_at: string;
  remaining_seconds: number;
  behaviour: string;
  questions_per_page: number;
  pages: Array<{ page: number; slots: AttemptLayoutSlot[] }>;
}

export interface AttemptReviewQuestion {
  slot_number: number;
  page: number;
  question_version: number;
  max_mark: string;
  score: string | null;
  question: RenderedQuestion;
  answer_data?: Record<string, unknown> | null;
  state?: string;
  fraction?: string | null;
  correct?: boolean;
  feedback?: string;
}

export interface AttemptReview {
  attempt: number;
  status: string;
  is_preview: boolean;
  window: string;
  options: Record<string, boolean>;
  grade?: {
    total_score: string | null;
    percentage: string | null;
    passed: boolean | null;
    passing_score_pct: string;
  };
  questions?: AttemptReviewQuestion[];
  general_feedback?: Array<{
    slot_number: number;
    question_version: number;
    feedback: string;
  }>;
  correct_answers?: Array<{
    slot_number: number;
    question_version: number;
    correct_answer: Record<string, unknown> | null;
    answers: Array<{ answer: string; fraction: string; feedback: string }>;
  }>;
  overall_feedback?: Array<{
    min_grade_pct: string;
    max_grade_pct: string;
    feedback: string;
  }>;
}

export interface GradingReport {
  graded?: number;
  pending_manual?: number;
  unanswered?: number;
  possible?: string;
  total_score?: string | null;
  percentage?: string | null;
  passed?: boolean | null;
  replayed?: boolean;
}

export type AttemptWithGrading = AssessmentAttempt & {
  grading?: GradingReport;
};
