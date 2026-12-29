/**
 * Certificate lifecycle API (Phase 3, Sprint 16).
 *
 * A six-stage workflow: course completion → examiner assessment →
 * pass-mark verification → admin approval → generation → student release.
 * There is no PATCH on a run — a stage is entered by *performing* it, so every
 * transition is an action and every refusal is deliberate.
 *
 * Two refusal shapes come out of this module and the distinction matters:
 *
 * - **403** `{code, detail}` — about the *actor*. Nothing they sent will ever
 *   work. An examiner cannot approve; a student cannot release.
 * - **409** `{code, detail, remediation?}` — about the *run*. Send the same
 *   request again after the other side acts, or follow `remediation` (e.g.
 *   `{action: "start_remediation"}`).
 */
import apiClient from './client';

export type Stage =
  | 'course_completion'
  | 'examiner_assessment'
  | 'pass_mark_verification'
  | 'admin_approval'
  | 'certificate_generation'
  | 'student_release';

export type RunState = 'in_progress' | 'blocked' | 'completed' | 'cancelled';

export type Outcome = 'pass' | 'fail' | 'conditional_pass' | 'deferred';

export type TemplateScope = 'course' | 'program' | 'authority' | 'institution';

export interface Remediation {
  action: 'start_remediation' | 'create_template';
  detail: string;
}

/** A refusal from the certificate engine. */
export interface CertificateRefusal {
  code: string;
  detail: string;
  remediation: Remediation | null;
}

/** The certificate block. Absent until the run reaches release. */
export interface IssuedCertificate {
  id: number;
  certificate_number: string;
  verification_code: string;
  /** Absolute — this is what the printed QR encodes. */
  verification_url: string;
  /** The model's display string, e.g. "Internal PKI (X.509)". */
  signature_method: string;
  signing_identity: string;
  signed_at: string | null;
  issued_at: string | null;
  is_revoked: boolean;
  revoked_at: string | null;
  revocation_reason: string | null;
  has_pdf: boolean;
  has_docx: boolean;
}

/** One run, in the single shape the desk and every action agree on. */
export interface CertificateRun {
  id: number;
  enrollment: number;
  student: string;
  student_email: string;
  course: string;
  stage: Stage;
  stage_display: string;
  stage_index: number;
  state: RunState;
  attempt: number;
  pass_threshold: string;
  final_score: string | null;
  /** Empty string, not null — the field is a blank CharField. */
  blocked_reason: string;
  remediation_of: number | null;
  outcome: Outcome | null;
  examiner: string | null;
  created_at: string;
  approved_at: string | null;
  completed_at: string | null;
  /** Only ever present on a released run. */
  certificate?: IssuedCertificate;
  /** A student's own view: "Pending approval" rather than a number. */
  status_label?: string;
}

/** The desk's buckets — exceptions first, like every other board here. */
export interface CertificateDesk {
  counts: Record<string, number>;
  total: number;
  buckets: {
    blocked: CertificateRun[];
    awaiting_examiner: CertificateRun[];
    awaiting_approval: CertificateRun[];
    awaiting_release: CertificateRun[];
    issued: CertificateRun[];
    in_progress: CertificateRun[];
  };
}

export interface CertificateTemplate {
  id: number;
  institution: number;
  course: number | null;
  name: string;
  scope: TemplateScope;
  scope_display: string;
  program: number | null;
  authority: string;
  body_template: string;
  primary_color: string;
  background_color: string;
  font_family: string;
  logo: string | null;
  seal: string | null;
  is_default: boolean;
  is_active: boolean;
}

export interface TemplatePreview {
  template: number;
  enrollment: number;
  fields: Record<string, string>;
  body: string;
}

/** What a stranger with only the QR code learns. */
export interface PublicVerification {
  valid: boolean;
  certificate_number: string;
  holder: string;
  qualification: string;
  issuer: string;
  issued_on: string;
  status: 'valid' | 'revoked';
}

