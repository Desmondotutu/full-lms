/**
 * Aviation training API (Phase 2, Sprint 7 — TG-7.1).
 *
 * Syllabi + versions (approval workflow), stages + progression (prerequisite
 * enforcement with audited waivers), and aircraft type certificates (the
 * scheduling gate Sprint 10 consults).
 */
import apiClient from './client';
import type { PaginatedResponse } from './pagination';

export interface SyllabusVersion {
  id: number;
  syllabus: number;
  syllabus_code?: string;
  version_number: number;
  state: 'draft' | 'submitted' | 'approved' | 'published' | 'retired';
  effective_from: string | null;
  effective_to: string | null;
  content: Record<string, unknown>;
  submitted_at?: string | null;
  approved_at?: string | null;
  published_at?: string | null;
  superseded_at?: string | null;
}

export interface Syllabus {
  id: number;
  institution: number;
  program?: number | null;
  code: string;
  title: string;
  description: string;
  authority: string;
  created_at: string;
  current_version?: { id: number; version_number: number; effective_from: string } | null;
  version_count?: number;
  stage_count?: number;
}

export interface TrainingStage {
  id: number;
  syllabus: number;
  code: string;
  title: string;
  order: number;
  description: string;
  prerequisite_ids: number[];
  course_ids: number[];
}

export interface ProgressionRecord {
  id: number;
  student: number;
  student_name: string;
  avatar_url?: string;
  stage: number;
  stage_label: string;
  entered_via: 'enforced' | 'waived';
  entered_at: string;
  completed_at: string | null;
}

export interface StageWaiver {
  id: number;
  student: number;
  stage: number;
  stage_label: string;
  reason: string;
  approved_by_name: string;
  approved_at: string;
  expires_at: string | null;
}

export interface AircraftType {
  id: number;
  institution: number;
  code: string;
  manufacturer: string;
  model: string;
  simulator_only: boolean;
}

export interface TypeCertificate {
  id: number;
  pilot: number;
  pilot_name: string;
  aircraft_type: number;
  type_code: string;
  issued_on: string;
  expires_on: string | null;
  revoked: boolean;
  reference: string;
  is_valid: boolean;
}

export interface PrerequisiteCheck {
  stage: string;
  satisfied: boolean;
  met: string[];
  unmet: string[];
  waiver_required: boolean;
}

const unwrap = <T>(d: PaginatedResponse<T> | T[]): T[] =>
  Array.isArray(d) ? d : d.results;

// ---------------------------------------------------------------------------
// Sprint 9 — CBTA (competency-based training & assessment)
// ---------------------------------------------------------------------------

export interface ObservableBehaviour {
  id: number;
  competency: number;
  competency_code?: string;
  code: string;
  description: string;
  order: number;
}

export interface Competency {
  id: number;
  framework: number;
  code: string;
  title: string;
  description: string;
  order: number;
  cluster: 'k' | 's' | 'a';
  observable_behaviours: ObservableBehaviour[];
}

export interface CompetencyFramework {
  id: number;
  institution: number;
  code: string;
  title: string;
  authority: string;
  version: number;
  is_active: boolean;
  stage_gate: number | null;
  stage_gate_title?: string;
  description: string;
  created_at: string;
  competencies: Competency[];
}

export interface CompetencyAssessment {
  id: number;
  student: number;
  student_name: string;
  instructor: number;
  instructor_name: string;
  observable_behaviour: number;
  ob_code: string;
  level: number;
  level_value: number;
  flight_log: number | null;
  training_check: number | null;
  comment: string;
  assessed_at: string;
}

export interface CompetencyProgressBehaviour {
  observable_behaviour: { id: number; code: string; description: string };
  last_level: number | null;
  last_assessed_at: string | null;
  assessment_count: number;
}

export interface CompetencyProgressRow {
  competency: { id: number; code: string; title: string; cluster: string };
  average_level: number | null;
  meets_standard: boolean | null;
  behaviours: CompetencyProgressBehaviour[];
}

export interface CompetencyProgress {
  framework: { id: number; code: string; title: string; version: number };
  competencies: CompetencyProgressRow[];
  framework_average: number | null;
  behaviours_observed: number;
  behaviours_total: number;
  meets_standard: boolean | null;
  generated_at: string;
}

