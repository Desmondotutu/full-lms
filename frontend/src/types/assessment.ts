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
  children?: QuestionCategory[];
  created_at: string;
  updated_at: string;
}

export interface Question {
  id: number;
  title: string;
  question_type:
    | 'mcq_single' | 'mcq_multi' | 'true_false' | 'fill_blank'
    | 'essay' | 'passage_based' | 'ordering' | 'matching'
    // Sprint 27 aviation scenario types (mapping rows #11–13).
    | 'flight_scenario' | 'simulator_scenario' | 'regulatory_interpretation';
  difficulty: 'elementary' | 'intermediate' | 'advanced' | 'expert';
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
  anonymous_grading?: 'none' | 'blind' | 'double';
  peer_review_enabled?: boolean;
  peer_review_count?: number;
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
