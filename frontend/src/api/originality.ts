/**
 * Originality (similarity) API — P0c.
 *
 * Backend: academic/api/originality_views.py, mounted at /api/originality/.
 *   POST /api/originality/check_submission/  { submission_id, provider? }
 *   POST /api/originality/check_attempt/     { attempt_id, provider? }
 *   GET  /api/originality/?submission=<id>   reports, newest first
 *   GET  /api/originality/?attempt=<id>      reports, newest first
 *
 * Running a check needs the gradebook.edit permission (staff); listing
 * needs gradebook.view and is scoped server-side (staff see their
 * courses' reports, students their own). Exactly one of `attempt` /
 * `assignment_submission` is set on a report. `similarity_score` is a
 * 0–100 percent (Decimal on the backend, so it may arrive as a string).
 * Internal-provider matches name the peer work they matched
 * (`submission_id` + `student_id`, or `attempt_id`), its `similarity`
 * percent, and the longest shared `passage`; external providers may
 * add their own source fields.
 */
import client from './client';
import { unpackList, type PaginatedResponse } from './pagination';

export interface OriginalityMatch {
  /** Peer assignment submission (submission checks). */
  submission_id?: number;
  /** Author of the matched peer submission. */
  student_id?: number;
  /** Peer assessment attempt (attempt checks). */
  attempt_id?: number;
  /** Similarity to this source, 0–100 percent. */
  similarity: number;
  /** Longest verbatim passage shared with this source. */
  passage?: string;
  /** External-provider source label / link, when present. */
  source?: string;
  url?: string;
}

export type OriginalityStatus = 'pending' | 'processing' | 'complete' | 'failed';

export interface OriginalityReport {
  id: number;
  attempt: number | null;
  assignment_submission: number | null;
  provider: string;
  status: OriginalityStatus;
  /** 0–100 percent; null until the check completes. */
  similarity_score: number | string | null;
  matches: OriginalityMatch[];
  report_url: string;
  checked_at: string | null;
  created_at: string;
}

/** Similarity as a number (null when not yet scored). */
export function similarityPercent(
  report: Pick<OriginalityReport, 'similarity_score'> | null | undefined,
): number | null {
  if (!report || report.similarity_score === null) return null;
  const value = Number(report.similarity_score);
  return Number.isFinite(value) ? value : null;
}

export async function checkSubmission(
  submissionId: number,
): Promise<OriginalityReport> {
  const { data } = await client.post<OriginalityReport>(
    '/originality/check_submission/',
    { submission_id: submissionId },
  );
  return data;
}

export async function listForSubmission(
  submissionId: number,
): Promise<OriginalityReport[]> {
  const { data } = await client.get<
    PaginatedResponse<OriginalityReport> | OriginalityReport[]
  >('/originality/', { params: { submission: String(submissionId) } });
  return unpackList(data);
}

export async function checkAttempt(attemptId: number): Promise<OriginalityReport> {
  const { data } = await client.post<OriginalityReport>(
    '/originality/check_attempt/',
    { attempt_id: attemptId },
  );
  return data;
}

export async function listForAttempt(
  attemptId: number,
): Promise<OriginalityReport[]> {
  const { data } = await client.get<
    PaginatedResponse<OriginalityReport> | OriginalityReport[]
  >('/originality/', { params: { attempt: String(attemptId) } });
  return unpackList(data);
}

export const originalityApi = {
  checkSubmission,
  listForSubmission,
  checkAttempt,
  listForAttempt,
};
