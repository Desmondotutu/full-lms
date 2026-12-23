import apiClient from './client';
import type { PaginatedResponse } from './pagination';
import type {
  Assessment,
  AssessmentSection,
  AssessmentAttempt,
  AttemptAnswer,
  SubmissionReceipt,
  Question,
  QuestionCategory,
  QuestionVersion,
  ObjectiveAnswerKey,
  Rubric,
  RubricCriterion,
  ManualMarking,
  ManualMarkingQueue,
  GradeAppeal,
  QuestionWritePayload,
  AssessmentSlot,
  QuestionSetReference,
  SetReferencePreview,
  AttemptLayout,
  AttemptReview,
  AttemptWithGrading,
  QuestionMediaUpload,
} from '@/types/assessment';

// ── TG-3.1: Question Bank ─────────────────────────────────────────────────

export const questionCategoriesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<QuestionCategory>>('/question-categories/', { params });
  },
  get(id: number) {
    return apiClient.get<QuestionCategory>(`/question-categories/${id}/`);
  },
  create(data: Partial<QuestionCategory>) {
    return apiClient.post<QuestionCategory>('/question-categories/', data);
  },
  update(id: number, data: Partial<QuestionCategory>) {
    return apiClient.patch<QuestionCategory>(`/question-categories/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/question-categories/${id}/`);
  },
  tree() {
    return apiClient.get<QuestionCategory[]>('/question-categories/tree/');
  },
};

export const questionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Question>>('/questions/', { params });
  },
  get(id: number) {
    return apiClient.get<Question>(`/questions/${id}/`);
  },
  create(data: QuestionWritePayload) {
    return apiClient.post<Question>('/questions/', data);
  },
  update(id: number, data: Partial<QuestionWritePayload>) {
    return apiClient.patch<Question>(`/questions/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/questions/${id}/`);
  },
  publish(id: number) {
    return apiClient.post<{ status: string; version: number }>(`/questions/${id}/publish/`);
  },
  retire(id: number) {
    return apiClient.post<{ status: string }>(`/questions/${id}/retire/`);
  },
  newVersion(id: number) {
    return apiClient.post<{ status: string; version: number }>(`/questions/${id}/new-version/`);
  },
};

export const questionVersionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<QuestionVersion>>('/question-versions/', { params });
  },
  get(id: number) {
    return apiClient.get<QuestionVersion>(`/question-versions/${id}/`);
  },
};

export const questionMediaApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<unknown>>('/question-media/', { params });
  },
  get(id: number) {
    return apiClient.get<unknown>(`/question-media/${id}/`);
  },
  create(data: FormData) {
    return apiClient.post<unknown>('/question-media/', data, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  /** P2 hotspot: upload an image before the question exists; the
   * returned file_key/url go into the question content and the media
   * row is linked when the question is saved. */
  upload(file: File) {
    const data = new FormData();
    data.append('file', file);
    return apiClient.post<QuestionMediaUpload>(
      '/question-media/upload/', data, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
  },
  delete(id: number) {
    return apiClient.delete(`/question-media/${id}/`);
  },
};

export const answerKeysApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ObjectiveAnswerKey>>('/answer-keys/', { params });
  },
  get(id: number) {
    return apiClient.get<ObjectiveAnswerKey>(`/answer-keys/${id}/`);
  },
  create(data: Partial<ObjectiveAnswerKey>) {
    return apiClient.post<ObjectiveAnswerKey>('/answer-keys/', data);
  },
  update(id: number, data: Partial<ObjectiveAnswerKey>) {
    return apiClient.patch<ObjectiveAnswerKey>(`/answer-keys/${id}/`, data);
  },
  reveal(id: number) {
    return apiClient.get<ObjectiveAnswerKey>(`/answer-keys/${id}/reveal/`);
  },
};

// ── TG-3.2: Assessment Delivery ──────────────────────────────────────────

