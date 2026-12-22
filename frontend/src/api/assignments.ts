/**
 * Assignment activity API (Moodle mod/assign).
 *
 * An assignment belongs to an offering. Staff create/edit/publish it and
 * grade submissions (see AssignmentGrading); students submit text and/or
 * files and read back their latest submission and released grade.
 *
 * Field names follow the live viewset/serializer
 * (academic/api/activity_type_views.py + activity_type_serializers.py):
 * `intro` (not description), submit takes multipart `text_content` plus
 * file part(s) named `file`, and `my-submission` / `my-grade` answer 404
 * when there is nothing yet. `rubric` and the submit `receipt` are part of
 * the P0a contract being added in parallel, so both are optional here and
 * the submit response is normalised across the bare-submission shape the
 * current backend returns and the `{ submission, receipt }` wrapper.
 */
import client from './client';
import type { PaginatedResponse } from './pagination';

export interface AssignmentRubricRef {
  id: number;
  title: string;
}

export interface Assignment {
  id: number;
  offering: number;
  title: string;
  intro: string;
  is_published: boolean;
  open_at: string | null;
  due_at: string | null;
  cutoff_at: string | null;
  grading_due_at: string | null;
  /** Decimal fields serialise as strings. */
  max_grade: string;
  pass_grade: string;
  max_attempts: number;
  blind_marking: boolean;
  originality_check_enabled?: boolean;
  class_conversations_enabled?: boolean;
  submission_drafts_allowed?: boolean;
  allow_reopen?: boolean;
  submission_statement_enabled?: boolean;
  statement_text?: string;
  group_submission?: boolean;
  /** P0a: attached rubric, once the backend exposes it. */
  rubric?: AssignmentRubricRef | null;
  rubrics?: AssignmentRubricRef[];
  rubric_id?: number | null;
  created_by?: number | null;
  created_at: string;
  updated_at: string;
}

export interface AssignmentDraft {
  offering: number;
  title: string;
  intro?: string;
  is_published?: boolean;
  due_at?: string | null;
  cutoff_at?: string | null;
  max_grade?: string | number;
  pass_grade?: string | number;
  max_attempts?: number;
  blind_marking?: boolean;
  originality_check_enabled?: boolean;
  class_conversations_enabled?: boolean;
  rubric?: number | null;
}

export interface AssignmentFileRef {
  id: number;
  kind: string;
  filename: string;
  content_type: string;
  size: number;
  download_url: string;
  created_at: string;
}

export type SubmissionStatus = 'new' | 'draft' | 'submitted' | 'reopened';

export interface AssignmentSubmission {
  id: number;
  assignment: number;
  student: number | null;
  student_name: string | null;
  group: number | null;
  anonymous_id: string | null;
  attempt_number: number;
  status: SubmissionStatus;
  is_latest: boolean;
  text_content: string;
  files: unknown[];
  attachments: AssignmentFileRef[];
  submitted_at: string | null;
  is_late: boolean;
  /** P0a confirmation receipt, once issued. */
  receipt?: SubmissionReceipt | null;
  awaiting_members?: number;
  reopened_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface SubmissionReceipt {
  id: number;
  receipt_id: string;
  submitted_at: string;
}

/** Normalised submit result, whichever shape the backend answered with. */
export interface SubmitResult {
  submission: AssignmentSubmission;
  receipt: SubmissionReceipt | null;
}

type RawSubmitResponse =
  | (AssignmentSubmission & { receipt?: SubmissionReceipt | null })
  | { submission: AssignmentSubmission; receipt?: SubmissionReceipt | null };

export interface AssignmentGrade {
  id: number;
  assignment: number;
  submission: number;
  student: number | null;
  student_name: string | null;
  grader: number | null;
  grader_name: string | null;
  raw_grade: string | null;
  penalty_pct: string;
  final_grade: string | null;
  feedback_comment: string;
  feedback_attachments: AssignmentFileRef[];
  workflow_state: string;
  marked_at: string | null;
  released_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SubmitPayload {
  text: string;
  files: File[];
  statementAck?: boolean;
}

export const assignmentsApi = {
  list(offeringId: number) {
    // The viewset accepts `offering_id` (and `offering`); match feedbacks.ts.
    return client.get<PaginatedResponse<Assignment> | Assignment[]>('/assignments/', {
      params: { offering_id: String(offeringId) },
    });
  },
  create(data: AssignmentDraft) {
    return client.post<Assignment>('/assignments/', data);
  },
  update(id: number, data: Partial<AssignmentDraft>) {
    return client.patch<Assignment>(`/assignments/${id}/`, data);
  },
  remove(id: number) {
    return client.delete(`/assignments/${id}/`);
  },
  async submit(id: number, payload: SubmitPayload): Promise<SubmitResult> {
    // The submit endpoint takes a single `file` part
    // (request.FILES.get("file")) and uploads are refused once submitted,
    // so extra files go on the draft first: save-draft with the text and
    // first file, one attachment upload per remaining file, then submit.
    // Never use a `files` field — that is the submission's JSON file list.
    if (payload.files.length > 1) {
      const draftForm = new FormData();
      draftForm.append('text_content', payload.text);
      draftForm.append('file', payload.files[0]);
      const draft = (
        await client.post<AssignmentSubmission>(
          `/assignments/${id}/save-draft/`,
          draftForm,
        )
      ).data;
      for (const file of payload.files.slice(1)) {
        const attachmentForm = new FormData();
        attachmentForm.append('file', file);
        await client.post(
          `/assignment-submissions/${draft.id}/attachments/`,
          attachmentForm,
        );
      }
    }
    const form = new FormData();
    // Live field name is `text_content`; `text` rides along for the P0a
    // contract wording and is ignored by the current viewset.
    form.append('text_content', payload.text);
    form.append('text', payload.text);
    if (payload.files.length === 1) {
      form.append('file', payload.files[0]);
    }
    // Only send when true: the viewset does bool(request.data.get(...)),
    // and bool("false") is True in Python.
    if (payload.statementAck) {
      form.append('statement_ack', 'true');
    }
    const { data } = await client.post<RawSubmitResponse>(
      `/assignments/${id}/submit/`,
      form,
    );
    if ('submission' in data) {
      return { submission: data.submission, receipt: data.receipt ?? null };
    }
    const { receipt, ...submission } = data;
    return { submission, receipt: receipt ?? null };
  },
  /** 404 when the student has not submitted yet — callers map that to null. */
  mySubmission(id: number) {
    return client.get<AssignmentSubmission>(`/assignments/${id}/my-submission/`);
  },
  /**
   * Every attempt by the signed-in student, newest first. `my-submission`
   * only returns the latest, so attempt history reads the read-only
   * submission list, which the backend already scopes to the student.
   */
  mySubmissions(id: number) {
    return client.get<
      PaginatedResponse<AssignmentSubmission> | AssignmentSubmission[]
    >('/assignment-submissions/', {
      params: { assignment_id: String(id) },
    });
  },
  /** 404 when no grade has been released yet — callers map that to null. */
  myGrade(id: number) {
    return client.get<AssignmentGrade>(`/assignments/${id}/my-grade/`);
  },
};
