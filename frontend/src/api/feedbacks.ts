/**
 * Feedback activity API (Moodle mod/feedback): surveys and questionnaires.
 *
 * A feedback belongs to an offering and holds ordered questions with options
 * for choice types. Staff create it, read aggregated results and see names
 * only when the feedback is not anonymous. Students see the questions, submit
 * once (or more when multiple_submissions is on), and never see results.
 */
import client from './client';
import type { PaginatedResponse } from './pagination';

export type FeedbackQuestionType =
  | 'text'
  | 'textarea'
  | 'numeric'
  | 'multichoice'
  | 'checkbox'
  | 'dropdown'
  | 'yesno'
  | 'likert';

export interface FeedbackOption {
  id: number;
  text: string;
  sort_order: number;
}

export interface FeedbackQuestion {
  id: number;
  text: string;
  question_type: FeedbackQuestionType;
  required: boolean;
  sort_order: number;
  likert_points: number;
  likert_min_label: string;
  likert_max_label: string;
  options: FeedbackOption[];
}

export interface FeedbackResultRow {
  option_id: number | string;
  text: string;
  count: number;
  percent: number;
}

export interface FeedbackResultQuestion {
  id: number;
  text: string;
  question_type: FeedbackQuestionType;
  required: boolean;
  response_count: number;
  options?: FeedbackResultRow[];
  average?: number | null;
  min?: number | null;
  max?: number | null;
  answers?: { value: string; student_name: string | null }[];
  likert?: {
    points: number;
    min_label: string;
    max_label: string;
    mean: number | null;
    distribution: { point: number; count: number; percent: number }[];
  };
}

export interface FeedbackResults {
  feedback: number;
  total_responses: number;
  anonymous: boolean;
  questions: FeedbackResultQuestion[];
}

export interface Feedback {
  id: number;
  offering: number;
  title: string;
  intro: string;
  is_published: boolean;
  anonymous: boolean;
  multiple_submissions: boolean;
  time_open: string | null;
  time_close: string | null;
  completion_submit: boolean;
  section_id: number | null;
  section_title: string | null;
  questions: FeedbackQuestion[];
  has_submitted: boolean;
  submitted_count: number;
  can_submit: boolean;
  is_open: boolean;
  results: FeedbackResults | null;
  total_responses: number | null;
  can_manage: boolean;
  created_at: string;
  updated_at: string;
}

export interface FeedbackDraft {
  offering: number;
  title: string;
  intro?: string;
  is_published?: boolean;
  anonymous?: boolean;
  multiple_submissions?: boolean;
  time_open?: string | null;
  time_close?: string | null;
  completion_submit?: boolean;
  section?: number | null;
}

export interface FeedbackQuestionDraft {
  text: string;
  question_type?: FeedbackQuestionType;
  required?: boolean;
  sort_order?: number;
  likert_points?: number;
  likert_min_label?: string;
  likert_max_label?: string;
}

export interface FeedbackAnswerDraft {
  question: number;
  text?: string;
  number?: string;
  option?: number;
  options?: number[];
}

export const feedbacksApi = {
  list(offeringId: number) {
    return client.get<PaginatedResponse<Feedback> | Feedback[]>('/feedbacks/', {
      params: { offering_id: String(offeringId) },
    });
  },
  create(data: FeedbackDraft) {
    return client.post<Feedback>('/feedbacks/', data);
  },
  update(id: number, data: Partial<FeedbackDraft>) {
    return client.patch<Feedback>(`/feedbacks/${id}/`, data);
  },
  remove(id: number) {
    return client.delete(`/feedbacks/${id}/`);
  },
  submit(id: number, answers: FeedbackAnswerDraft[]) {
    return client.post<Feedback>(`/feedbacks/${id}/submit/`, { answers });
  },
  results(id: number) {
    return client.get<FeedbackResults>(`/feedbacks/${id}/results/`);
  },
  createQuestion(feedbackId: number, data: FeedbackQuestionDraft) {
    return client.post<FeedbackQuestion>('/feedback-questions/', {
      feedback: feedbackId,
      ...data,
    });
  },
  removeQuestion(questionId: number) {
    return client.delete(`/feedback-questions/${questionId}/`);
  },
  createOption(questionId: number, data: { text: string; sort_order?: number }) {
    return client.post<FeedbackOption>('/feedback-options/', {
      question: questionId,
      ...data,
    });
  },
};
