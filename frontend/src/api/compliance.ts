/**
 * QMS/SMS, licensing & Part-IS compliance API (Phase 2, Sprint 11).
 *
 * Workflow refusals are DATA: a corrective action that cannot legally move
 * answers **409** with `{code, detail}` (codes: illegal_transition,
 * evidence_required, segregation_of_duties, action_required, actions_open,
 * findings_open), so the UI can explain instead of erroring.
 */
import apiClient from './client';
import type { PaginatedResponse } from './pagination';
import type { SchedulePerson } from './scheduling';

// Re-exported so pages that need a roster for the currency picker do not
// have to import two api modules for one dropdown.
export type { SchedulePerson };

export type CorrectiveActionStatus =
  | 'open' | 'in_progress' | 'evidence_submitted' | 'verified' | 'closed' | 'cancelled';
export type FindingSeverity = 'major' | 'minor' | 'observation';
export type CredentialState =
  | 'expired' | 'expiring' | 'current' | 'revoked' | 'not_yet_valid';
export type RiskBand = 'low' | 'medium' | 'high' | 'critical';

export interface ComplianceAudit {
  id: number;
  institution: number;
  reference: string;
  title: string;
  tier: 'tier1' | 'tier2';
  standard: string;
  status: 'planned' | 'in_progress' | 'closed' | 'cancelled';
  scheduled_for: string | null;
  conducted_on: string | null;
  conducted_by: number | null;
  summary: string;
  findings_count: number;
  open_findings_count: number;
  can_close: boolean;
}

export interface AuditReport {
  audit_id: number;
  reference: string;
  title: string;
  tier: string;
  standard: string;
  status: string;
  conducted_on: string | null;
  findings_total: number;
  findings_open: number;
  findings_by_severity: Record<string, number>;
  actions_total: number;
  actions_by_status: Record<string, number>;
  actions_overdue: number[];
  can_close: boolean;
}

export interface ComplianceFinding {
  id: number;
  audit: number;
  audit_reference: string;
  code: string;
  title: string;
  description: string;
  severity: FindingSeverity;
  category: string;
  due_on: string | null;
  status: 'open' | 'actioned' | 'closed';
  actions_count: number;
  live_actions: number;
}

export interface EvidenceEntry {
  note: string;
  recorded_by?: string | null;
  recorded_at?: string;
}

export interface CorrectiveAction {
  id: number;
  finding: number;
  finding_code: string;
  finding_title: string;
  owner: number | null;
  owner_name: string;
  title: string;
  description: string;
  due_on: string;
  status: CorrectiveActionStatus;
  evidence: EvidenceEntry[];
  evidence_count: number;
  verification_notes: string;
  verified_by: number | null;
  verified_at: string | null;
  closed_at: string | null;
  closed_by: number | null;
  is_overdue: boolean;
  allowed_transitions: CorrectiveActionStatus[];
}

export interface SafetyRisk {
  id: number;
  reference: string;
  hazard: string;
  description: string;
  area: string;
  initial_likelihood: number;
  initial_severity: number;
  residual_likelihood: number | null;
  residual_severity: number | null;
  controls: string;
  owner: number | null;
  owner_name: string;
  status: 'open' | 'mitigated' | 'accepted' | 'closed';
  identified_on: string;
  review_due: string | null;
  initial_risk: number;
  residual_risk: number;
  risk_band: RiskBand;
  residual_band: RiskBand;
  review_overdue: boolean;
}

export interface RiskSummary {
  total: number;
  by_band: Record<string, number>;
  unowned: number;
  review_overdue: number[];
}

export interface Credential {
  id: number;
  pilot: number;
  pilot_name: string;
  pilot_email: string;
  issued_on: string;
  expires_on: string | null;
  authority: string;
  reference: string;
  notes: string;
  revoked: boolean;
  days_until_expiry: number | null;
  expiry_state: CredentialState;
}

export interface CurrencyItem {
  kind: 'licence' | 'medical' | 'rating' | 'proficiency_check';
  label: string;
  id: number | null;
  reference: string;
  expires_on: string | null;
  days_until_expiry: number | null;
  state: CredentialState;
  authority: string;
  detail: string;
}

export interface CurrencyReport {
  user_id: number;
  user?: string;
  name: string;
  horizon_days: number;
  items: CurrencyItem[];
  counts: Record<string, number>;
  expired: number;
  expiring: number;
  blockers: CurrencyItem[];
  can_fly: boolean;
  next_expiry: CurrencyItem | null;
}

export interface ComplianceRequirement {
  id: number;
  code: string;
  title: string;
  description: string;
  authority: string;
  category: string;
  mandatory: boolean;
  evidence_count: number;
  coverage_state: 'met' | 'partial' | 'gap';
}

export interface ComplianceCoverage {
  authority: string | null;
  total: number;
  met: number;
  partial: number;
  gap: number;
  mandatory_gaps: number;
  coverage_percent: number;
  gaps: { code: string; title: string; category: string; authority: string; mandatory: boolean }[];
}

export type QmsRefusalCode =
  | 'illegal_transition' | 'evidence_required' | 'segregation_of_duties'
  | 'action_required' | 'actions_open' | 'findings_open' | 'title_required';

export interface QmsRefusal {
  code: QmsRefusalCode;
  detail: string;
}

