/**
 * Submission receipts API.
 *
 * GET /api/receipts/ — students see only their own receipts; staff see all
 * and may filter with ?student=<id>&assignment=<id>. The list may come back
 * paginated ({results: [...]}) or as a plain array; both are handled.
 *
 * The current serializer (assessment SubmissionReceiptSerializer) exposes
 * the attempt-based fields (attempt, receipt_id, submitted_at, summary
 * counts). The extended contract adds kind / assignment / assessment /
 * student. Those are typed optional here so the UI works before and after
 * the backend change; flat *_title / *_name / offering variants are also
 * accepted defensively in case the serializer flattens them.
 */
import client from './client';
import { unpackList, type PaginatedResponse } from './pagination';

export type ReceiptKind = 'assessment' | 'assignment';

export interface ReceiptItemRef {
  id: number;
  title: string;
}

export interface ReceiptStudentRef {
  id: number;
  name: string;
}

export interface Receipt {
  id: number;
  /** Confirmation number shown to the student. */
  receipt_id: string;
  submitted_at: string;
  // Extended contract (optional until the backend ships it).
  kind?: ReceiptKind | string | null;
  assignment?: ReceiptItemRef | number | null;
  assessment?: ReceiptItemRef | number | null;
  student?: ReceiptStudentRef | number | null;
  // Defensive flat variants.
  assignment_title?: string | null;
  assessment_title?: string | null;
  student_name?: string | null;
  student_id?: number | null;
  offering?: number | null;
  offering_id?: number | null;
  // Current serializer fields.
  attempt?: number | null;
  sections_completed?: number;
  total_questions?: number;
  questions_answered?: number;
  questions_flagged?: number;
  time_spent_total_seconds?: number;
  email_sent?: boolean;
  email_sent_at?: string | null;
}

export interface ListReceiptsParams {
  student?: number;
  assignment?: number;
}

export async function listReceipts(params?: ListReceiptsParams): Promise<Receipt[]> {
  const query: Record<string, string> = {};
  if (params?.student != null) query.student = String(params.student);
  if (params?.assignment != null) query.assignment = String(params.assignment);
  const { data } = await client.get<PaginatedResponse<Receipt> | Receipt[]>('/receipts/', {
    params: query,
  });
  return unpackList(data);
}

export function receiptPdfUrl(id: number): string {
  return `/api/receipts/${id}/pdf/`;
}

export const receiptsApi = {
  list: listReceipts,
  pdfUrl: receiptPdfUrl,
};