export const assessmentsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Assessment>>('/assessments/', { params });
  },
  get(id: number) {
    return apiClient.get<Assessment>(`/assessments/${id}/`);
  },
  create(data: Partial<Assessment>) {
    return apiClient.post<Assessment>('/assessments/', data);
  },
  update(id: number, data: Partial<Assessment>) {
    return apiClient.patch<Assessment>(`/assessments/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/assessments/${id}/`);
  },
  publish(id: number) {
    return apiClient.post<{ status: string }>(`/assessments/${id}/publish/`);
  },
  close(id: number) {
    return apiClient.post<{ status: string }>(`/assessments/${id}/close/`);
  },
  preview(id: number) {
    return apiClient.get<Assessment>(`/assessments/${id}/preview/`);
  },
  /** POST starts a flagged staff preview attempt (excluded from reports). */
  previewAttempt(id: number) {
    return apiClient.post<AssessmentAttempt>(`/assessments/${id}/preview/`);
  },
  regrade(id: number) {
    return apiClient.post<{
      attempts: number;
      results: Array<{
        attempt: number;
        total_score: string | null;
        percentage: string | null;
      }>;
    }>(`/assessments/${id}/regrade/`);
  },
  // Question analysis lives in api/questionAnalysis.ts
  // (questionAnalysisApi, used by QuestionAnalysisPanel); the duplicate
  // method here only fed the removed TestResults summary.
  /** P1 (E18): post/release grades — reveals identities to staff with
   * the release permission after blind/parallel grading. */
  releaseGrades(id: number) {
    return apiClient.post<{
      assessment: number;
      anonymous_grading: string;
      grades_released_at: string | null;
    }>(`/assessments/${id}/release-grades/`);
  },
  /** P1 (E20): assign the two distinct parallel graders (one attempt,
   * or every submitted attempt when attempt_id is omitted). */
  assignGraders(
    id: number,
    data: {
      primary_grader_id: number;
      secondary_grader_id: number;
      attempt_id?: number;
    },
  ) {
    return apiClient.post<{
      assessment: number;
      assignments: GraderAssignment[];
    }>(`/assessments/${id}/assign-graders/`, data);
  },
  graderAssignments(id: number) {
    return apiClient.get<{
      assessment: number;
      assignments: GraderAssignment[];
    }>(`/assessments/${id}/grader-assignments/`);
  },
  manualGradingQueue(id: number) {
    return apiClient.get<{
      assessment: number;
      anonymous_grading: string;
      grades_released_at: string | null;
      queue: ManualGradingQueueRow[];
    }>(`/assessments/${id}/manual-grading-queue/`);
  },
};

export const sectionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AssessmentSection>>('/assessment-sections/', { params });
  },
  get(id: number) {
    return apiClient.get<AssessmentSection>(`/assessment-sections/${id}/`);
  },
  create(data: Partial<AssessmentSection>) {
    return apiClient.post<AssessmentSection>('/assessment-sections/', data);
  },
  update(id: number, data: Partial<AssessmentSection>) {
    return apiClient.patch<AssessmentSection>(`/assessment-sections/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/assessment-sections/${id}/`);
  },
  addQuestion(id: number, data: { question_version_id: number; order?: number; override_points?: string }) {
    return apiClient.post<unknown>(`/assessment-sections/${id}/add_question/`, data);
  },
  removeQuestion(id: number, data: { section_question_id: number }) {
    return apiClient.post<{ deleted: boolean }>(`/assessment-sections/${id}/remove_question/`, data);
  },
  pages(id: number) {
    return apiClient.get<{
      section: number;
      page_breaks: number;
      pages: Array<Array<{ id: number; stem: string; question_type: string; points: string }>>;
    }>(`/assessment-sections/${id}/pages/`);
  },
};

// NOTE (13a cleanup): accommodations live in api/accommodations.ts
// (accommodationsApi there is the full, imported one); the thinner
// duplicate that used to sit here had no importers and was removed.

export const attemptsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AssessmentAttempt>>('/attempts/', { params });
  },
  get(id: number) {
    return apiClient.get<AssessmentAttempt>(`/attempts/${id}/`);
  },
  start(data: { assessment_id: number; access_code?: string }) {
    return apiClient.post<AssessmentAttempt>('/attempts/start/', data);
  },
  submit(id: number, data: { idempotency_key: string }) {
    return apiClient.post<AttemptWithGrading>(`/attempts/${id}/submit/`, data);
  },
  layout(id: number) {
    return apiClient.get<AttemptLayout>(`/attempts/${id}/layout/`);
  },
  pageSave(
    id: number,
    page: number,
    data: {
      idempotency_key: string;
      answers: Array<{
        slot_number: number;
        answer_data: Record<string, unknown>;
        action?: 'save' | 'flag' | 'submit';
      }>;
    },
  ) {
    return apiClient.post<{ status: string; page: number }>(
      `/attempts/${id}/page/${page}/save/`,
      data,
    );
  },
  review(id: number) {
    return apiClient.get<AttemptReview>(`/attempts/${id}/review/`);
  },
  manualGrade(
    id: number,
    data: { slot_number: number; fraction: string; comment?: string },
  ) {
    return apiClient.post<{
      step: { sequence_number: number; state: string; fraction: string | null };
      attempt: AssessmentAttempt;
    }>(`/attempts/${id}/manual-grade/`, data);
  },
  regrade(id: number) {
    return apiClient.post<AttemptWithGrading>(`/attempts/${id}/regrade/`);
  },
  recordActivity(id: number) {
    return apiClient.post<{ last_activity_at: string; remaining_seconds: number }>(`/attempts/${id}/record_activity/`);
  },
  autosave(id: number, data: { idempotency_key: string; answers: Array<{
    question_version_id: number;
    answer_data: unknown;
    status?: string;
    section_order?: number;
    question_order?: number;
    time_spent_seconds?: number;
  }> }) {
    return apiClient.post<{ status: string; idempotency_key: string; answers_saved: Record<string, number> }>(
      `/attempts/${id}/autosave/`, data,
    );
  },
};