export const complianceApi = {
  audits: {
    list: () => apiClient.get<PaginatedResponse<ComplianceAudit>>('/aviation/compliance-audits/'),
    create: (data: Partial<ComplianceAudit>) =>
      apiClient.post<ComplianceAudit>('/aviation/compliance-audits/', data),
    report: (id: number) => apiClient.get<AuditReport>(`/aviation/compliance-audits/${id}/report/`),
    close: (id: number) => apiClient.post<ComplianceAudit>(`/aviation/compliance-audits/${id}/close/`),
    findings: (id: number) =>
      apiClient.get<ComplianceFinding[]>(`/aviation/compliance-audits/${id}/findings/`),
  },
  findings: {
    list: () => apiClient.get<PaginatedResponse<ComplianceFinding>>('/aviation/compliance-findings/'),
    create: (data: Partial<ComplianceFinding>) =>
      apiClient.post<ComplianceFinding>('/aviation/compliance-findings/', data),
    close: (id: number) => apiClient.post<ComplianceFinding>(`/aviation/compliance-findings/${id}/close/`),
    actions: (id: number) =>
      apiClient.get<CorrectiveAction[]>(`/aviation/compliance-findings/${id}/actions/`),
    raiseAction: (id: number, data: { title: string; owner?: number | null; description?: string; due_on?: string }) =>
      apiClient.post<CorrectiveAction>(`/aviation/compliance-findings/${id}/actions/`, data),
  },
  actions: {
    list: (params?: Record<string, string>) =>
      apiClient.get<PaginatedResponse<CorrectiveAction>>('/aviation/corrective-actions/', { params }),
    transition: (id: number, body: {
      to_status: CorrectiveActionStatus; evidence?: string; verification_notes?: string; notes?: string;
    }) => apiClient.post<CorrectiveAction>(`/aviation/corrective-actions/${id}/transition/`, body),
  },
  risks: {
    list: () => apiClient.get<PaginatedResponse<SafetyRisk>>('/aviation/safety-risks/'),
    create: (data: Partial<SafetyRisk>) => apiClient.post<SafetyRisk>('/aviation/safety-risks/', data),
    mitigate: (id: number) => apiClient.post<SafetyRisk>(`/aviation/safety-risks/${id}/mitigate/`),
    accept: (id: number) => apiClient.post<SafetyRisk>(`/aviation/safety-risks/${id}/accept/`),
    close: (id: number) => apiClient.post<SafetyRisk>(`/aviation/safety-risks/${id}/close/`),
    summary: () => apiClient.get<RiskSummary>('/aviation/safety-risks/summary/'),
  },
  currency: {
    report: (params: { user?: string; horizon_days?: string }) =>
      apiClient.get<CurrencyReport>('/aviation/currency/', { params }),
    alerts: (body: { horizon_days?: number; dry_run?: boolean }) =>
      apiClient.post<{ pilots: number; alerts: number; horizon_days: number; dry_run: boolean }>(
        '/aviation/currency/alerts/', body),
  },
  licences: {
    list: (params?: Record<string, string>) =>
      apiClient.get<PaginatedResponse<Credential>>('/aviation/pilot-licences/', { params }),
    create: (data: Record<string, unknown>) =>
      apiClient.post<Credential>('/aviation/pilot-licences/', data),
  },
  medicals: {
    list: (params?: Record<string, string>) =>
      apiClient.get<PaginatedResponse<Credential>>('/aviation/medical-certificates/', { params }),
    create: (data: Record<string, unknown>) =>
      apiClient.post<Credential>('/aviation/medical-certificates/', data),
  },
  ratings: {
    list: (params?: Record<string, string>) =>
      apiClient.get<PaginatedResponse<Credential>>('/aviation/type-ratings/', { params }),
  },
  requirements: {
    list: (params?: Record<string, string>) =>
      apiClient.get<PaginatedResponse<ComplianceRequirement>>('/aviation/compliance-requirements/', { params }),
    importPartIs: () =>
      apiClient.post<{ created: number; updated: number; total: number }>(
        '/aviation/compliance-requirements/import_part_is/'),
    coverage: (authority = 'part_is') =>
      apiClient.get<ComplianceCoverage>('/aviation/compliance-coverage/', { params: { authority } }),
    addEvidence: (data: { requirement: number; source_type: string; source_id?: string; note?: string }) =>
      apiClient.post('/aviation/requirement-evidence/', data),
    verifyEvidence: (id: number, body: { verified_by: number; verified_on: string }) =>
      apiClient.patch(`/aviation/requirement-evidence/${id}/`, body),
  },
  people: {
    list: () => apiClient.get<{ count: number; results: SchedulePerson[] }>('/aviation/schedule-people/'),
  },
};

/** A 409 from the QMS workflow carries {code, detail} — not a transport error. */
export function asQmsRefusal(error: unknown): QmsRefusal | null {
  const data = (error as { response?: { data?: QmsRefusal } })?.response?.data;
  if (data && typeof data === 'object' && 'code' in data && 'detail' in data) {
    return data as QmsRefusal;
  }
  return null;
}

export const REFUSAL_HEADLINE: Record<string, string> = {
  illegal_transition: 'That step is not allowed',
  evidence_required: 'Evidence required first',
  segregation_of_duties: 'Somebody else must verify this',
  action_required: 'A corrective action is required',
  actions_open: 'Corrective actions are still open',
  findings_open: 'Open findings block closure',
  title_required: 'A title is required',
};
