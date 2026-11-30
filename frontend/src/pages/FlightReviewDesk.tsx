/**
 * Flight review desk (Sprint 30 — the staff side of AI briefings/debriefs).
 *
 * The queue of AI flight documents waiting for a human: submit, approve,
 * publish, reject — the same lifecycle the Sprint 18 approval desk runs,
 * filtered to the two aviation kinds and with the draft's body shown inline
 * so the reviewer never has to leave the queue.
 *
 * The one rule the desk makes visible: whoever asked for a draft cannot be
 * the one who approves or publishes it. The buttons are disabled here and the
 * server refuses the same way — this is presentation of a rule, not the rule.
 *
 * Refusals reuse the Sprint 18 shapes via `asRefusal`: 403 about the actor,
 * 409 about the request or the state (with the model's own rejected reply
 * shown verbatim when the backend attaches one), 503 for an outage.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/hooks/useToast';
import { useAuth } from '@/hooks/useAuth';
import {
  aiOperationsApi,
  asRefusal,
  isOutage,
  type Draft,
  type DraftStatus,
} from '@/api/aiOperations';

const FLIGHT_KINDS = new Set(['flight_briefing', 'flight_debrief']);

const STATUS_STYLE: Record<DraftStatus, string> = {
  draft: 'bg-neutral-100 text-neutral-700',
  in_review: 'bg-amber-100 text-amber-800',
  approved: 'bg-blue-100 text-blue-800',
  published: 'bg-green-100 text-green-800',
  rejected: 'bg-red-100 text-red-800',
};

function when(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString(undefined, {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
  });
}

/** Mirror of the backend's `requested_by_name` derivation, for the self-approval rule. */
function displayName(user: { first_name?: string; last_name?: string; email?: string } | null): string {
  if (!user) return '';
  return `${user.first_name ?? ''} ${user.last_name ?? ''}`.trim() || user.email || '';
}

