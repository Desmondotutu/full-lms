/**
 * AI operations page (Phase 3, Sprint 18).
 *
 * One page, three audiences, and the differences are enforced by the API
 * rather than by hiding buttons:
 *
 * - an **administrator** sees routing and budgets, and is the only role that
 *   can change either;
 * - **instructor or course staff** works the approval desk — read a draft, see
 *   what changed, send it back, approve, publish — and can run the two
 *   generators;
 * - a **student** sees the tutor and the AI-published content for their own
 *   courses, and nothing else on this page exists for them.
 *
 * The two rules this page exists to make visible:
 *
 * 1. **Nothing here is published by generating.** Generating produces a draft.
 *    A draft needs a *second* person to approve it and then to publish it, and
 *    the approval and publication buttons are disabled for the person who
 *    asked for it — the server refuses the same way, so this is presentation
 *    of a rule, not the rule.
 * 2. **A refused generation shows its reason.** The amber panel carries the
 *    code, and the model's own rejected reply is shown verbatim underneath.
 *    "The AI got this wrong" is only actionable if you can see what it said.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/hooks/useToast';
import { useRoles } from '@/hooks/useRoles';
import { useAuth } from '@/hooks/useAuth';
import {
  aiOperationsApi,
  asRefusal,
  isOutage,
  isPermissionRefusal,
  type Draft,
  type DraftStatus,
  type Incident,
  type ModelOption,
} from '@/api/aiOperations';

const STATUS_STYLE: Record<DraftStatus, string> = {
  draft: 'bg-neutral-100 text-neutral-700',
  in_review: 'bg-amber-100 text-amber-800',
  approved: 'bg-blue-100 text-blue-800',
  published: 'bg-green-100 text-green-800',
  rejected: 'bg-red-100 text-red-800',
};

const BLOOM_LEVELS = ['remember', 'understand', 'apply', 'analyse', 'evaluate', 'create'];
const DIFFICULTIES = ['introductory', 'intermediate', 'advanced'];

function money(value: string | number): string {
  const n = Number(value ?? 0);
  return `$${n.toFixed(2)}`;
}

function when(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString(undefined, {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
  });
}

export default function AiOperations() {
  const { roles } = useRoles();
  const { toast } = useToast();
  // The route guard admits a student; this is what decides which half of the
  // page they get.
  const isStudent = roles.includes('student') && !roles.some((r) =>
    ['institution_admin', 'platform_admin', 'course_admin', 'instructor',
     'chief_flight_instructor', 'coordinator', 'registrar', 'auditor'].includes(r),
  );
  const queryClient = useQueryClient();

  const mayOversee = !isStudent;
  const mayAdmin = roles.some((r) =>
    ['institution_admin', 'platform_admin', 'course_admin', 'training_coordinator'].includes(r),
  );

  const [selectedDraft, setSelectedDraft] = useState<Draft | null>(null);
  const [refusal, setRefusal] = useState<ReturnType<typeof asRefusal> | null>(null);

  const drafts = useQuery({
    queryKey: ['ai-drafts'],
    queryFn: async () => (await aiOperationsApi.drafts()).data,
    enabled: mayOversee,
  });
  const budgets = useQuery({
    queryKey: ['ai-budgets'],
    queryFn: async () => (await aiOperationsApi.budgets()).data,
    enabled: mayAdmin,
  });
  const routes = useQuery({
    queryKey: ['ai-feature-routes'],
    queryFn: async () => (await aiOperationsApi.featureRoutes()).data,
    enabled: mayAdmin,
  });
  const incidents = useQuery({
    queryKey: ['ai-incidents'],
    queryFn: async () => (await aiOperationsApi.incidents()).data,
    enabled: mayOversee,
  });

  const fail = (error: unknown, fallback: string) => {
    const parsed = asRefusal(error);
    setRefusal(parsed);
    if (isOutage(parsed)) {
      toast('The AI service is unavailable. Nothing was spent — try again shortly.', 'error');
    } else if (isPermissionRefusal(parsed)) {
      toast(parsed.detail, 'error');
    } else {
      toast(parsed.detail || fallback, 'error');
    }
  };

  const refresh = (draftId?: number) => {
    queryClient.invalidateQueries({ queryKey: ['ai-drafts'] });
    // The panel's own history and diff are keyed on the draft, so without this
    // the audit trail under an open panel keeps showing the events from
    // *before* the transition the operator just made.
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
      setSelectedDraft(draft);
      const materialised = (draft.target as { materialised?: {
        kind?: string; module_ids?: number[]; announcement_id?: number;
      } })?.materialised;
      toast(
        draft.status === 'published'
          ? materialised?.kind === 'course_design'
            ? `Published — ${materialised.module_ids?.length ?? 0} module(s) created in the course, still labelled as AI-assisted.`
            : materialised?.kind === 'announcement'
              ? 'Published — the announcement is live for enrolled students.'
              : 'Published. Students can see it now, still labelled as AI-assisted.'
          : `Draft is now ${draft.status.replace('_', ' ')}.`,
        'success',
      );
      refresh(draft.id);
    },
    onError: (error) => fail(error, 'That transition was refused.'),
  });

  if (isStudent) {
    return <StudentView />;
  }

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-semibold">AI operations</h1>
        <p className="mt-1 text-sm text-neutral-600">
          Every feature is pointed at an approved model on purpose. Spend is capped before it
          happens, a dead provider is stepped over, and nothing reaches a student until a
          second person has approved it.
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

      {mayAdmin && (
        <section className="space-y-4">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
            Feature → provider
          </h2>
          <p className="text-sm text-neutral-600">
            The chain is tried in priority order. A feature with no route is refused — there is no
            implicit default, so a new feature cannot start spending against a model nobody approved
            for it.
          </p>
          {(routes.data ?? []).length === 0 ? (
            <p className="text-sm text-neutral-500">No routes configured yet.</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left text-xs uppercase text-neutral-500">
                  <th className="py-2">Feature</th>
                  <th>#</th>
                  <th>Model</th>
                  <th>Provider</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {(routes.data ?? []).map((route) => (
                  <tr key={route.id} className="border-b border-neutral-100">
                    <td className="py-2 font-medium">{route.feature}</td>
                    <td className="py-2">{route.priority}</td>
                    <td className="py-2">{route.model_display}</td>
                    <td className="py-2">{route.provider}</td>
                    <td className="py-2">{route.deployment_status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <h2 className="pt-4 text-sm font-semibold uppercase tracking-wide text-neutral-500">
            Budgets this month
          </h2>
          <p className="text-sm text-neutral-600">
            A ceiling is checked <em>before</em> the call, so a breach stops spend instead of
            reporting it afterwards. Scopes nest: a course allowance does not release the institution-wide one.
          </p>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs uppercase text-neutral-500">
                <th className="py-2">Budget</th>
                <th>Scope</th>
                <th>Used</th>
                <th>Limit</th>
                <th>Stop?</th>
                <th>Alerts</th>
              </tr>
            </thead>
            <tbody>
              {(budgets.data ?? []).map((budget) => (
                <tr key={budget.id} className="border-b border-neutral-100">
                  <td className="py-2 font-medium">{budget.name}</td>
                  <td className="py-2">{budget.scope_display}</td>
                  <td className="py-2">
                    {money(budget.spend_usd)}
                    <span className="ml-1 text-xs text-neutral-500">({budget.pct_used}%)</span>
                  </td>
                  <td className="py-2">{money(budget.limit_usd)}</td>
                  <td className="py-2">{budget.hard_stop ? 'hard stop' : 'soft'}</td>
                  <td className="py-2">
                    {budget.alerts.length === 0 ? (
                      <span className="text-neutral-400">none</span>
                    ) : (
                      budget.alerts.map((alert) => (
                        <span
                          key={`${alert.level}-${alert.created_at}`}
                          className={`mr-1 rounded px-1.5 py-0.5 text-xs ${
                            alert.level === 'blocked'
                              ? 'bg-red-100 text-red-800'
                              : 'bg-amber-100 text-amber-800'
                          }`}
                        >
                          {alert.level}
                        </span>
                      ))
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <Generators
        onRefusal={fail}
        onClearRefusal={() => setRefusal(null)}
        onCreated={() => refresh()}
      />

      <TutorThreads />

      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
          Approval desk
        </h2>
        <p className="text-sm text-neutral-600">
          A stage is entered by performing it — there is no way to set a status directly. Whoever
          asked for a draft cannot be the one who approves it.
        </p>
        {(drafts.data ?? []).length === 0 ? (
          <p className="text-sm text-neutral-500">Nothing waiting for review.</p>
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs uppercase text-neutral-500">
                <th className="py-2">Draft</th>
                <th>Kind</th>
                <th>Version</th>
                <th>Status</th>
                <th>Drafted by</th>
                <th>Visible to students?</th>
              </tr>
            </thead>
            <tbody>
              {(drafts.data ?? []).map((draft) => (
                <tr
                  key={draft.id}
                  onClick={() => setSelectedDraft(draft)}
                  className="cursor-pointer border-b border-neutral-100 hover:bg-neutral-50"
                >
                  <td className="py-2 font-medium">{draft.title}</td>
                  <td className="py-2">{draft.kind_display}</td>
                  <td className="py-2">v{draft.version}</td>
                  <td className="py-2">
                    <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[draft.status]}`}>
                      {draft.status.replace('_', ' ')}
                    </span>
                  </td>
                  <td className="py-2">{draft.model_name || '—'}</td>
                  <td className="py-2">
                    {draft.visible_to_student ? (
                      <span className="text-green-700">yes</span>
                    ) : (
                      <span className="text-neutral-400">no</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <IncidentLog incidents={incidents.data ?? []} />

      {selectedDraft && (
        <DraftPanel
          draft={selectedDraft}
          busy={transition.isPending}
          onClose={() => setSelectedDraft(null)}
          onTransition={(action, reason) =>
            transition.mutate({ id: selectedDraft.id, action, reason })
          }
          onChanged={() => refresh(selectedDraft.id)}
        />
      )}
    </div>
  );
}

// ── The generators (I9, I10) with the model selector (I11) ───────────────────

function Generators({
  onRefusal,
  onClearRefusal,
  onCreated,
}: {
  onRefusal: (error: unknown, fallback: string) => void;
  onClearRefusal: () => void;
  onCreated: () => void;
}) {
  const [offering, setOffering] = useState('');
  const [brief, setBrief] = useState('');
  const [weeks, setWeeks] = useState(6);
  const [outcomes, setOutcomes] = useState('');
  const [count, setCount] = useState(3);
  const [difficulty, setDifficulty] = useState('intermediate');
  const [bloom, setBloom] = useState<string[]>([]);
  const [feature, setFeature] = useState('course_design');

  const models = useQuery({
    queryKey: ['ai-model-options', feature],
    queryFn: async () => (await aiOperationsApi.modelOptions(feature, 2000)).data.options,
    enabled: Boolean(feature),
  });

  const { toast } = useToast();

  const generate = useMutation({
    mutationFn: async (kind: 'course' | 'assessment' | 'announcement') => {
      if (kind === 'course') {
        return (
          await aiOperationsApi.designCourse(Number(offering), brief, weeks)
        ).data;
      }
      if (kind === 'announcement') {
        return (
          await aiOperationsApi.generateAnnouncement(Number(offering), brief)
        ).data;
      }
      return (
        await aiOperationsApi.generateAssessment({
          course_offering: Number(offering),
          outcomes: outcomes.split('\n').map((o) => o.trim()).filter(Boolean),
          count,
          difficulty,
          bloom_levels: bloom.length ? bloom : undefined,
        })
      ).data;
    },
    onSuccess: (result) => {
      onClearRefusal();
      onCreated();
      toastDrafted(result);
    },
    onError: (error) => onRefusal(error, 'The generator could not produce a usable draft.'),
  });

  function toastDrafted(result: { draft: Draft; degraded?: boolean }) {
    toast(
      `Draft v${result.draft.version} created. It is not visible to anyone until it is approved and published.` +
        (result.degraded ? ' (A fallback model answered — the primary was unavailable.)' : ''),
      'success',
    );
  }

  return (
    <section className="space-y-4">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
        Generators
      </h2>
      <p className="text-sm text-neutral-600">
        All three produce a <strong>draft</strong>, never a course, question bank or posted announcement. Publishing an approved course design creates its modules and content in the course; publishing an announcement posts it. Anything the model
        returns that does not meet the rules — the wrong number of modules, a Bloom level that is not
        a Bloom level, a rubric whose weights do not add up — is refused and nothing is saved.
      </p>

      <div className="grid gap-3 sm:grid-cols-3">
        <label className="block text-sm">
          <span className="font-medium">Course offering id</span>
          <input
            type="number"
            value={offering}
            onChange={(e) => setOffering(e.target.value)}
            placeholder="e.g. 1"
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="block text-sm">
          <span className="font-medium">Weeks</span>
          <input
            type="number"
            min={1}
            max={20}
            value={weeks}
            onChange={(e) => setWeeks(Number(e.target.value))}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          />
        </label>
        <label className="block text-sm">
          <span className="font-medium">Difficulty</span>
          <select
            value={difficulty}
            onChange={(e) => setDifficulty(e.target.value)}
            className="mt-1 w-full rounded border px-2 py-1 text-sm"
          >
            {DIFFICULTIES.map((d) => (
              <option key={d} value={d}>{d}</option>
            ))}
          </select>
        </label>
      </div>

      <fieldset className="text-sm">
        <legend className="font-medium">Bloom levels</legend>
        <p className="text-xs text-neutral-600">
          Left empty, every level is allowed. Named levels are a <em>request</em>, and the
          generator still refuses a question that comes back at the wrong level — a rubric
          that quietly disagrees with its own filter is worse than no draft.
        </p>
        <div className="mt-1 flex flex-wrap gap-2">
          {BLOOM_LEVELS.map((level) => {
            const on = bloom.includes(level);
            return (
              <label
                key={level}
                className={`cursor-pointer rounded border px-2 py-1 text-xs ${
                  on ? 'border-indigo-500 bg-indigo-50 text-indigo-800' : ''
                }`}
              >
                <input
                  type="checkbox"
                  className="sr-only"
                  checked={on}
                  onChange={() =>
                    setBloom((current) =>
                      on ? current.filter((l) => l !== level) : [...current, level],
                    )
                  }
                />
                {level}
              </label>
            );
          })}
        </div>
      </fieldset>

      <label className="block text-sm">
        <span className="font-medium">Course brief</span>
        <textarea
          value={brief}
          onChange={(e) => setBrief(e.target.value)}
          rows={2}
          placeholder="A first course in programming for aviation students."
          className="mt-1 w-full rounded border px-2 py-1 text-sm"
        />
      </label>

      <label className="block text-sm">
        <span className="font-medium">Learning outcomes (one per line)</span>
        <textarea
          value={outcomes}
          onChange={(e) => setOutcomes(e.target.value)}
          rows={2}
          placeholder={'Write a recursive function\nTrace a recursive call stack'}
          className="mt-1 w-full rounded border px-2 py-1 text-sm"
        />
      </label>

      <div className="flex items-center gap-2">
        <button
          disabled={generate.isPending || !offering || !brief}
          onClick={() => generate.mutate('course')}
          className="rounded bg-indigo-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          Design a course
        </button>
        <button
          disabled={generate.isPending || !offering || !brief}
          onClick={() => generate.mutate('announcement')}
          className="rounded border px-3 py-1.5 text-sm font-medium disabled:opacity-50"
        >
          Draft an announcement
        </button>
        <button
          disabled={generate.isPending || !offering || !outcomes.trim()}
          onClick={() => generate.mutate('assessment')}
          className="rounded border px-3 py-1.5 text-sm font-medium disabled:opacity-50"
        >
          Generate {count} questions
        </button>
        <input
          type="number"
          min={1}
          max={50}
          value={count}
          onChange={(e) => setCount(Number(e.target.value))}
          className="w-16 rounded border px-2 py-1 text-sm"
          aria-label="Question count"
        />
      </div>

      <ModelPicker feature={feature} onChange={setFeature} options={models.data ?? []} />
    </section>
  );
}

/**
 * I11 — the model selector.
 *
 * It lists only the models on the feature's route, which is exactly the set the
 * engine will accept. Offering anything else would let an instructor pick a
 * model and then be refused at generate time.
 */
