/**
 * Workflow authoring API (T-WF-06/07) — `/api/workflows/`.
 *
 * The server owns versioning: a template is edited by publishing a new version,
 * and live rules keep evaluating the version they were instantiated from.
 * Nothing here can rewrite a version in place, by design.
 */
import apiClient from './client';

export interface WorkflowEvent {
  key: string;
  label: string;
}

export interface WorkflowCondition {
  field?: string;
  op?: string;
  value?: unknown;
}

export interface WorkflowAction {
  type?: string;
  [key: string]: unknown;
}

export interface WorkflowDefinition {
  events: string[];
  conditions: WorkflowCondition[];
  actions: WorkflowAction[];
}

export interface WorkflowVersion {
  id: number;
  version_number: number;
  definition: WorkflowDefinition;
  is_current: boolean;
  created_by: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface WorkflowTemplate {
  id: number;
  name: string;
  description: string;
  department: string;
  is_active: boolean;
  author: number | null;
  author_name: string | null;
  current_version: WorkflowVersion | null;
  version_count: number;
  rule_count: number;
  created_at: string;
  updated_at: string;
  versions?: WorkflowVersion[];
}

export interface WorkflowRule {
  id: number;
  name: string;
  version: number;
  version_number: number;
  template: number;
  template_name: string;
  context_kind: string;
  context_id: number | null;
  enabled: boolean;
  definition: WorkflowDefinition;
  created_at: string;
  updated_at: string;
}

export interface WorkflowExecution {
  id: number;
  rule: number;
  rule_name: string;
  version: number;
  template_name: string;
  event_id: string;
  event_key: string;
  status: 'fired' | 'conditions_failed' | 'not_matching' | string;
  result: unknown;
  created_at: string;
}

interface List<T> {
  count: number;
  results: T[];
}

export const workflowsApi = {
  events() {
    return apiClient.get<WorkflowEvent[]>('/workflows/events/');
  },
  templates() {
    return apiClient.get<List<WorkflowTemplate>>('/workflows/templates/');
  },
  template(id: number) {
    return apiClient.get<WorkflowTemplate>(`/workflows/templates/${id}/`);
  },
  createTemplate(body: {
    name: string;
    description?: string;
    department?: string;
    definition: WorkflowDefinition;
  }) {
    return apiClient.post<WorkflowTemplate>('/workflows/templates/', body);
  },
  updateTemplate(
    id: number,
    body: { name?: string; description?: string; department?: string; is_active?: boolean },
  ) {
    return apiClient.patch<WorkflowTemplate>(`/workflows/templates/${id}/`, body);
  },
  versions(id: number) {
    return apiClient.get<List<WorkflowVersion>>(`/workflows/templates/${id}/versions/`);
  },
  publishVersion(id: number, definition: WorkflowDefinition) {
    return apiClient.post<WorkflowVersion>(`/workflows/templates/${id}/versions/`, {
      definition,
    });
  },
  rules(params?: { template?: number; enabled?: boolean }) {
    return apiClient.get<List<WorkflowRule>>('/workflows/rules/', { params });
  },
  createRule(body: { name: string; version: number; context_kind?: string }) {
    return apiClient.post<WorkflowRule>('/workflows/rules/', body);
  },
  setRuleEnabled(id: number, enabled: boolean) {
    return apiClient.patch<WorkflowRule>(`/workflows/rules/${id}/`, { enabled });
  },
  executions(params?: { template?: number; rule?: number; status?: string; limit?: number }) {
    return apiClient.get<{ results: WorkflowExecution[] }>('/workflows/executions/', { params });
  },
};
