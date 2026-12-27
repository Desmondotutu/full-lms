import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useRoles } from '@/hooks/useRoles';
import {
  aiModelsApi,
  promptsApi,
  aiEvaluationsApi,
  featureFlagsApi,
  usageLogsApi,
  modelCardsApi,
} from '@/api/phase5';
import type {
  AIModel,
  PromptTemplate,
  AIEvaluationResult,
  AIFeatureFlag,
  AIUsageLog,
  ModelCard,
} from '@/types/phase5';
import { PageSkeleton } from '@/components/Skeletons';
import { AIDataPolicyTab } from '@/pages/ai/AIDataPolicy';
import { AIInvocationsTab } from '@/pages/ai/AIInvocations';

type Tab =
  | 'evaluations'
  | 'flags'
  | 'models'
  | 'prompts'
  | 'usage'
  | 'cards'
  | 'policy'
  | 'invocations';

export function AIInfrastructure() {
  const { hasAnyRole } = useRoles();
  // Provider edits need AI_PROVIDERS_MANAGE: institution_admin,
  // ai_administrator and platform_admin (the super role).
  const canEdit = hasAnyRole(['institution_admin', 'platform_admin', 'ai_administrator']);
  // Reading the invocation log needs audit.view; the report, the CSV export
  // and the chain verification need audit.export (platform admin) — the
  // screen says so rather than silently omitting the buttons.
  const canExport = hasAnyRole(['platform_admin']);

  const [tab, setTab] = useState<Tab>('evaluations');

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">AI Infrastructure</h1>
        <p className="text-sm text-neutral-500 mt-1">Models, evaluations, feature flags, and usage monitoring</p>
      </div>

      <div className="flex gap-1 mb-6 border-b border-neutral-200 overflow-x-auto">
        <TabButton active={tab === 'evaluations'} onClick={() => setTab('evaluations')}>Evaluations</TabButton>
        <TabButton active={tab === 'flags'} onClick={() => setTab('flags')}>Feature Flags</TabButton>
        <TabButton active={tab === 'models'} onClick={() => setTab('models')}>Models</TabButton>
        <TabButton active={tab === 'prompts'} onClick={() => setTab('prompts')}>Prompts</TabButton>
        <TabButton active={tab === 'usage'} onClick={() => setTab('usage')}>Usage</TabButton>
        <TabButton active={tab === 'cards'} onClick={() => setTab('cards')}>Model Cards</TabButton>
        <TabButton active={tab === 'policy'} onClick={() => setTab('policy')}>Data Policy</TabButton>
        <TabButton active={tab === 'invocations'} onClick={() => setTab('invocations')}>Invocations</TabButton>
      </div>

      {tab === 'evaluations' && <EvaluationsTab canEdit={canEdit} />}
      {tab === 'flags' && <FeatureFlagsTab canEdit={canEdit} />}
      {tab === 'models' && <ModelsTab />}
      {tab === 'prompts' && <PromptsTab canEdit={canEdit} />}
      {tab === 'usage' && <UsageTab />}
      {tab === 'cards' && <ModelCardsTab />}
      {tab === 'policy' && <AIDataPolicyTab canEdit={canEdit} />}
      {tab === 'invocations' && <AIInvocationsTab canExport={canExport} />}
    </div>
  );
}

function TabButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
        active ? 'border-primary-600 text-primary-700' : 'border-transparent text-neutral-500 hover:text-neutral-700'
      }`}
    >
      {children}
    </button>
  );
}

// ── Evaluations Tab ──────────────────────────────────────────────────────

function EvaluationsTab({ canEdit }: { canEdit: boolean }) {
  const queryClient = useQueryClient();

  const { data, isLoading } = useQuery({
    queryKey: ['ai-evaluations'],
    queryFn: async () => {
      const res = await aiEvaluationsApi.list();
      return res.data.results;
    },
  });

  const overrideMutation = useMutation({
    mutationFn: ({ id, score, reason }: { id: number; score: string; reason?: string }) =>
      aiEvaluationsApi.override(id, { score, reason }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['ai-evaluations'] }),
  });

  if (isLoading) return <PageSkeleton />;

  const evaluations = data ?? [];

  if (evaluations.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No AI evaluations yet.</p>
        <p className="text-neutral-500 text-sm mt-1">Evaluations appear when AI scores student submissions.</p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {evaluations.map((e: AIEvaluationResult) => (
        <div key={e.id} className="bg-white border border-neutral-200 rounded-md px-4 py-3">
          <div className="flex items-center justify-between">
            <div>
              <span className="text-sm font-medium text-neutral-900 capitalize">{e.evaluation_type}</span>
              <span className="text-xs text-neutral-500 ml-2">via {e.model_display}</span>
            </div>
            <div className="flex items-center gap-2">
              <StatusBadge status={e.status} />
              {e.score && (
                <span className="text-sm font-bold text-primary-700">{e.score}</span>
              )}
            </div>
          </div>

          {/* QA-GATE-5.1: AI traceability */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mt-2 text-xs text-neutral-500">
            <div>
              <span className="text-neutral-500">Confidence:</span>{' '}
              {Number(e.confidence_score).toFixed(0)}%
              {!e.confidence_threshold_met && (
                <span className="text-orange-600 ml-1">⚠ below threshold</span>
              )}
            </div>
            <div>
              <span className="text-neutral-500">Prompt:</span> {e.prompt_name} v{e.rubric_version}
            </div>
            <div>
              <span className="text-neutral-500">Latency:</span> {e.latency_ms}ms
            </div>
            <div>
              <span className="text-neutral-500">Tokens:</span> {e.input_tokens}+{e.output_tokens}
            </div>
          </div>

          {/* Override info */}
          {e.overridden_by && (
            <div className="mt-2 p-2 bg-yellow-50 border border-yellow-200 rounded text-xs">
              <span className="text-yellow-800 font-medium">
                Overridden by {e.overridden_by_name}
              </span>
              <span className="text-yellow-600 ml-2">
                Original: {e.original_score} → {e.score}
              </span>
              {e.override_reason && (
                <span className="text-yellow-600 ml-2">— {e.override_reason}</span>
              )}
            </div>
          )}

          {e.feedback_text && (
            <p className="text-sm text-neutral-600 mt-2 line-clamp-2">{e.feedback_text}</p>
          )}

          {e.status === 'failed' && e.error_message && (
            <p className="text-sm text-red-600 mt-1">Error: {e.error_message}</p>
          )}

          {/* Instructor override (QA-GATE-5.2) */}
          {canEdit && e.status === 'completed' && !e.overridden_by && (
            <OverrideForm
              evaluationId={e.id}
              currentScore={e.score ?? undefined}
              onSubmit={(id, score, reason) => overrideMutation.mutate({ id, score, reason })}
              isPending={overrideMutation.isPending}
            />
          )}
        </div>
      ))}
    </div>
  );
}

function OverrideForm({
  evaluationId,
  currentScore,
  onSubmit,
  isPending,
}: {
  evaluationId: number;
  currentScore?: string;
  onSubmit: (id: number, score: string, reason: string) => void;
  isPending: boolean;
}) {
  const [score, setScore] = useState(currentScore ?? '');
  const [reason, setReason] = useState('');
  const [open, setOpen] = useState(false);

  if (!open) {
    return (
      <button onClick={() => setOpen(true)} className="text-xs text-primary-600 hover:text-primary-800 mt-2 font-medium">
        Override score →
      </button>
    );
  }

  return (
    <div className="mt-3 p-3 bg-neutral-50 rounded-md border border-neutral-200">
      <div className="flex items-end gap-3">
        <div>
          <label className="block text-xs font-medium text-neutral-700 mb-1">New Score</label>
          <input className="input w-24" type="number" step="0.01" value={score} onChange={(e) => setScore(e.target.value)} />
        </div>
        <div className="flex-1">
          <label className="block text-xs font-medium text-neutral-700 mb-1">Reason</label>
          <input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why override?" />
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => onSubmit(evaluationId, score, reason)}
            disabled={isPending || !score}
            className="px-3 py-2 bg-primary-600 text-white text-xs font-medium rounded-md hover:bg-primary-700 disabled:opacity-50"
          >
            {isPending ? '...' : 'Override'}
          </button>
          <button onClick={() => setOpen(false)} className="px-3 py-2 text-xs text-neutral-500 hover:text-neutral-700">
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Feature Flags Tab ─────────────────────────────────────────────────────

function FeatureFlagsTab({ canEdit }: { canEdit: boolean }) {
  const queryClient = useQueryClient();

  const { data, isLoading } = useQuery({
    queryKey: ['ai-feature-flags'],
    queryFn: async () => {
      const res = await featureFlagsApi.list();
      return res.data.results;
    },
  });

  const toggleMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      featureFlagsApi.update(id, { enabled }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['ai-feature-flags'] }),
  });

  if (isLoading) return <PageSkeleton />;

  const flags = data ?? [];

  if (flags.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No feature flags configured.</p>
        <p className="text-neutral-500 text-sm mt-1">AI defaults to OFF. Create flags to enable capabilities.</p>
      </div>
    );
  }

  return (
    <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
      <div className="bg-neutral-50 border-b border-neutral-200 px-4 py-3">
        <h3 className="text-sm font-semibold text-neutral-700">AI Feature Flags</h3>
        <p className="text-xs text-neutral-500 mt-0.5">AI defaults to OFF — enable per capability and scope</p>
      </div>
      <div className="divide-y divide-neutral-100">
        {flags.map((f: AIFeatureFlag) => (
          <div key={f.id} className="px-4 py-3 flex items-center justify-between">
            <div>
              <span className="text-sm font-medium text-neutral-900">{f.capability}</span>
              <span className="text-xs text-neutral-500 ml-2 capitalize">{f.scope}</span>
              {f.scope_id > 0 && (
                <span className="text-xs text-neutral-500 ml-1">#{f.scope_id}</span>
              )}
            </div>
            <div className="flex items-center gap-3">
              {f.reason && <span className="text-xs text-neutral-500 max-w-[200px] truncate">{f.reason}</span>}
              {f.changed_by_name && (
                <span className="text-xs text-neutral-500">{f.changed_by_name}</span>
              )}
              {canEdit ? (
                <button
                  onClick={() => toggleMutation.mutate({ id: f.id, enabled: !f.enabled })}
                  disabled={toggleMutation.isPending}
                  className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                    f.enabled ? 'bg-green-500' : 'bg-neutral-300'
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                      f.enabled ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              ) : (
                <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                  f.enabled ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-500'
                }`}>
                  {f.enabled ? 'ON' : 'OFF'}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ── Models Tab ────────────────────────────────────────────────────────────