export default function FlightReviewDesk() {
  const { toast } = useToast();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<Draft | null>(null);
  const [refusal, setRefusal] = useState<ReturnType<typeof asRefusal> | null>(null);

  const drafts = useQuery({
    queryKey: ['ai-drafts'],
    queryFn: async () => (await aiOperationsApi.drafts()).data,
  });

  // The desk only owns the two aviation kinds; every other kind stays on the
  // main AI operations desk so neither queue drifts from its audience.
  const flightDrafts = (drafts.data ?? []).filter((d) => FLIGHT_KINDS.has(d.kind));
  const pending = flightDrafts.filter((d) => d.status !== 'published' && d.status !== 'rejected');
  const handled = flightDrafts.filter((d) => d.status === 'published' || d.status === 'rejected');

  const refresh = (draftId?: number) => {
    queryClient.invalidateQueries({ queryKey: ['ai-drafts'] });
    if (draftId) {
      queryClient.invalidateQueries({ queryKey: ['ai-draft-history', draftId] });
      queryClient.invalidateQueries({ queryKey: ['ai-draft-diff', draftId] });
    }
  };

  const transition = useMutation({
    mutationFn: async ({ id, action, reason }: { id: number; action: string; reason?: string }) => {
      if (action === 'submit') return (await aiOperationsApi.submitDraft(id)).data;
      if (action === 'approve') return (await aiOperationsApi.approveDraft(id)).data;
      if (action === 'publish') return (await aiOperationsApi.publishDraft(id)).data;
      return (await aiOperationsApi.rejectDraft(id, reason ?? '')).data;
    },
    onSuccess: (draft) => {
      setRefusal(null);
      setSelected(draft);
      toast(
        draft.status === 'published'
          ? 'Published. The pilot can see it now, labelled as AI-assisted.'
          : `Draft is now ${draft.status.replace('_', ' ')}.`,
        'success',
      );
      refresh(draft.id);
    },
    onError: (error) => {
      const parsed = asRefusal(error);
      setRefusal(parsed);
      if (isOutage(parsed)) {
        toast('The AI service is unavailable. Try again shortly.', 'error');
      } else {
        toast(parsed.detail || 'That transition was refused.', 'error');
      }
    },
  });

  const me = displayName(user);
  const [rejectReason, setRejectReason] = useState('');
  const act = (draft: Draft, action: string, reason?: string) =>
    transition.mutate({ id: draft.id, action, reason });

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-semibold">Flight document review</h1>
        <p className="mt-1 text-sm text-neutral-600">
          AI pre-flight briefings and post-flight debriefs waiting for a human. A stage
          is entered by performing it — there is no way to set a status directly, and
          whoever asked for a draft cannot be the one who approves it.
        </p>
      </header>

      {refusal && (
        <div role="alert" className="rounded-lg border border-amber-300 bg-amber-50 p-4">
          <p className="text-sm text-amber-900">{refusal.detail}</p>
          <p className="mt-1 font-mono text-xs text-amber-700">{refusal.code}</p>
          {refusal.rawResponse && (
            <details className="mt-3">
              <summary className="cursor-pointer text-xs font-medium text-amber-800">
                What the model actually said
              </summary>
              <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded bg-amber-100 p-3 text-xs text-amber-900">
                {refusal.rawResponse}
              </pre>
            </details>
          )}
        </div>
      )}

      {drafts.isLoading ? (
        <p className="text-sm text-neutral-500 animate-pulse">Loading…</p>
      ) : pending.length === 0 ? (
        <p className="text-sm text-neutral-500">Nothing waiting for review.</p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-xs uppercase text-neutral-500">
              <th className="py-2">Draft</th>
              <th>Kind</th>
              <th>Status</th>
              <th>Drafted by</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {pending.map((draft) => {
              const mine = draft.requested_by_name === me;
              return (
                <tr key={draft.id} className="border-b border-neutral-100 align-top">
                  <td className="py-2">
                    <button
                      type="button"
                      className="font-medium text-start hover:underline"
                      onClick={() => setSelected(draft)}
                    >
                      {draft.title || '(untitled)'}
                    </button>
                    <p className="mt-0.5 line-clamp-2 max-w-md text-xs text-neutral-500">
                      {(draft.body?.text as string) ?? ''}
                    </p>
                  </td>
                  <td className="py-2">{draft.kind_display}</td>
                  <td className="py-2">
                    <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[draft.status]}`}>
                      {draft.status.replace('_', ' ')}
                    </span>
                  </td>
                  <td className="py-2">{draft.requested_by_name || '—'}</td>
                  <td className="py-2">
                    <div className="flex flex-wrap items-center gap-2">
                      {draft.status === 'draft' && (
                        <button
                          type="button"
                          disabled={transition.isPending}
                          onClick={() => act(draft, 'submit')}
                          className="btn-secondary px-3 py-1 text-xs"
                        >
                          Submit
                        </button>
                      )}
                      {draft.status === 'in_review' && (
                        <>
                          <button
                            type="button"
                            disabled={transition.isPending || mine}
                            title={mine ? 'You asked for this draft — a second person must approve it.' : undefined}
                            onClick={() => act(draft, 'approve')}
                            className="btn-primary px-3 py-1 text-xs disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            Approve
                          </button>
                          <button
                            type="button"
                            disabled={transition.isPending || mine}
                            onClick={() => act(draft, 'reject', rejectReason)}
                            className="btn-secondary px-3 py-1 text-xs disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            Reject
                          </button>
                        </>
                      )}
                      {draft.status === 'approved' && (
                        <button
                          type="button"
                          disabled={transition.isPending || mine}
                          title={mine ? 'You asked for this draft — a second person must publish it.' : undefined}
                          onClick={() => act(draft, 'publish')}
                          className="btn-primary px-3 py-1 text-xs disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          Publish
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      {pending.some((d) => d.status === 'in_review') && (
        <label className="block max-w-lg text-sm">
          <span className="font-medium text-neutral-700">Rejection reason</span>
          <input
            type="text"
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
            placeholder="Shown to whoever asked for the draft"
            className="mt-1 w-full rounded-lg border border-neutral-300 px-3 py-2"
          />
        </label>
      )}

      {handled.length > 0 && (
        <section className="space-y-2">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
            Recently handled
          </h2>
          <table className="w-full text-sm">
            <tbody>
              {handled.map((draft) => (
                <tr key={draft.id} className="border-b border-neutral-100">
                  <td className="py-2 font-medium">{draft.title}</td>
                  <td className="py-2">{draft.kind_display}</td>
                  <td className="py-2">
                    <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[draft.status]}`}>
                      {draft.status}
                    </span>
                  </td>
                  <td className="py-2 text-neutral-500">
                    {draft.published_at ? when(draft.published_at) : when(draft.updated_at)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {selected && (
        <div
          role="dialog"
          aria-label={selected.title}
          className="rounded-lg border border-neutral-200 bg-white p-5"
        >
          <div className="flex items-start justify-between">
            <div>
              <h2 className="text-lg font-semibold">{selected.title || '(untitled)'}</h2>
              <p className="mt-1 text-xs text-neutral-500">
                {selected.kind_display} · v{selected.version} · {selected.model_name || '—'}
                {selected.provider_name ? ` (${selected.provider_name})` : ''}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setSelected(null)}
              aria-label="Close"
              className="rounded p-1 text-neutral-400 hover:bg-neutral-100"
            >
              ✕
            </button>
          </div>
          <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-neutral-800">
            {(selected.body?.text as string) ?? '(empty draft)'}
          </p>
        </div>
      )}
    </div>
  );
}
