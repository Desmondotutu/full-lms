import apiClient from './client';

/**
 * Question analysis (staff): per-question difficulty, discrimination and
 * response distribution over graded attempts.
 *
 * Mirrors GET /api/assessments/{id}/question-analysis/
 * (assessment/services/auto_grader.py `question_analysis`), which
 * requires the `assessment.grade` permission — a learner's call is
 * refused with 403.
 */

export type DifficultyLabel = 'easy' | 'medium' | 'hard';

export type DiscriminationLabel =
  | 'good'
  | 'fair'
  | 'poor'
  | 'not_enough_data';

export type QuestionAnalysisStatus =
  | 'completed'
  | 'not_enough_data'
  | 'no_questions';

/** One option's share of the analysed attempts for a question. */
export interface ResponseDistributionEntry {
  option_id: string;
  text: string;
  count: number;
  /** Share of analysed attempts selecting this option (0–100, 1dp).
   *  Multi-select percentages can sum past 100. */
  pct: number;
  /** From the answer key; null when no key identifies the correct
   *  option. */
  is_correct: boolean | null;
}

export interface QuestionAnalysisRow {
  /** QuestionVersion id (the frozen paper's question id). */
  question_id: number;
  question_type: string;
  /** Question stem as frozen in the attempt snapshot, truncated to
   *  200 characters server-side. There is no separate title. */
  stem: string;
  /** Graded attempts that included this question with a score. */
  attempts: number;
  /** Mean score ratio as a percentage — the p-value × 100. */
  difficulty_pct: number;
  difficulty: DifficultyLabel;
  /** Pearson correlation with total percentage; null with fewer than
   *  four attempts or zero variance. */
  discrimination: number | null;
  discrimination_label: DiscriminationLabel;
  /** Per-option counts for option-based types (mcq_single, mcq_multi,
   *  true_false, flight/simulator/regulatory scenarios); null for
   *  types whose answers do not name options (fill_blank, ordering,
   *  matching, essay, passage_based). */
  response_distribution: ResponseDistributionEntry[] | null;
  /** Analysed attempts that gave no answer to this question. */
  unanswered: number;
}

export interface QuestionAnalysis {
  assessment_id: number;
  /** Attempts with totals — the population every row is computed over. */
  graded_attempts: number;
  questions: QuestionAnalysisRow[];
  status: QuestionAnalysisStatus;
}

export const questionAnalysisApi = {
  get(assessmentId: number) {
    return apiClient.get<QuestionAnalysis>(
      `/assessments/${assessmentId}/question-analysis/`,
    );
  },
};