function ModelsTab() {
  const { data, isLoading } = useQuery({
    queryKey: ['ai-models'],
    queryFn: async () => {
      const res = await aiModelsApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <PageSkeleton />;

  const models = data ?? [];

  if (models.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No AI models registered.</p>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
      {models.map((m: AIModel) => (
        <div key={m.id} className="bg-white border border-neutral-200 rounded-lg p-5">
          <div className="flex items-center justify-between mb-3">
            <div>
              <h3 className="font-semibold text-neutral-900">{m.display_name}</h3>
              <p className="text-xs text-neutral-500">{m.provider} · {m.model_id} v{m.version}</p>
            </div>
            <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
              m.is_default ? 'bg-primary-50 text-primary-700' : 'bg-neutral-100 text-neutral-600'
            }`}>
              {m.is_default ? 'Default' : m.deployment_status}
            </span>
          </div>

          <div className="flex flex-wrap gap-1 mb-3">
            {(Array.isArray(m.capabilities) ? m.capabilities : []).map((cap: string) => (
              <span key={cap} className="text-xs px-2 py-0.5 bg-blue-50 text-blue-700 rounded-full">
                {cap}
              </span>
            ))}
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs text-neutral-500">
            <div>Avg latency: {m.average_latency_ms}ms</div>
            <div>P95 latency: {m.p95_latency_ms}ms</div>
            <div>Input: ${m.cost_per_1k_input_tokens}/1K tokens</div>
            <div>Output: ${m.cost_per_1k_output_tokens}/1K tokens</div>
          </div>

          {m.release_notes && (
            <p className="text-xs text-neutral-500 mt-3 line-clamp-2">{m.release_notes}</p>
          )}
        </div>
      ))}
    </div>
  );
}

// ── Prompts Tab ───────────────────────────────────────────────────────────

function PromptsTab(_props: { canEdit: boolean }) {
  const { data, isLoading } = useQuery({
    queryKey: ['ai-prompts'],
    queryFn: async () => {
      const res = await promptsApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <PageSkeleton />;

  const prompts = data ?? [];

  if (prompts.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No prompt templates registered.</p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {prompts.map((p: PromptTemplate) => (
        <div key={p.id} className="bg-white border border-neutral-200 rounded-lg p-5">
          <div className="flex items-center justify-between mb-2">
            <div>
              <h3 className="font-semibold text-neutral-900">{p.name}</h3>
              <p className="text-xs text-neutral-500">
                {p.capability} · v{p.version}
                {p.is_active ? ' · Active' : ' · Inactive'}
              </p>
            </div>
            <span className="text-xs text-neutral-500">{p.created_by_name}</span>
          </div>
          {p.description && <p className="text-sm text-neutral-600 mb-2">{p.description}</p>}
          <pre className="text-xs bg-neutral-50 rounded-md p-3 text-neutral-600 max-h-32 overflow-y-auto whitespace-pre-wrap">
            {p.template_body}
          </pre>
          {(Array.isArray(p.variables) ? p.variables : []).length > 0 && (
            <div className="flex gap-1 mt-2 flex-wrap">
              {(Array.isArray(p.variables) ? p.variables : []).map((v: string) => (
                <span key={v} className="text-xs px-2 py-0.5 bg-neutral-100 text-neutral-500 rounded-full font-mono">
                  {'{'}{v}{'}'}
                </span>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

// ── Usage Tab ─────────────────────────────────────────────────────────────

function UsageTab() {
  const { data, isLoading } = useQuery({
    queryKey: ['ai-usage'],
    queryFn: async () => {
      const res = await usageLogsApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <PageSkeleton />;

  const logs = data ?? [];

  if (logs.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No usage recorded yet.</p>
      </div>
    );
  }

  return (
    <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-neutral-100 text-left bg-neutral-50">
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Time</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Model</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Capability</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Tokens In</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Tokens Out</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Latency</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Cost</th>
              <th className="px-4 py-2 text-xs font-medium text-neutral-500">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {logs.map((l: AIUsageLog) => (
              <tr key={l.id} className="hover:bg-neutral-50">
                <td className="px-4 py-3 text-neutral-700 text-xs">{l.created_at?.replace('T', ' ').slice(0, 19)}</td>
                <td className="px-4 py-3 text-neutral-700">{l.model_display}</td>
                <td className="px-4 py-3 text-neutral-500">{l.capability}</td>
                <td className="px-4 py-3 text-neutral-700">{l.input_tokens}</td>
                <td className="px-4 py-3 text-neutral-700">{l.output_tokens}</td>
                <td className="px-4 py-3 text-neutral-700">{l.latency_ms}ms</td>
                <td className="px-4 py-3 text-neutral-700">${Number(l.cost).toFixed(4)}</td>
                <td className="px-4 py-3">
                  {l.success ? (
                    <span className="text-xs text-green-600">✓</span>
                  ) : (
                    <span className="text-xs text-red-600" title={l.error_type}>✗</span>
                  )}
                  {l.cached && <span className="text-xs text-blue-500 ml-1">⚡</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ── Model Cards Tab ───────────────────────────────────────────────────────

function ModelCardsTab() {
  const { data, isLoading } = useQuery({
    queryKey: ['model-cards'],
    queryFn: async () => {
      const res = await modelCardsApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <PageSkeleton />;

  const cards = data ?? [];

  if (cards.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No model cards published.</p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {cards.map((c: ModelCard) => (
        <div key={c.id} className="bg-white border border-neutral-200 rounded-lg p-5">
          <div className="flex items-center justify-between mb-3">
            <h3 className="font-semibold text-neutral-900">{c.model_display}</h3>
            <span className="text-xs text-neutral-500">
              Published: {c.published_at?.slice(0, 10) ?? '—'}
            </span>
          </div>

          <div className="space-y-3 text-sm">
            <div>
              <span className="text-xs font-medium text-neutral-500 uppercase">Purpose</span>
              <p className="text-neutral-700 mt-0.5">{c.purpose}</p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {c.limitations && (
                <div>
                  <span className="text-xs font-medium text-neutral-500 uppercase">Limitations</span>
                  <p className="text-neutral-700 text-xs mt-0.5">{c.limitations}</p>
                </div>
              )}
              {c.bias_analysis && (
                <div>
                  <span className="text-xs font-medium text-neutral-500 uppercase">Bias Analysis</span>
                  <p className="text-neutral-700 text-xs mt-0.5">{c.bias_analysis}</p>
                </div>
              )}
            </div>

            {c.appropriate_use_cases && (
              <div>
                <span className="text-xs font-medium text-neutral-500 uppercase">Appropriate Use Cases</span>
                <p className="text-neutral-700 text-xs mt-0.5">{c.appropriate_use_cases}</p>
              </div>
            )}

            {/* Compliance badges */}
            <div className="flex gap-2">
              {c.human_oversight_required && (
                <span className="text-xs px-2 py-0.5 bg-yellow-50 text-yellow-700 rounded-full">
                  Human Oversight Required
                </span>
              )}
              {c.reviewed_by_legal && (
                <span className="text-xs px-2 py-0.5 bg-green-50 text-green-700 rounded-full">
                  Legal Reviewed
                </span>
              )}
              {c.reviewed_by_privacy && (
                <span className="text-xs px-2 py-0.5 bg-green-50 text-green-700 rounded-full">
                  Privacy Reviewed
                </span>
              )}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

// ── Shared ────────────────────────────────────────────────────────────────

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    pending: 'bg-neutral-100 text-neutral-600',
    in_progress: 'bg-blue-50 text-blue-700',
    completed: 'bg-green-50 text-green-700',
    failed: 'bg-red-50 text-red-700',
    overridden: 'bg-yellow-50 text-yellow-700',
    cancelled: 'bg-neutral-100 text-neutral-500',
  };
  return (
    <span className={`text-xs px-2 py-0.5 rounded-full ${colors[status] ?? 'bg-neutral-100 text-neutral-600'}`}>
      {status.replace(/_/g, ' ')}
    </span>
  );
}
