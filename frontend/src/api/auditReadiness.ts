/**
 * Audit-readiness API (Phase 2, Sprint 12 — Part V/VI).
 *
 * The inspector's surface: which regulators we can produce a package for,
 * who is ready for which of them and what is missing, and the export links
 * for the package itself (JSON or PDF).
 */
import apiClient from './client';

export interface AuditAuthority {
  code: string;
  name: string;
  region: string;
  rules: string;
  requirements: number;
}

export interface AuthorityReadiness {
  name: string;
  rules: string;
  met: number;
  total: number;
  percent: number;
  complete: boolean;
  gaps: string[];
  gap_keys: string[];
}

export interface ReadinessRow {
  student_id: number;
  name: string;
  hours_total: number;
  ready_for: string[];
  authorities: Record<string, AuthorityReadiness>;
}

export interface ReadinessMatrix {
  generated_at: string;
  authorities: AuditAuthority[];
  students: ReadinessRow[];
  summary: { students: number; complete_anywhere: number; with_blockers: number };
}

export interface AuditPackage {
  document: string;
  generated_at: string;
  authority: AuditAuthority;
  student: {
    name: string;
    student_id: number;
    email: string;
    syllabus: { code: string; title: string; authority: string } | null;
    hours_total: number;
    hours_by_kind: Record<string, number>;
    currency_blockers: string[];
  };
  requirements: {
    key: string;
    label: string;
    reference: string;
    met: boolean;
    evidence: Record<string, unknown>;
  }[];
  gaps: { key: string; label: string; reference: string }[];
  readiness: { total: number; met: number; percent: number; complete: boolean };
}

export const auditReadinessApi = {
  authorities: () =>
    apiClient.get<{ authorities: AuditAuthority[] }>('/aviation/audit/authorities/'),
  matrix: (authorities?: string[]) =>
    apiClient.get<ReadinessMatrix>('/aviation/audit-readiness/', {
      params: authorities?.length ? { authority: authorities } : undefined,
    }),
  student: (studentId: number, authorities?: string[]) =>
    apiClient.get<ReadinessRow>(`/aviation/audit-readiness/${studentId}/`, {
      params: authorities?.length ? { authority: authorities } : undefined,
    }),
  package: (studentId: number, authority: string) =>
    apiClient.get<AuditPackage>(`/aviation/training-records/${studentId}/export/`, {
      params: { authority },
    }),
  /** `as` (not `format`) is the parameter the endpoint reads. */
  exportUrl: (studentId: number, authority: string, as: 'json' | 'pdf' = 'pdf') =>
    `/api/aviation/training-records/${studentId}/export/?authority=${authority}&as=${as}`,
};