export const answersApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AttemptAnswer>>('/answers/', { params });
  },
  get(id: number) {
    return apiClient.get<AttemptAnswer>(`/answers/${id}/`);
  },
  update(id: number, data: Partial<AttemptAnswer>) {
    return apiClient.patch<AttemptAnswer>(`/answers/${id}/`, data);
  },
};

export const receiptsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<SubmissionReceipt>>('/receipts/', { params });
  },
  get(id: number) {
    return apiClient.get<SubmissionReceipt>(`/receipts/${id}/`);
  },
};

// ── TG-3.3: Scoring & Marking ─────────────────────────────────────────

export const rubricsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Rubric>>('/rubrics/', { params });
  },
  get(id: number) {
    return apiClient.get<Rubric>(`/rubrics/${id}/`);
  },
  create(data: Partial<Rubric>) {
    return apiClient.post<Rubric>('/rubrics/', data);
  },
  update(id: number, data: Partial<Rubric>) {
    return apiClient.patch<Rubric>(`/rubrics/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/rubrics/${id}/`);
  },
  addCriterion(id: number, data: Partial<RubricCriterion>) {
    return apiClient.post<RubricCriterion>(`/rubrics/${id}/add_criterion/`, data);
  },
};

export const criteriaApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<RubricCriterion>>('/criteria/', { params });
  },
  get(id: number) {
    return apiClient.get<RubricCriterion>(`/criteria/${id}/`);
  },
  update(id: number, data: Partial<RubricCriterion>) {
    return apiClient.patch<RubricCriterion>(`/criteria/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/criteria/${id}/`);
  },
};

export const manualMarkingsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ManualMarking>>('/manual-markings/', { params });
  },
  get(id: number) {
    return apiClient.get<ManualMarking>(`/manual-markings/${id}/`);
  },
  create(data: Partial<ManualMarking>) {
    return apiClient.post<ManualMarking>('/manual-markings/', data);
  },
  update(id: number, data: Partial<ManualMarking>) {
    return apiClient.patch<ManualMarking>(`/manual-markings/${id}/`, data);
  },
  /** P1 (E20): discrepant parallel pairs awaiting a moderator. */
  moderationQueue(assessmentId?: number) {
    return apiClient.get<ModerationQueueRow[]>(
      '/manual-markings/moderation-queue/',
      {
        params: assessmentId
          ? { assessment_id: String(assessmentId) }
          : undefined,
      },
    );
  },
  /** P1 (E20): moderator sets the final score for a discrepant pair. */
  moderate(id: number, data: { final_score: string; reason?: string }) {
    return apiClient.post<ManualMarking & { reconciliation: Reconciliation }>(
      `/manual-markings/${id}/moderate/`,
      data,
    );
  },
};

export const markingQueuesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ManualMarkingQueue>>('/marking-queues/', { params });
  },
  get(id: number) {
    return apiClient.get<ManualMarkingQueue>(`/marking-queues/${id}/`);
  },
  assignMarker(id: number, data: { marker_id: number }) {
    return apiClient.post<ManualMarkingQueue>(`/marking-queues/${id}/assign_marker/`, data);
  },
};

export const gradeAppealsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<GradeAppeal>>('/grade-appeals/', { params });
  },
  get(id: number) {
    return apiClient.get<GradeAppeal>(`/grade-appeals/${id}/`);
  },
  create(data: Pick<GradeAppeal, 'attempt' | 'reason'>) {
    return apiClient.post<GradeAppeal>('/grade-appeals/', data);
  },
  review(id: number, data: { action: 'uphold' | 'deny'; review_notes?: string; revised_score?: string }) {
    return apiClient.post<GradeAppeal>(`/grade-appeals/${id}/review/`, data);
  },
  withdraw(id: number) {
    return apiClient.post<GradeAppeal>(`/grade-appeals/${id}/withdraw/`);
  },
};

