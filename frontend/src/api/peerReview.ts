import apiClient from './client';
import type { PaginatedResponse } from './pagination';

export interface PeerReviewSummary {
  review_id: number;
  assessment_id: number;
  assessment_title: string;
  status: 'pending' | 'in_progress' | 'submitted';
  submitted: boolean;
  my_score: string | null;
}

export interface PeerReviewPayload {
  review_id: number;
  status: string;
  /** Assessment title (the only context the reviewer is given). */
  due_context?: string;
  sections: Array<{
    title: string;
    instructions: string;
    questions: Array<Record<string, unknown>>;
  }>;
  answers: Array<{
    question_version_id: number;
    answer_data: Record<string, unknown>;
    status: string;
  }>;
  rubric_id: number | null;
  submitted: boolean;
  my_score: string | null;
  my_comments: string;
}

/** One row of GET /peer-reviews/?assessment=<id> (staff completion list).
 *  `attempt_student_name` is only populated for staff; it is null for
 *  students, who only ever see reviews assigned to them. Decimal score
 *  serialises as a string. */
export interface PeerReviewListItem {
  id: number;
  assessment: number;
  reviewer: number;
  reviewer_name: string;
  reviewee_attempt: number;
  attempt_student_name: string | null;
  rubric: number | null;
  status: 'pending' | 'in_progress' | 'submitted';
  score: string | null;
  rubric_scores: Record<string, number>;
  comments: string;
  submitted_at: string | null;
}

/** One anonymized review of the requester's own attempt
 *  (GET /peer-reviews/received/) — no reviewer identity by design. */
export interface ReceivedPeerReview {
  review_id: number;
  assessment_id: number;
  assessment_title: string;
  attempt_id: number;
  score: string | null;
  rubric_scores: Record<string, number>;
  comments: string;
  submitted_at: string | null;
}

export const peerReviewApi = {
  myReviews() {
    return apiClient.get<PeerReviewSummary[]>('/peer-reviews/my_reviews/');
  },
  /** Staff completion list for one assessment. The backend paginates
   *  (25/page, no page_size override), so callers that need every row
   *  walk `page` until `next` is null; use unpackList() on the result. */
  list(assessmentId: number, page = 1) {
    return apiClient.get<
      PeerReviewListItem[] | PaginatedResponse<PeerReviewListItem>
    >('/peer-reviews/', {
      params: { assessment: String(assessmentId), page: String(page) },
    });
  },
  /** Submitted reviews of my own attempt(s), anonymized. Pass an
   *  assessment id to scope to one assessment. */
  received(assessmentId?: number) {
    return apiClient.get<ReceivedPeerReview[]>('/peer-reviews/received/', {
      params:
        assessmentId === undefined
          ? undefined
          : { assessment: String(assessmentId) },
    });
  },
  payload(reviewId: number) {
    return apiClient.get<PeerReviewPayload>(`/peer-reviews/${reviewId}/payload/`);
  },
  submit(
    reviewId: number,
    data: { score?: string; rubric_scores?: Record<string, number>; comments?: string },
  ) {
    return apiClient.post<{ id: number; status: string }>(
      `/peer-reviews/${reviewId}/submit/`,
      data,
    );
  },
  distribute(assessmentId: number) {
    return apiClient.post<{ created: number; assessment_id: number }>(
      '/peer-reviews/distribute/',
      { assessment_id: assessmentId },
    );
  },
};

export interface CalculationColumn {
  id: number;
  offering: number;
  name: string;
  formula: string;
  is_published: boolean;
}

export const calculationsApi = {
  list(offeringId: number) {
    // The backend paginates this list ({count, next, previous, results});
    // typing it as a bare array made consumers call .map on the envelope
    // and crash the Activity panel. Use unpackList() on the result.
    return apiClient.get<CalculationColumn[] | PaginatedResponse<CalculationColumn>>(
      '/calculation-columns/',
      { params: { offering: String(offeringId) } },
    );
  },
  create(data: { offering: number; name: string; formula: string }) {
    return apiClient.post<CalculationColumn>('/calculation-columns/', data);
  },
  remove(id: number) {
    return apiClient.delete(`/calculation-columns/${id}/`);
  },
  values(id: number) {
    return apiClient.get<{
      column: string;
      rows: Array<{
        enrollment_id: number;
        student_name: string;
        value: number | null;
      }>;
    }>(`/calculation-columns/${id}/values/`);
  },
};

export interface ActivityReport {
  offering_id: number;
  weeks: Array<{
    week: string;
    completions: Record<string, number>;
    submissions: Record<string, number>;
  }>;
}

export const activityApi = {
  course(offeringId: number) {
    return apiClient.get<ActivityReport>('/activity-reports/course/', {
      params: { offering_id: String(offeringId) },
    });
  },
};

export const previewApi = {
  studentPreview(courseId: number) {
    return apiClient.get<{
      course_id: number;
      preview: boolean;
      modules: Array<{
        id: number;
        title: string;
        order: number;
        content_items: Array<{
          id: number;
          title: string;
          content_type: string;
          locked: boolean;
          lock_reason: string;
          progress_status: string;
        }>;
      }>;
    }>('/progress-reports/student-preview/', {
      params: { course_id: String(courseId) },
    });
  },
};
