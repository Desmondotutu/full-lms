/**
 * Choice activity API (Moodle mod/choice): single-question polls.
 *
 * A choice belongs to an offering. Staff create it with options and read the
 * results. Students see active options, answer, and see results only when the
 * choice's results_visibility allows it. The choice payload carries the
 * student's own state (`my_answers`, `can_submit`) so the screen needs one
 * request per offering.
 */
import client from './client';
import type { PaginatedResponse } from './pagination';

export type ResultsVisibility = 'never' | 'after_submit' | 'after_close' | 'always';

export interface ChoiceOption {
  id: number;
  text: string;
  max_answers: number | null;
  sort_order: number;
  is_active: boolean;
}

export interface ChoiceResult {
  option_id: number;
  text: string;
  is_active: boolean;
  max_answers: number | null;
  votes: number;
  percent: number;
}

export interface Choice {
  id: number;
  offering: number;
  title: string;
  intro: string;
  is_published: boolean;
  allow_multiple: boolean;
  allow_update: boolean;
  limit_answers: boolean;
  include_inactive: boolean;
  results_visibility: ResultsVisibility;
  time_open: string | null;
  time_close: string | null;
  completion_submit: boolean;
  section_id: number | null;
  section_title: string | null;
  options: ChoiceOption[];
  my_answers: number[];
  has_submitted: boolean;
  can_submit: boolean;
  is_open: boolean;
  results_visible: boolean;
  results: ChoiceResult[] | null;
  total_answers: number | null;
  can_manage: boolean;
  created_at: string;
  updated_at: string;
}

export interface ChoiceOptionDraft {
  text: string;
  max_answers?: number | null;
  is_active?: boolean;
}

export interface ChoiceDraft {
  offering: number;
  title: string;
  intro?: string;
  is_published?: boolean;
  allow_multiple?: boolean;
  allow_update?: boolean;
  limit_answers?: boolean;
  include_inactive?: boolean;
  results_visibility?: ResultsVisibility;
  time_open?: string | null;
  time_close?: string | null;
  completion_submit?: boolean;
  /** Course section to place the choice in. Omit to keep the default section. */
  section?: number | null;
}

export const choicesApi = {
  list(offeringId: number) {
    return client.get<PaginatedResponse<Choice> | Choice[]>('/choices/', {
      params: { offering_id: String(offeringId) },
    });
  },
  create(data: ChoiceDraft) {
    return client.post<Choice>('/choices/', data);
  },
  update(id: number, data: Partial<ChoiceDraft>) {
    return client.patch<Choice>(`/choices/${id}/`, data);
  },
  remove(id: number) {
    return client.delete(`/choices/${id}/`);
  },
  submit(id: number, optionIds: number[]) {
    return client.post<Choice>(`/choices/${id}/submit/`, {
      options: optionIds,
    });
  },
  createOption(choiceId: number, data: ChoiceOptionDraft & { sort_order?: number }) {
    return client.post<ChoiceOption>('/choice-options/', { choice: choiceId, ...data });
  },
};