export const cbtaApi = {
  frameworks(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CompetencyFramework>>(
      '/aviation/competency-frameworks/', { params },
    );
  },
  importEasa100Ksa(stageGate?: number) {
    return apiClient.post<CompetencyFramework>(
      '/aviation/competency-frameworks/import_easa_100ksa/',
      stageGate ? { stage_gate: stageGate } : {},
    );
  },
  progress(frameworkId: number, studentId: number) {
    return apiClient.get<CompetencyProgress>(
      `/aviation/competency-frameworks/${frameworkId}/progress/`,
      { params: { student: String(studentId) } },
    );
  },
  report(frameworkId: number, studentId: number) {
    return apiClient.get<Record<string, unknown>>(
      `/aviation/competency-frameworks/${frameworkId}/report/`,
      { params: { student: String(studentId) } },
    );
  },
  assessments(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CompetencyAssessment>>(
      '/aviation/competency-assessments/', { params },
    );
  },
  grade(data: {
    student: number;
    observable_behaviour: number;
    level: number;
    flight_log?: number;
    training_check?: number;
    comment?: string;
  }) {
    return apiClient.post<CompetencyAssessment>(
      '/aviation/competency-assessments/', data,
    );
  },
};

export const syllabiApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<Syllabus>>('/aviation/syllabi/', { params });
  },
  create(data: Partial<Syllabus>) {
    return apiClient.post<Syllabus>('/aviation/syllabi/', data);
  },
  update(id: number, data: Partial<Syllabus>) {
    return apiClient.patch<Syllabus>(`/aviation/syllabi/${id}/`, data);
  },
  remove(id: number) {
    return apiClient.delete(`/aviation/syllabi/${id}/`);
  },
};

export const syllabusVersionsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<SyllabusVersion>>(
      '/aviation/syllabus-versions/', { params },
    );
  },
  create(data: Partial<SyllabusVersion>) {
    return apiClient.post<SyllabusVersion>('/aviation/syllabus-versions/', data);
  },
  submit(id: number) {
    return apiClient.post<SyllabusVersion>(`/aviation/syllabus-versions/${id}/submit/`);
  },
  approve(id: number) {
    return apiClient.post<SyllabusVersion>(`/aviation/syllabus-versions/${id}/approve/`);
  },
  publish(id: number) {
    return apiClient.post<SyllabusVersion>(`/aviation/syllabus-versions/${id}/publish/`);
  },
};

export const stagesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<TrainingStage>>('/aviation/stages/', { params });
  },
  create(data: Partial<TrainingStage>) {
    return apiClient.post<TrainingStage>('/aviation/stages/', data);
  },
  update(id: number, data: Partial<TrainingStage>) {
    return apiClient.patch<TrainingStage>(`/aviation/stages/${id}/`, data);
  },
  prerequisiteCheck(stageId: number, studentId: number) {
    return apiClient.get<PrerequisiteCheck>(
      `/aviation/stages/${stageId}/prerequisite_check/`,
      { params: { student: String(studentId) } },
    );
  },
};

export const progressionApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<ProgressionRecord>>(
      '/aviation/progressions/', { params },
    );
  },
  /** The enforced path: the server runs prerequisite checks and 409s with the unmet list. */
  enter(studentId: number, stageId: number) {
    return apiClient.post<ProgressionRecord>(
      '/aviation/progressions/enter/',
      { student: studentId, stage: stageId },
    );
  },
};

export const waiversApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<StageWaiver>>(
      '/aviation/stage-waivers/', { params },
    );
  },
  create(data: { student: number; stage: number; reason: string; expires_at?: string }) {
    return apiClient.post<StageWaiver>('/aviation/stage-waivers/', data);
  },
};

export const aircraftTypesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<AircraftType>>(
      '/aviation/aircraft-types/', { params },
    );
  },
  create(data: Partial<AircraftType>) {
    return apiClient.post<AircraftType>('/aviation/aircraft-types/', data);
  },
};

export const typeCertificatesApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<TypeCertificate>>(
      '/aviation/type-certificates/', { params },
    );
  },
  create(data: Partial<TypeCertificate>) {
    return apiClient.post<TypeCertificate>('/aviation/type-certificates/', data);
  },
  canAct(pilotId: number, typeId: number) {
    return apiClient.get<{ can_act: boolean; reason: string; aircraft_type: string }>(
      '/aviation/type-certificates/can_act/',
      { params: { pilot: String(pilotId), aircraft_type: String(typeId) } },
    );
  },
};

export { unwrap as unwrapList };
