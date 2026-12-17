/**
 * AI data-handling policy (Phase 2, Sprint 12 — §3.8).
 *
 * One screen that answers an operator's three questions:
 * 1. **Where may inference happen?** Region toggles, with the residency
 *    matrix underneath showing each provider's region and whether this
 *    policy would permit it (refused providers are shown, not hidden —
 *    hiding them is how a policy silently stops applying).
 * 2. **What happens to the data?** PII redaction and zero-retention dials,
 *    with a preflight that shows exactly what would be scrubbed and sent
 *    — without sending anything.
 * 3. **Is the policy real?** The preflight's region verdict comes from the
 *    same code path the evaluation uses, so a green light here means a
 *    green light there.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { aiGovernanceApi, type AIDataPolicy } from '@/api/aiGovernance';
import { useToast } from '@/hooks/useToast';

export function AIDataPolicyTab({ canEdit }: { canEdit: boolean }) {
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const policyQuery = useQuery({
    queryKey: ['ai-data-policy'],
    queryFn: async () => (await aiGovernanceApi.policy.get()).data,
  });
  const residencyQuery = useQuery({
    queryKey: ['ai-provider-residency'],
    queryFn: async () => (await aiGovernanceApi.residency()).data,
  });

  const [draft, setDraft] = useState<Partial<AIDataPolicy> | null>(null);
  const [preflight, setPreflight] = useState({
    provider: 'ollama',
    model: 'llama3.1',
    prompt: '',
    content: '',
  });
  const [preflightResult, setPreflightResult] = useState<unknown>(null);
  const [preflightError, setPreflightError] = useState<string | null>(null);

  const policy = policyQuery.data;
  const current: AIDataPolicy | null = policy
    ? ({ ...policy, ...draft } as AIDataPolicy)
    : null;

  const save = useMutation({
    mutationFn: (body: Partial<AIDataPolicy>) =>
      aiGovernanceApi.policy.save(body).then((r) => r.data),
    onSuccess: () => {
      setDraft(null);
      toast('AI data policy saved.', 'success');
      queryClient.invalidateQueries({ queryKey: ['ai-data-policy'] });
      queryClient.invalidateQueries({ queryKey: ['ai-provider-residency'] });
    },
    onError: () => toast('The policy could not be saved.', 'error'),
  });

  const runPreflight = useMutation({
    mutationFn: () => aiGovernanceApi.preflight(preflight).then((r) => r.data),
    onSuccess: (result) => {
      setPreflightResult(result);
      setPreflightError(null);
    },
    onError: (e: unknown) => {
      const data = (e as { response?: { data?: { detail?: string } } })?.response?.data;
      setPreflightResult(null);
      setPreflightError(data?.detail ?? 'The preflight was refused.');
    },
  });

  if (policyQuery.isLoading) return <p className="text-sm text-neutral-600">Loading policy…</p>;
  if (!current) return <p className="text-sm text-red-700">The policy could not be loaded.</p>;

  const toggleRegion = (value: string) => {
    const regions = new Set(current.allowed_regions);
    if (regions.has(value)) regions.delete(value);
    else regions.add(value);
    setDraft({ ...draft, allowed_regions: [...regions] });
  };

  return (
    <section aria-label="AI data policy" className="space-y-6">
      <div className="rounded-lg border p-4">
        <h2 className="text-lg font-semibold text-neutral-900">Data handling</h2>
        <p className="text-sm text-neutral-600">
          {policy?.configured
            ? 'Applies to every AI call this institution makes.'
            : 'No policy saved yet — the platform defaults are shown and apply until you save.'}
        </p>

        <fieldset className="mt-3">
          <legend className="text-sm font-medium">Allowed inference regions</legend>
          <div className="mt-2 flex flex-wrap gap-3">
            {current.region_choices.map((choice) => (
              <label key={choice.value} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={current.allowed_regions.includes(choice.value)}
                  disabled={!canEdit}
                  onChange={() => toggleRegion(choice.value)}
                />
                {choice.label}
                <span className="text-xs text-neutral-500">({choice.value})</span>
              </label>
            ))}
          </div>
        </fieldset>

        <div className="mt-4 flex flex-wrap gap-5">
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={current.self_hosted_only}
              disabled={!canEdit}
              onChange={(e) => setDraft({ ...draft, self_hosted_only: e.target.checked })}
            />
            Self-hosted only (refuse every hosted provider)
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={current.redact_pii}
              disabled={!canEdit}
              onChange={(e) => setDraft({ ...draft, redact_pii: e.target.checked })}
            />
            Redact PII from prompts
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={current.zero_retention}
              disabled={!canEdit}
              onChange={(e) => setDraft({ ...draft, zero_retention: e.target.checked })}
            />
            Zero retention (send store=false, keep hashes only)
          </label>
        </div>

        {canEdit && (
          <div className="mt-4 flex gap-2">
            <button
              onClick={() => save.mutate({
                allowed_regions: current.allowed_regions,
                self_hosted_only: current.self_hosted_only,
                redact_pii: current.redact_pii,
                zero_retention: current.zero_retention,
              })}
              disabled={save.isPending || !draft}
              className="rounded-lg bg-blue-600 px-3 py-2 text-sm text-white hover:bg-blue-700 disabled:opacity-60"
            >
              {save.isPending ? 'Saving…' : 'Save policy'}
            </button>
            {draft && (
              <button
                onClick={() => setDraft(null)}
                className="rounded-lg border px-3 py-2 text-sm"
              >
                Discard changes
              </button>
            )}
          </div>
        )}
      </div>

      <div className="rounded-lg border p-4">
        <h2 className="text-lg font-semibold text-neutral-900">Provider residency</h2>
        <p className="text-sm text-neutral-600">
          Where each provider actually runs, and whether this policy permits the call.
        </p>
        {residencyQuery.isLoading ? (
          <p className="mt-2 text-sm text-neutral-600">Loading providers…</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
                <tr>
                  <th className="px-3 py-2">Provider</th>
                  <th className="px-3 py-2">Region</th>
                  <th className="px-3 py-2">Self-hosted</th>
                  <th className="px-3 py-2">API key</th>
                  <th className="px-3 py-2">Models</th>
                  <th className="px-3 py-2">Policy</th>
                </tr>
              </thead>
              <tbody>
                {(residencyQuery.data?.providers ?? []).map((provider) => (
                  <tr key={provider.provider} className="border-t">
                    <td className="px-3 py-2 font-mono text-xs">{provider.provider}</td>
                    <td className="px-3 py-2">{provider.region}</td>
                    <td className="px-3 py-2">{provider.self_hosted ? 'yes' : 'no'}</td>
                    <td className="px-3 py-2">{provider.requires_api_key ? 'required' : 'not needed'}</td>
                    <td className="px-3 py-2 text-xs text-neutral-600">
                      {provider.models.join(', ') || '—'}
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`rounded px-2 py-0.5 text-xs ${
                          provider.allowed
                            ? 'bg-green-100 text-green-800'
                            : 'bg-red-100 text-red-800'
                        }`}
                      >
                        {provider.allowed ? 'allowed' : 'refused'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="rounded-lg border p-4">
        <h2 className="text-lg font-semibold text-neutral-900">Preflight</h2>
        <p className="text-sm text-neutral-600">
          Runs region pinning, redaction and zero-retention on a sample and sends
          nothing. Use it to prove a provider is allowed before you rely on it.
        </p>
        <div className="mt-3 grid gap-3 md:grid-cols-2">
          <label className="block text-sm">
            Provider
            <select
              value={preflight.provider}
              onChange={(e) => setPreflight({ ...preflight, provider: e.target.value })}
              className="mt-1 block w-full rounded border px-2 py-1.5"
            >
              {(residencyQuery.data?.providers ?? []).map((p) => (
                <option key={p.provider} value={p.provider}>{p.provider}</option>
              ))}
            </select>
          </label>
          <label className="block text-sm">
            Model
            <input
              value={preflight.model}
              onChange={(e) => setPreflight({ ...preflight, model: e.target.value })}
              className="mt-1 block w-full rounded border px-2 py-1.5"
            />
          </label>
          <label className="block text-sm">
            Prompt
            <textarea
              value={preflight.prompt}
              onChange={(e) => setPreflight({ ...preflight, prompt: e.target.value })}
              placeholder="Grade this answer from charlie.student@aviato.test"
              className="mt-1 block w-full rounded border px-2 py-1.5"
              rows={3}
            />
          </label>
          <label className="block text-sm">
            Student content
            <textarea
              value={preflight.content}
              onChange={(e) => setPreflight({ ...preflight, content: e.target.value })}
              placeholder="Reach me on 07700 900123"
              className="mt-1 block w-full rounded border px-2 py-1.5"
              rows={3}
            />
          </label>
        </div>
        <button
          onClick={() => runPreflight.mutate()}
          disabled={runPreflight.isPending}
          className="mt-3 rounded-lg bg-blue-600 px-3 py-2 text-sm text-white hover:bg-blue-700 disabled:opacity-60"
        >
          {runPreflight.isPending ? 'Checking…' : 'Run preflight'}
        </button>

        {preflightError && (
          <p className="mt-3 rounded-lg bg-red-50 p-3 text-sm text-red-800">
            {preflightError}
          </p>
        )}
        {preflightResult != null && (
          <PreflightResultView result={preflightResult as Record<string, unknown>} />
        )}
      </div>
    </section>
  );
}

function PreflightResultView({ result }: { result: Record<string, unknown> }) {
  const redaction = result.redaction as {
    total: number;
    redactions: { label: string; count: number }[];
  };
  return (
    <div className="mt-3 rounded-lg bg-blue-50 p-3 text-sm text-blue-900">
      <p>
        Would call <strong>{String(result.provider)}</strong>/{String(result.model)} in region{' '}
        <strong>{String(result.region)}</strong>
        {result.self_hosted ? ' (self-hosted)' : ''}
        {result.zero_retention ? ' with zero retention' : ''}.
      </p>
      <p className="mt-1">
        {redaction.total === 0
          ? 'No PII detected — nothing would be redacted.'
          : `Would redact ${redaction.total} item(s): ` +
            redaction.redactions.map((r) => `${r.label} ×${r.count}`).join(', ') + '.'}
      </p>
      <p className="mt-1 font-mono text-xs break-all">
        {String(result.prompt_preview)}
      </p>
    </div>
  );
}