// ── Assessment exceptions (row #61) ───────────────────────────────────

export interface AssessmentException {
  id: number;
  assessment: number;
  student: number;
  student_name: string;
  extra_attempts: number;
  show_results_at: string | null;
  hide_results_at: string | null;
  reason: string;
  granted_by: number | null;
  created_at: string;
  updated_at: string;
}

export const assessmentExceptionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AssessmentException>>(
      '/assessment-exceptions/',
      { params },
    );
  },
  create(data: {
    assessment: number;
    student: number;
    extra_attempts?: number;
    show_results_at?: string | null;
    hide_results_at?: string | null;
    reason?: string;
  }) {
    return apiClient.post<AssessmentException>('/assessment-exceptions/', data);
  },
  update(id: number, data: Partial<AssessmentException>) {
    return apiClient.patch<AssessmentException>(
      `/assessment-exceptions/${id}/`,
      data,
    );
  },
  remove(id: number) {
    return apiClient.delete(`/assessment-exceptions/${id}/`);
  },
};

// ── P0b: test structure (slots + random pools) ────────────────────────────

export const assessmentSlotsApi = {
  list(assessmentId: number) {
    return apiClient.get<PaginatedResponse<AssessmentSlot>>(
      '/assessment-slots/',
      { params: { assessment_id: String(assessmentId), page_size: '200' } },
    );
  },
  create(data: Partial<AssessmentSlot>) {
    return apiClient.post<AssessmentSlot>('/assessment-slots/', data);
  },
  update(id: number, data: Partial<AssessmentSlot>) {
    return apiClient.patch<AssessmentSlot>(`/assessment-slots/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/assessment-slots/${id}/`);
  },
};

export const questionSetReferencesApi = {
  list() {
    return apiClient.get<PaginatedResponse<QuestionSetReference>>(
      '/question-set-references/',
      { params: { page_size: '200' } },
    );
  },
  create(data: Partial<QuestionSetReference>) {
    return apiClient.post<QuestionSetReference>(
      '/question-set-references/',
      data,
    );
  },
  update(id: number, data: Partial<QuestionSetReference>) {
    return apiClient.patch<QuestionSetReference>(
      `/question-set-references/${id}/`,
      data,
    );
  },
  delete(id: number) {
    return apiClient.delete(`/question-set-references/${id}/`);
  },
  preview(id: number) {
    return apiClient.get<SetReferencePreview>(
      `/question-set-references/${id}/preview/`,
    );
  },
};

// ── P1: anonymous / parallel grading payloads ─────────────────────────

export interface GraderAssignment {
  attempt: number;
  student_name: string;
  grader: number;
  grader_name: string;
  role: 'primary' | 'secondary';
}

export interface ManualGradingQueueRow {
  attempt: number;
  student: number | null;
  student_name: string;
  anonymous: boolean;
  attempt_number: number;
  status: string;
  submitted_at: string | null;
  manual_questions: number;
  marks_recorded: number;
  awaiting_second: number;
  moderation_required: number;
  assigned_graders: Array<{
    grader: number;
    grader_name: string;
    role: 'primary' | 'secondary';
  }>;
}

export interface Reconciliation {
  reconciliation_status:
    | 'not_applicable'
    | 'awaiting_second'
    | 'reconciled_average'
    | 'moderation_required'
    | 'moderated';
  final_score: string | null;
  discrepancy_flagged: boolean;
}

export interface ModerationQueueRow {
  id: number;
  attempt_answer: number;
  attempt: number;
  assessment: number;
  marker: number | null;
  marker_name: string;
  student: number | null;
  student_name: string;
  anonymous: boolean;
  score: string | null;
  max_score: string;
  is_secondary: boolean;
  discrepancy_flagged: boolean;
  reconciliation_status: string;
  final_score: string | null;
}

/** Per-question parallel-grading state inside the review payload. */
export interface ParallelMarkingInfo {
  markings: Array<{
    id: number;
    marker: number | null;
    marker_name: string | null;
    score: string | null;
    max_score: string;
    is_secondary: boolean;
    discrepancy_flagged: boolean;
  }>;
  reconciliation_status: Reconciliation['reconciliation_status'];
  final_score: string | null;
  discrepancy_flagged: boolean;
  tolerance_pct: string;
  assigned_graders: Array<{
    grader: number;
    grader_name: string;
    role: 'primary' | 'secondary';
  }>;
}
