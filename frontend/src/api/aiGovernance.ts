/**
 * AI governance API (Phase 2, Sprint 12 — §3.8 hardening, A16 auditability).
 *
 * Four surfaces:
 * - `policy` — the institution's data-handling rules (allowed regions,
 *   self-hosted-only, PII redaction, zero retention).
 * - `residency` — the provider matrix an auditor reads: which provider runs
 *   in which region and whether the current policy would permit the call.
 * - `preflight` — run the hardening pipeline on a sample *without* sending
 *   it, so an operator can see what would be redacted and where it would go.
 * - `invocations` — the append-only, hash-chained log of every AI call, plus
 *   its report, CSV export and chain verification.
 */
import apiClient from './client';
import type { PaginatedResponse } from './pagination';

export interface AIDataPolicy {
  configured: boolean;
  id?: number;
  institution?: number | null;
  institution_name?: string | null;
  allowed_regions: string[];
  regions: string[];
  self_hosted_only: boolean;
  redact_pii: boolean;
  zero_retention: boolean;
  region_choices: { value: string; label: string }[];
  updated_at?: string;
}

export interface ResidencyProvider {
  provider: string;
  self_hosted: boolean;
  requires_api_key: boolean;
  configured: boolean;
  base_url: string | null;
  default_model: string;
  region: string;
  allowed: boolean;
  models: string[];
}

export interface ProviderResidency {
  policy: {
    configured: boolean;
    allowed_regions: string[];
    self_hosted_only: boolean;
    redact_pii: boolean;
    zero_retention: boolean;
  };
  regions: { value: string; label: string }[];
  all_regions: string[];
  self_hosted_providers: string[];
  providers: ResidencyProvider[];
}

export interface PreflightResult {
  provider: string;
  model: string;
  region: string;
  self_hosted: boolean;
  zero_retention: boolean;
  redaction: {
    total: number;
    labels: string[];
    redactions: { label: string; count: number }[];
  };
  prompt_preview: string;
  content_preview: string;
}

export interface AIInvocation {
  id: number;
  actor: number | null;
  actor_email: string | null;
  institution: number | null;
  feature: string;
  provider: string;
  model: string;
  region: string;
  self_hosted: boolean;
  zero_retention: boolean;
  prompt_hash: string;
  input_hash: string;
  output_hash: string;
  redactions: { total: number; labels: string[]; redactions: { label: string; count: number }[] };
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  cost: string;
  status: 'completed' | 'failed' | 'refused';
  provider_request_id: string;
  error: string;
  entry_hash: string;
  created_at: string;
}

export interface InvocationReport {
  generated_at: string;
  total: number;
  by_provider: Record<string, number>;
  by_status: Record<string, number>;
  by_region: Record<string, number>;
  redactions: Record<string, number>;
  input_tokens: number;
  output_tokens: number;
  cost_usd: string;
  average_latency_ms: number;
  self_hosted_share: number;
  chain: { valid: boolean; checked: number; broken_at: number | null; reason: string };
}

export const aiGovernanceApi = {
  policy: {
    get: (institution?: number) =>
      apiClient.get<AIDataPolicy>('/ai/data-policy/', {
        params: institution ? { institution } : undefined,
      }),
    save: (data: {
      allowed_regions?: string[];
      self_hosted_only?: boolean;
      redact_pii?: boolean;
      zero_retention?: boolean;
      institution?: number | null;
    }) => apiClient.put<AIDataPolicy>('/ai/data-policy/', data),
  },
  residency: () => apiClient.get<ProviderResidency>('/ai/provider-residency/'),
  preflight: (body: {
    provider: string;
    model?: string;
    prompt?: string;
    content?: string;
  }) => apiClient.post<PreflightResult>('/ai/preflight/', body),
  invocations: {
    list: (params?: Record<string, string>) =>
      apiClient.get<PaginatedResponse<AIInvocation>>('/ai/invocations/', { params }),
    report: (params?: Record<string, string>) =>
      apiClient.get<InvocationReport>('/ai/invocations/report/', { params }),
    verify: (params?: Record<string, string>) =>
      apiClient.get<InvocationReport['chain']>('/ai/invocations/verify/', { params }),
    exportUrl: (params?: Record<string, string>) => {
      const query = new URLSearchParams({ as: 'csv', ...(params ?? {}) });
      return `/api/ai/invocations/export/?${query.toString()}`;
    },
  },
};