function ModelPicker({
  feature,
  onChange,
  options,
}: {
  feature: string;
  onChange: (f: string) => void;
  options: ModelOption[];
}) {
  return (
    <div className="rounded-lg border border-neutral-200 p-4">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">Models for this feature</h3>
        <select
          value={feature}
          onChange={(e) => onChange(e.target.value)}
          className="rounded border px-2 py-1 text-xs"
        >
          {['course_design', 'assessment_generation', 'announcement_generation', 'tutor', 'grading_feedback'].map((f) => (
            <option key={f} value={f}>{f}</option>
          ))}
        </select>
      </div>
      {options.length === 0 ? (
        <p className="mt-2 text-sm text-neutral-500">
          No model is routed for this feature, so a generation would be refused.
        </p>
      ) : (
        <ul className="mt-2 space-y-1 text-sm">
          {options.map((option) => (
            <li key={option.id} className="flex items-baseline justify-between gap-3">
              <span>
                {option.display_name}
                <span className="ml-2 text-xs text-neutral-500">{option.reason}</span>
              </span>
              <span className="whitespace-nowrap font-mono text-xs text-neutral-600">
                ≈{money(option.estimated_cost_usd)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ── The draft panel ─────────────────────────────────────────────────────────

function DraftPanel({
  draft,
  busy,
  onClose,
  onTransition,
  onChanged,
}: {
  draft: Draft;
  busy: boolean;
  onClose: () => void;
  onTransition: (action: string, reason?: string) => void;
  onChanged: () => void;
}) {
  const history = useQuery({
    queryKey: ['ai-draft-history', draft.id],
    queryFn: async () => (await aiOperationsApi.draftHistory(draft.id)).data,
  });
  const diff = useQuery({
    queryKey: ['ai-draft-diff', draft.id],
    queryFn: async () => (await aiOperationsApi.draftDiff(draft.id)).data,
    enabled: draft.version > 1,
  });
  const [reason, setReason] = useState('');
  const { toast } = useToast();
  const { user } = useAuth();

  /**
   * The pair-of-eyes rule, applied to *this* reviewer rather than to the whole
   * status.
   *
   * Disabling Approve for everyone on an in-review draft is the mirror image of
   * the bug Sprint 16 caught: it stops a legitimate second pair of eyes from
   * acting, and the note under the button then claims to be modelling a rule it
   * is not modelling. The server compares `requested_by` to the actor; so does
   * this.
   */
  const myName = user
    ? `${user.first_name ?? ''} ${user.last_name ?? ''}`.trim()
    : '';
  const isMyDraft = myName !== '' && draft.requested_by_name === myName;

  const revise = useMutation({
    mutationFn: () =>
      aiOperationsApi.reviseDraft(
        draft.id,
        { ...(draft.body as Record<string, unknown>), reviewed: true },
      ),
    onSuccess: () => {
      onChanged();
      toast('Saved as a new version. The previous one is kept.', 'success');
    },
    onError: () => toast('That revision was refused.', 'error'),
  });


  return (
    <section className="rounded-lg border-2 border-indigo-200 bg-indigo-50/40 p-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold">{draft.title}</h2>
          <p className="text-sm text-neutral-600">
            {draft.kind_display} · v{draft.version} · drafted by {draft.model_name || 'unknown model'}
          </p>
        </div>
        <button onClick={onClose} className="rounded border px-2 py-1 text-xs">
          Close
        </button>
      </div>

      <p className="mt-2 text-sm">
        <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[draft.status]}`}>
          {draft.status.replace('_', ' ')}
        </span>{' '}
        {draft.visible_to_student ? (
          <span className="text-green-700">Visible to students.</span>
        ) : (
          <span className="text-neutral-500">Not visible to any student.</span>
        )}
      </p>

      <pre className="mt-3 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-white p-3 text-xs">
        {JSON.stringify(draft.body, null, 2)}
      </pre>

      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-indigo-200 pt-3">
        {draft.status === 'draft' && (
          <button
            disabled={busy}
            onClick={() => onTransition('submit')}
            className="rounded bg-indigo-700 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
          >
            Send for review
          </button>
        )}
        {draft.status === 'in_review' && (
          <button
            disabled={busy || isMyDraft}
            title={
              isMyDraft
                ? 'You asked for this draft, so someone else must approve it.'
                : undefined
            }
            onClick={() => onTransition('approve')}
            className="rounded bg-green-700 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
          >
            Approve
          </button>
        )}
        {draft.status === 'approved' && (
          <button
            disabled={busy}
            onClick={() => onTransition('publish')}
            className="rounded bg-green-700 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
          >
            Publish to students
          </button>
        )}
        {(draft.status === 'draft' || draft.status === 'in_review') && (
          <>
            <input
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Why are you sending it back?"
              className="flex-1 rounded border px-2 py-1 text-xs"
              aria-label="Rejection reason"
            />
            <button
              disabled={busy}
              onClick={() => onTransition('reject', reason)}
              className="rounded border border-red-300 px-3 py-1.5 text-xs text-red-700 disabled:opacity-50"
            >
              Send back
            </button>
          </>
        )}
        {draft.status !== 'published' && draft.status !== 'rejected' && (
          <button
            disabled={busy || revise.isPending}
            onClick={() => revise.mutate()}
            className="rounded border px-3 py-1.5 text-xs disabled:opacity-50"
          >
            Save my edits as a new version
          </button>
        )}
      </div>

      {isMyDraft && (
        <p className="mt-2 text-xs text-neutral-600">
          <strong>Pair of eyes:</strong> the person who asked for this draft cannot be the only one
          who approves it. The server refuses the same way this button is disabled.
        </p>
      )}

      {diff.data?.changed && (
        <div className="mt-4 border-t border-indigo-200 pt-3">
          <h3 className="text-sm font-semibold">
            What changed in v{diff.data.versions[1]}
          </h3>
          <p className="text-xs text-neutral-600">
            Changed fields: {diff.data.fields_changed.join(', ')}
          </p>
          {diff.data.text_diff && (
            <pre className="mt-2 max-h-48 overflow-auto rounded bg-white p-2 text-xs">
              {diff.data.text_diff.join('\n')}
            </pre>
          )}
        </div>
      )}

      {(history.data?.versions.length ?? 0) > 1 && (
        <div className="mt-4 border-t border-indigo-200 pt-3">
          <h3 className="text-sm font-semibold">Version history</h3>
          <ul className="mt-1 space-y-1 text-xs text-neutral-700">
            {(history.data?.versions ?? []).map((version) => (
              <li key={version.id}>
                v{version.version} — {version.status.replace('_', ' ')}
                {version.latest ? ' (current)' : ''} · asked for by {version.requested_by_name || '—'}
              </li>
            ))}
          </ul>
        </div>
      )}

      {(history.data?.events.length ?? 0) > 0 && (
        <div className="mt-4 border-t border-indigo-200 pt-3">
          <h3 className="text-sm font-semibold">Audit</h3>
          <ul className="mt-1 space-y-1 text-xs text-neutral-700">
            {(history.data?.events ?? []).map((event) => (
              <li key={event.id}>
                <span className="font-mono">{when(event.created_at)}</span> —{' '}
                {event.action}
                {event.action === 'refused' && event.code
                  ? ` (${event.code})`
                  : ''}{' '}
                {event.actor_name && `by ${event.actor_name}`}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

// ── Instructor visibility into the tutor ─────────────────────────────────────

/**
 * Task 4's other half: the instructor's view of what the tutor has been doing.
 *
 * A **summary**, not a transcript dump. "What did this student ask and what did
 * we tell them" is the question, and it is one a thread answers — but a list of
 * four hundred transcripts is not review, it is a data dump. The number that
 * earns its place here is `blocked_count`: a spike in refusals is how a
 * cohort-wide problem (their material has a hole, or they have misunderstood
 * what the tutor is for) becomes visible before term-end.
 */
function TutorThreads() {
  const [offering, setOffering] = useState('');
  const [openThread, setOpenThread] = useState<number | null>(null);

  const threads = useQuery({
    queryKey: ['ai-tutor-threads', offering],
    queryFn: async () =>
      (await aiOperationsApi.tutorThreads(Number(offering))).data,
    enabled: offering !== '',
    retry: false,
  });

  const transcript = useQuery({
    queryKey: ['ai-tutor-thread', openThread],
    queryFn: async () =>
      (await aiOperationsApi.tutorTranscript(openThread as number)).data.messages,
    enabled: openThread !== null,
  });

  return (
    <section className="space-y-3">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
        Tutor conversations
      </h2>
      <p className="text-sm text-neutral-600">
        Threads, not transcripts. A refusal is stored as a turn, so a cohort asking for their
        essays to be written shows up here as a rising blocked count rather than as nothing.
      </p>
      <input
        type="number"
        value={offering}
        onChange={(e) => setOffering(e.target.value)}
        placeholder="Course offering id"
        aria-label="Course offering id for tutor threads"
        className="w-48 rounded border px-2 py-1 text-sm"
      />

      {offering !== '' && threads.isError && (
        <p className="text-sm text-amber-800">
          {asRefusal(threads.error).detail}
        </p>
      )}

      {threads.data && threads.data.threads.length === 0 && (
        <p className="text-sm text-neutral-500">No conversations for this course yet.</p>
      )}

      {threads.data && threads.data.threads.length > 0 && (
        <>
          {threads.data.guardrails.total_blocked > 0 && (
            <p className="rounded bg-amber-50 px-3 py-2 text-sm text-amber-900">
              {threads.data.guardrails.total_blocked} question
              {threads.data.guardrails.total_blocked === 1 ? '' : 's'} declined:{' '}
              {Object.entries(threads.data.guardrails.by_guardrail)
                .map(([k, v]) => `${k} ×${v}`)
                .join(', ')}
              .
            </p>
          )}
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-xs uppercase text-neutral-500">
                <th className="py-2">Student</th>
                <th>Started on</th>
                <th>Turns</th>
                <th>Declined</th>
                <th>Reviewed</th>
              </tr>
            </thead>
            <tbody>
              {threads.data.threads.map((thread) => (
                <tr
                  key={thread.conversation_id}
                  onClick={() =>
                    setOpenThread(
                      openThread === thread.conversation_id ? null : thread.conversation_id,
                    )
                  }
                  className="cursor-pointer border-b border-neutral-100 hover:bg-neutral-50"
                >
                  <td className="py-2 font-medium">{thread.student_name}</td>
                  <td className="py-2">{thread.title || '—'}</td>
                  <td className="py-2">{thread.message_count}</td>
                  <td className="py-2">
                    {thread.blocked_count > 0 ? (
                      <span className="text-amber-700">{thread.blocked_count}</span>
                    ) : (
                      <span className="text-neutral-400">0</span>
                    )}
                  </td>
                  <td className="py-2">{thread.reviewed ? 'yes' : 'not yet'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {openThread !== null && transcript.data && (
        <div className="rounded-lg border-2 border-amber-200 bg-amber-50/40 p-4">
          <h3 className="text-sm font-semibold">Transcript</h3>
          <ul className="mt-2 space-y-2 text-sm">
            {transcript.data.map((message) => (
              <li
                key={message.id}
                className={`max-w-2xl rounded p-2 ${
                  message.blocked ? 'bg-amber-100' : 'bg-white'
                }`}
              >
                <span className="text-xs uppercase text-neutral-500">
                  {message.role}
                  {message.blocked ? ` · declined (${message.guardrail})` : ''}
                  {message.was_redacted ? ' · PII redacted' : ''}
                  {message.degraded ? ' · fallback model' : ''}
                </span>
                <p className="mt-1">{message.body}</p>
                {message.citations.length > 0 && (
                  <p className="mt-1 text-xs text-neutral-600">
                    From: {message.citations.map((c) => c.title).join(', ')}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

// ── Incidents ───────────────────────────────────────────────────────────────

function IncidentLog({ incidents }: { incidents: Incident[] }) {
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
        Provider incidents
      </h2>
      <p className="text-sm text-neutral-600">
        Every failed attempt is recorded, including the one where the whole chain was gone and the
        request was refused rather than answered from somewhere cheaper.
      </p>
      {incidents.length === 0 ? (
        <p className="text-sm text-neutral-500">Nothing has failed.</p>
      ) : (
        <ul className="space-y-2">
          {incidents.map((incident) => (
            <li key={incident.id} className="rounded border border-neutral-200 p-3 text-sm">
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-medium">
                  {incident.feature} — {incident.provider}/{incident.model_id}
                </span>
                <span
                  className={`rounded px-2 py-0.5 text-xs ${
                    incident.all_providers_down
                      ? 'bg-red-100 text-red-800'
                      : 'bg-amber-100 text-amber-800'
                  }`}
                >
                  {incident.all_providers_down
                    ? 'request refused'
                    : incident.served_by
                      ? `served by ${incident.served_by}`
                      : 'not resolved'}
                </span>
              </div>
              <p className="mt-1 text-xs text-neutral-600">{incident.error}</p>
              {incident.attempted_chain.length > 0 && (
                <ol className="mt-1 list-inside list-decimal text-xs text-neutral-500">
                  {incident.attempted_chain.map((step) => (
                    <li key={step}>{step}</li>
                  ))}
                </ol>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ── The student view ────────────────────────────────────────────────────────

/**
 * A student's page is deliberately short.
 *
 * There is no approval desk, no budget table and no incident log here — not
 * hidden behind CSS, absent from the component tree — because a student has no
 * legitimate need for them and every extra surface is one more thing to leak.
 */
function StudentView() {
  const [offering, setOffering] = useState('');
  const [question, setQuestion] = useState('');
  const [conversation, setConversation] = useState<number | undefined>();
  const [transcript, setTranscript] = useState<
    { id: number; role: string; body: string; blocked: boolean; citations: { title: string }[] }[]
  >([]);
  const { toast } = useToast();

  const ask = useMutation({
    mutationFn: () =>
      aiOperationsApi.askTutor(Number(offering), question, conversation).then((r) => r.data),
    onSuccess: ({ conversation_id, answer }) => {
      setConversation(conversation_id);
      setTranscript((current) => [
        ...current,
        { id: answer.id, role: 'student', body: question, blocked: false, citations: [] },
        {
          id: answer.id,
          role: 'assistant',
          body: answer.body,
          blocked: answer.blocked,
          citations: answer.citations,
        },
      ]);
      setQuestion('');
    },
    onError: (error) => {
      const parsed = asRefusal(error);
      toast(parsed.detail, 'error');
    },
  });

  const published = useQuery({
    queryKey: ['ai-visible-content'],
    queryFn: async () => (await aiOperationsApi.visibleContent('')).data.items,
  });

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Ask the tutor</h1>
        <p className="mt-1 text-sm text-neutral-600">
          It answers from your own course material and says so when it has nothing. It will not write
          the work you are assessed on.
        </p>
      </header>

      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm">
          <span className="font-medium">Course offering id</span>
          <input
            type="number"
            value={offering}
            onChange={(e) => setOffering(e.target.value)}
            className="ml-2 w-24 rounded border px-2 py-1"
          />
        </label>
      </div>

      <div className="space-y-2">
        {transcript.map((message, index) => (
          <div
            key={`${message.id}-${index}`}
            className={`max-w-2xl rounded-lg p-3 text-sm ${
              message.role === 'student'
                ? 'ml-auto bg-indigo-700 text-white'
                : message.blocked
                  ? 'bg-amber-50 text-amber-900'
                  : 'bg-neutral-100'
            }`}
          >
            <p>{message.body}</p>
            {message.citations.length > 0 && (
              <p className="mt-2 text-xs opacity-80">
                From your material: {message.citations.map((c) => c.title).join(', ')}
              </p>
            )}
          </div>
        ))}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          ask.mutate();
        }}
        className="flex gap-2"
      >
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="What is a recursive function?"
          className="flex-1 rounded border px-3 py-2 text-sm"
        />
        <button
          type="submit"
          disabled={ask.isPending || !offering || question.trim().length < 4}
          className="rounded bg-indigo-700 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
        >
          Ask
        </button>
      </form>

      <section>
        <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
          Published for your courses
        </h2>
        <p className="mt-1 text-sm text-neutral-600">
          Everything here was written with AI and approved by a person before you saw it.
        </p>
        {(published.data ?? []).length === 0 ? (
          <p className="mt-2 text-sm text-neutral-500">Nothing published yet.</p>
        ) : (
          <ul className="mt-2 space-y-2">
            {(published.data ?? []).map((item) => (
              <li key={item.id} className="rounded border border-neutral-200 p-3 text-sm">
                <p className="font-medium">{item.title}</p>
                <p className="mt-1 text-xs text-neutral-500">
                  Drafted by {item.model_name || 'an AI model'}
                  {item.approved_by ? `, approved by ${item.approved_by}` : ''}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}