export const certificatesApi = {
  // ── the desk ──────────────────────────────────────────────────────────
  desk: (params: { mine?: boolean } = {}) =>
    apiClient.get<CertificateDesk>('/aviation/certificate-runs/desk/', {
      params: params.mine ? { mine: 1 } : {},
    }),

  /** Opening a run. A 403 unless the caller holds `certificate.request`. */
  request: (data: {
    enrollment: number;
    template?: number | null;
    pass_threshold?: string;
  }) => apiClient.post<CertificateRun>('/aviation/certificate-runs/desk/', data),

  run: (id: number) => apiClient.get<CertificateRun>(`/aviation/certificate-runs/${id}/`),

  // ── the six stages, each one an action ────────────────────────────────
  markDelivered: (id: number, note = '') =>
    apiClient.post<CertificateRun>(`/aviation/certificate-runs/${id}/mark-delivered/`, { note }),

  recordResult: (id: number, data: {
    outcome: Outcome;
    score?: string | number | null;
    notes?: string;
  }) => apiClient.post<CertificateRun>(`/aviation/certificate-runs/${id}/record-result/`, data),

  verify: (id: number) =>
    apiClient.post<CertificateRun>(`/aviation/certificate-runs/${id}/verify/`, {}),

  approve: (id: number, note = '') =>
    apiClient.post<CertificateRun>(`/aviation/certificate-runs/${id}/approve/`, { note }),

  generate: (id: number, useEsignBridge = false) =>
    apiClient.post<CertificateRun>(`/aviation/certificate-runs/${id}/generate/`, {
      use_esign_bridge: useEsignBridge,
    }),

  release: (id: number) =>
    apiClient.post<CertificateRun>(`/aviation/certificate-runs/${id}/release/`, {}),

  /** The way out of a blocked run: a new attempt, keeping the old one. */
  remediate: (id: number) =>
    apiClient.post<CertificateRun>(`/aviation/certificate-runs/${id}/remediate/`, {}),

  // ── the student's own list ────────────────────────────────────────────
  mine: () => apiClient.get<{ runs: CertificateRun[]; certificates: CertificateRun[] }>(
    '/aviation/certificates/mine/',
  ),

  /**
   * The artefact. `as`, not `format` — `format` is DRF's renderer override, and
   * with only JSONRenderer registered an unmatched value is a **404**, which
   * looks exactly like a broken link.
   */
  downloadUrl: (certificateId: number, as: 'pdf' | 'docx' = 'pdf') =>
    `/api/aviation/certificates/${certificateId}/download/?as=${as}`,

  revoke: (id: number, reason: string) =>
    apiClient.post<CertificateRun>(`/aviation/certificates/${id}/revoke/`, { reason }),

  // ── admin: templates ──────────────────────────────────────────────────
  templates: () =>
    apiClient.get<{ count: number; results: CertificateTemplate[] }>(
      '/aviation/certificate-templates/',
    ),

  createTemplate: (data: Partial<CertificateTemplate>) =>
    apiClient.post<CertificateTemplate>('/aviation/certificate-templates/', data),

  updateTemplate: (id: number, data: Partial<CertificateTemplate>) =>
    apiClient.patch<CertificateTemplate>(`/aviation/certificate-templates/${id}/`, data),

  deleteTemplate: (id: number) =>
    apiClient.delete(`/aviation/certificate-templates/${id}/`),

  /** Resolve every `{{placeholder}}` against a real enrollment. Issues nothing. */
  previewTemplate: (id: number, enrollment: number) =>
    apiClient.get<TemplatePreview>(`/aviation/certificate-templates/${id}/preview/`, {
      params: { enrollment },
    }),

  dashboard: () => apiClient.get<Record<string, unknown>>('/aviation/certificate-dashboard/'),
};

/**
 * Pull a refusal out of an axios error.
 *
 * A 400 from DRF's field validation has `detail` as an object of field errors
 * and no `code`; those are a different shape and are ignored here so a caller
 * cannot mistake a validation slip for a policy decision.
 */
export function asCertificateRefusal(error: unknown): CertificateRefusal | null {
  const data = (error as { response?: { data?: Partial<CertificateRefusal> } })?.response?.data;
  if (data && typeof data === 'object' && typeof data.code === 'string') {
    return {
      code: data.code,
      detail: data.detail ?? '',
      remediation: data.remediation ?? null,
    };
  }
  return null;
}

/** True when the refusal is "you may not", so retrying is pointless. */
export function isPermissionRefusal(error: unknown): boolean {
  const status = (error as { response?: { status?: number } })?.response?.status;
  return status === 403;
}

/** The six stages in order, for a progress rail. */
export const STAGE_ORDER: Stage[] = [
  'course_completion',
  'examiner_assessment',
  'pass_mark_verification',
  'admin_approval',
  'certificate_generation',
  'student_release',
];

export const STAGE_LABEL: Record<Stage, string> = {
  course_completion: 'Course completion',
  examiner_assessment: 'Examiner assessment',
  pass_mark_verification: 'Pass mark verification',
  admin_approval: 'Admin approval',
  certificate_generation: 'Certificate generation',
  student_release: 'Student release',
};

export const BUCKET_LABEL: Record<keyof CertificateDesk['buckets'], string> = {
  blocked: 'Blocked — needs remediation',
  awaiting_examiner: 'Awaiting the examiner',
  awaiting_approval: 'Awaiting approval',
  awaiting_release: 'Awaiting release',
  issued: 'Issued',
  in_progress: 'In progress',
};

/**
 * The order the desk reads in: things that are stuck, then work waiting on
 * somebody, then the happy path. Same exceptions-first rule as the other boards.
 */
export const BUCKET_ORDER: (keyof CertificateDesk['buckets'])[] = [
  'blocked',
  'awaiting_examiner',
  'awaiting_approval',
  'awaiting_release',
  'in_progress',
  'issued',
];

export const STATE_STYLE: Record<RunState, string> = {
  blocked: 'bg-red-100 text-red-800',
  in_progress: 'bg-blue-100 text-blue-800',
  completed: 'bg-green-100 text-green-800',
  cancelled: 'bg-neutral-100 text-neutral-500',
};

/**
 * What a desk row should claim about a run's standing.
 *
 * A released run inherits its certificate's standing rather than its own:
 * "completed" is equally true of a certificate that was revoked an hour
 * later, and an operator scanning the Issued bucket has to be able to tell
 * the two apart without opening each one.
 */
export function runStanding(run: CertificateRun): { label: string; style: string } {
  if (run.certificate?.is_revoked) {
    return { label: 'Revoked', style: STATE_STYLE.blocked };
  }
  if (run.certificate) return { label: 'Issued', style: STATE_STYLE.completed };
  return { label: run.state.replace('_', ' '), style: STATE_STYLE[run.state] };
}