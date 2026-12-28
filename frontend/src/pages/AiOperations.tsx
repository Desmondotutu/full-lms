/**
 * AI operations page (Phase 3, Sprint 18).
 *
 * One audience since the 28 Dec 2026 ruling: **administrators**
 * (institution_admin, platform_admin, ai_administrator, or an explicit
 * ai.audit.view / ai.providers.manage grant). Routing, budgets,
 * incidents and the whole approval desk live here and nowhere else.
 * Instructors keep the generate → submit → approve → publish drawer
 * inside course creation (their own drafts only); students keep the
 * tutor inside their courses. Neither reaches this page — the route
 * guard and the API both refuse, rather than hiding buttons.
 *
 * The two rules this page exists to make visible:
 *
 * 1. **Nothing here is published by generating.** Generating produces a draft.
 *    A draft must be approved and then published before a student sees it;
 *    the requester may approve and publish their own draft (27 Dec 2026
 *    ruling), and the audit trail records who approved — self-approval
 *    included. The server enforces the stages, so this is presentation
 *    of a rule, not the rule.
 * 2. **A refused generation shows its reason.** The amber panel carries the
 *    plain-language detail and what to do next — never the raw refusal code,
 *    which means nothing to the person reading it — and the model's own
 *    rejected reply is shown verbatim underneath. "The AI got this wrong" is
 *    only actionable if you can see what it said.
 *
 * Empty, loading and failed are three different states on this page and are
 * rendered as such: an unconfigured install (no routes, no budgets) must say
 * so honestly instead of looking like a working system with no data yet.
 */
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useToast } from '@/hooks/useToast';
import { useRoles } from '@/hooks/useRoles';
import { useAuth } from '@/hooks/useAuth';
import { OfferingPicker } from '@/components/OfferingPicker';
import {
  aiOperationsApi,
  asRefusal,
  isOutage,
  isPermissionRefusal,
  type BudgetAlert,
  type Draft,
  type DraftStatus,
  type Incident,
  type ModelOption,
  type Refusal,
} from '@/api/aiOperations';
import { RefusalNotice } from '@/components/ai/RefusalNotice';
import {
  AI_INFRASTRUCTURE_PATH,
  refusalGuidanceKey,
} from '@/components/ai/aiRefusal';

/** `course_design` → `course design`: feature keys are not display text. */
function featureLabel(feature: string): string {
  return feature.replace(/_/g, ' ');
}

/**
 * Loading / error / content for one section, kept distinct: rendering
 * `data ?? []` made a 403, a slow network and a genuinely empty install look
 * identical, which is how an unconfigured system passed for a working one.
 */
function SectionState({
  isLoading,
  isError,
  onRetry,
  loadingText,
  errorText,
  children,
}: {
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  loadingText: string;
  errorText: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  if (isLoading) {
    return <p className="text-sm text-neutral-500">{loadingText}</p>;
  }
  if (isError) {
    return (
      <p className="text-sm text-red-700">
        {errorText}{' '}
        <button type="button" className="font-medium underline" onClick={onRetry}>
          {t('common.retry')}
        </button>
      </p>
    );
  }
  return <>{children}</>;
}

/** Honest empty state: what is missing, what it means, where to fix it. */
function EmptyState({
  title,
  body,
  showConfigureLink,
}: {
  title: string;
  body: string;
  showConfigureLink?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="rounded-lg border border-dashed border-neutral-300 bg-neutral-50 p-4">
      <p className="text-sm font-medium text-neutral-800">{title}</p>
      <p className="mt-1 text-sm text-neutral-600">{body}</p>
      {showConfigureLink && (
        <Link
          to={AI_INFRASTRUCTURE_PATH}
          className="mt-2 inline-block text-sm font-medium text-indigo-700 underline"
        >
          {t('aiOps.routes.configureLink')}
        </Link>
      )}
    </div>
  );
}

/**
 * Budget alerts grouped by level with a count, messages on the tooltip.
 * The old pills had no flex/gap, so their text concatenated into
 * "warningblockedwarningblocked" for anything reading textContent.
 */
function BudgetAlerts({ alerts }: { alerts: BudgetAlert[] }) {
  const { t } = useTranslation();
  if (alerts.length === 0) {
    return <span className="text-neutral-400">none</span>;
  }
  const groups = (['blocked', 'warning'] as const)
    .map((level) => ({
      level,
      items: alerts.filter((alert) => alert.level === level),
    }))
    .filter((group) => group.items.length > 0);
  return (
    <span className="flex flex-wrap gap-1">
      {groups.map(({ level, items }) => (
        <span
          key={level}
          title={items.map((alert) => alert.message).filter(Boolean).join('\n')}
          className={`rounded px-1.5 py-0.5 text-xs ${
            level === 'blocked'
              ? 'bg-red-100 text-red-800'
              : 'bg-amber-100 text-amber-800'
          }`}
        >
          {level === 'blocked'
            ? t('aiOps.budgets.alertBlocked')
            : t('aiOps.budgets.alertWarning')}
          {items.length > 1 ? ` ×${items.length}` : ''}
        </span>
      ))}
    </span>
  );
}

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
  const { t } = useTranslation();
  const { roles, hasPermission, hasAnyPermission } = useRoles();
  const { toast } = useToast();
  // Defence in depth: the route guard already refuses students, but if
  // it ever loosens, a student still gets only the student view.
  const isStudent = roles.includes('student') && !roles.some((r) =>
    ['institution_admin', 'platform_admin', 'ai_administrator'].includes(r),
  ) && !hasAnyPermission(['ai.audit.view', 'ai.providers.manage']);
  const queryClient = useQueryClient();

  const mayOversee = hasAnyPermission(['ai.audit.view', 'ai.providers.manage']);
  const mayAdmin = hasAnyPermission(['ai.providers.manage', 'ai.budget.manage']);
  const mayReadIncidents = hasPermission('ai.audit.view');

  const [selectedDraft, setSelectedDraft] = useState<Draft | null>(null);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  // One course selection shared by the generators and the tutor threads, so
  // the two sections can never silently talk about different courses.
  const [offeringId, setOfferingId] = useState<number | null>(null);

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
    enabled: mayReadIncidents,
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

  // Header claims must match the configured state (28 Dec 2026 live check:
  // the page claimed capped spend and provider failover while no budgets
  // and no fallback routes existed). Only admins load routes/budgets, so
  // only they get state-specific sentences; everyone else gets the
  // design-level description, which is true by construction.
  const routeRows = routes.data ?? [];
  const budgetRows = budgets.data ?? [];
  const routesKnown = mayAdmin && routes.isSuccess;
  const budgetsKnown = mayAdmin && budgets.isSuccess;
  const hasFallback = routeRows.some(
    (route) =>
      route.is_active &&
      routeRows.filter((r) => r.feature === route.feature && r.is_active)
        .length > 1,
  );
  const headerSentences: string[] = [];
  if (routesKnown && routeRows.length === 0) {
    headerSentences.push(t('aiOps.header.unrouted'));
  } else {
    headerSentences.push(t('aiOps.header.intro'));
    if (budgetsKnown) {
      headerSentences.push(
        budgetRows.length > 0
          ? t('aiOps.header.capped')
          : t('aiOps.header.uncapped'),
      );
    }
    if (routesKnown && routeRows.length > 0) {
      headerSentences.push(
        hasFallback
          ? t('aiOps.header.fallback')
          : t('aiOps.header.noFallback'),
      );
    }
  }
  headerSentences.push(t('aiOps.header.approval'));

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-semibold">AI operations</h1>
        <p className="mt-1 text-sm text-neutral-600">
          {headerSentences.join(' ')}
        </p>
      </header>

      {refusal && <RefusalNotice refusal={refusal} />}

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
          <SectionState
            isLoading={routes.isLoading}
            isError={routes.isError}
            onRetry={() => routes.refetch()}
            loadingText={t('aiOps.routes.loading')}
            errorText={t('aiOps.routes.loadError')}
          >
            {(routes.data ?? []).length === 0 ? (
              <EmptyState
                title={t('aiOps.routes.emptyTitle')}
                body={t('aiOps.routes.emptyBody')}
                showConfigureLink
              />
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
                      <td className="py-2 font-medium">{featureLabel(route.feature)}</td>
                      <td className="py-2">{route.priority}</td>
                      <td className="py-2">{route.model_display}</td>
                      <td className="py-2">{route.provider}</td>
                      <td className="py-2">{route.deployment_status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </SectionState>

          <h2 className="pt-4 text-sm font-semibold uppercase tracking-wide text-neutral-500">
            Budgets this month
          </h2>
          <p className="text-sm text-neutral-600">
            A ceiling is checked <em>before</em> the call, so a breach stops spend instead of
            reporting it afterwards. Scopes nest: a course allowance does not release the institution-wide one.
          </p>
          <SectionState
            isLoading={budgets.isLoading}
            isError={budgets.isError}
            onRetry={() => budgets.refetch()}
            loadingText={t('aiOps.budgets.loading')}
            errorText={t('aiOps.budgets.loadError')}
          >
            {(budgets.data ?? []).length === 0 ? (
              <EmptyState
                title={t('aiOps.budgets.emptyTitle')}
                body={
                  // Never claim generation cannot run while routes above
                  // show it can (28 Dec 2026 live check).
                  routesKnown && routeRows.length > 0
                    ? t('aiOps.budgets.emptyBodyRouted')
                    : routesKnown
                      ? t('aiOps.budgets.emptyBodyUnrouted')
                      : t('aiOps.budgets.emptyBody')
                }
                showConfigureLink
              />
            ) : (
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
                        <BudgetAlerts alerts={budget.alerts} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </SectionState>
        </section>
      )}

      <Generators
        routedFeatures={
          routesKnown
            ? [...new Set(routeRows.filter((r) => r.is_active).map((r) => r.feature))]
            : null
        }
        offeringId={offeringId}
        onOfferingChange={setOfferingId}
        onRefusal={fail}
        onClearRefusal={() => setRefusal(null)}
        onCreated={() => refresh()}
      />

      <TutorThreads offeringId={offeringId} onOfferingChange={setOfferingId} />

      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
          Approval desk
        </h2>
        <p className="text-sm text-neutral-600">
          A stage is entered by performing it — there is no way to set a status directly. You may
          approve and publish your own drafts; the audit trail records who approved.
        </p>
        <SectionState
          isLoading={drafts.isLoading}
          isError={drafts.isError}
          onRetry={() => drafts.refetch()}
          loadingText={t('aiOps.drafts.loading')}
          errorText={t('aiOps.drafts.loadError')}
        >
        {(drafts.data ?? []).length === 0 ? (
          <p className="text-sm text-neutral-500">{t('aiOps.drafts.empty')}</p>
        ) : (
          <>
            <DraftDeskTable
              heading={t('aiOps.drafts.waitingHeading')}
              drafts={(drafts.data ?? []).filter(
                (d) => d.status !== 'published' && d.status !== 'rejected',
              )}
              onSelect={setSelectedDraft}
            />
            <DraftDeskTable
              heading={t('aiOps.drafts.closedHeading')}
              drafts={(drafts.data ?? []).filter(
                (d) => d.status === 'published' || d.status === 'rejected',
              )}
              onSelect={setSelectedDraft}
            />
          </>
        )}
        </SectionState>
      </section>

      <IncidentLog
        incidents={incidents.data ?? []}
        isLoading={incidents.isLoading}
        isError={incidents.isError}
        onRetry={() => incidents.refetch()}
      />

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

/**
 * One approval-desk table (waiting vs published/closed).
 *
 * Rows carry course, creation time and requester — draft titles are often
 * generic ("Assessment — 1 outcome(s)"), and without that context two
 * drafts from different courses were indistinguishable, with "Drafted by"
 * naming the model instead of the person who asked (28 Dec 2026 check).
 */
function DraftDeskTable({
  heading,
  drafts,
  onSelect,
}: {
  heading: string;
  drafts: Draft[];
  onSelect: (draft: Draft) => void;
}) {
  const { t } = useTranslation();
  if (drafts.length === 0) return null;
  return (
    <div>
      <h3 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
        {heading}
      </h3>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b text-left text-xs uppercase text-neutral-500">
            <th className="py-2">{t('aiOps.drafts.colDraft')}</th>
            <th>{t('aiOps.drafts.colKind')}</th>
            <th>{t('aiOps.drafts.colVersion')}</th>
            <th>{t('aiOps.drafts.colStatus')}</th>
            <th>{t('aiOps.drafts.colRequestedBy')}</th>
            <th>{t('aiOps.drafts.colVisible')}</th>
          </tr>
        </thead>
        <tbody>
          {drafts.map((draft) => (
            <tr
              key={draft.id}
              onClick={() => onSelect(draft)}
              className="cursor-pointer border-b border-neutral-100 hover:bg-neutral-50"
            >
              <td className="py-2">
                <span className="font-medium">{draft.title}</span>
                <span className="block text-xs text-neutral-500">
                  {[draft.course_offering_label, when(draft.created_at)]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </td>
              <td className="py-2">{draft.kind_display}</td>
              <td className="py-2">v{draft.version}</td>
              <td className="py-2">
                <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[draft.status]}`}>
                  {draft.status.replace('_', ' ')}
                </span>
              </td>
              <td className="py-2">
                {draft.requested_by_name || '—'}
                {draft.model_name && (
                  <span className="block text-xs text-neutral-500">
                    {t('aiOps.drafts.viaModel', { model: draft.model_name })}
                  </span>
                )}
              </td>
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
    </div>
  );
}

// ── The generators (I9, I10) with the model selector (I11) ───────────────────

/** Generator kind → the AI feature whose route decides if it can run. */
const GENERATOR_FEATURES = {
  course: 'course_design',
  announcement: 'announcement_generation',
  assessment: 'assessment_generation',
} as const;

function Generators({
  routedFeatures,
  offeringId,
  onOfferingChange,
  onRefusal,
  onClearRefusal,
  onCreated,
}: {
  /** Features with an active route, when route state is known (admins);
   *  null when unknown — the model tabs then stay unfiltered and the
   *  per-feature empty state carries the honesty. */
  routedFeatures: string[] | null;
  offeringId: number | null;
  onOfferingChange: (offeringId: number | null) => void;
  onRefusal: (error: unknown, fallback: string) => void;
  onClearRefusal: () => void;
  onCreated: () => void;
}) {
  const { t } = useTranslation();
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

  // Precheck each generator's own feature, not just the one the model picker
  // happens to be showing: a button that can only be refused (no model
  // routed) is disabled up front, with the setup message below.
  const courseModels = useQuery({
    queryKey: ['ai-model-options', GENERATOR_FEATURES.course],
    queryFn: async () =>
      (await aiOperationsApi.modelOptions(GENERATOR_FEATURES.course, 2000)).data.options,
  });
  const announcementModels = useQuery({
    queryKey: ['ai-model-options', GENERATOR_FEATURES.announcement],
    queryFn: async () =>
      (await aiOperationsApi.modelOptions(GENERATOR_FEATURES.announcement, 2000)).data
        .options,
  });
  const assessmentModels = useQuery({
    queryKey: ['ai-model-options', GENERATOR_FEATURES.assessment],
    queryFn: async () =>
      (await aiOperationsApi.modelOptions(GENERATOR_FEATURES.assessment, 2000)).data
        .options,
  });
  // Only a loaded, empty answer means "not set up". While loading — or if the
  // precheck itself failed — the button stays usable and the server's refusal
  // (humanised above) remains the authority.
  const unrouted = (
    [
      [GENERATOR_FEATURES.course, courseModels],
      [GENERATOR_FEATURES.announcement, announcementModels],
      [GENERATOR_FEATURES.assessment, assessmentModels],
    ] as const
  )
    .filter(([, query]) => query.isSuccess && (query.data ?? []).length === 0)
    .map(([generatorFeature]) => generatorFeature);
  const isUnrouted = (kind: keyof typeof GENERATOR_FEATURES) =>
    unrouted.includes(GENERATOR_FEATURES[kind]);

  const { toast } = useToast();

  const generate = useMutation({
    mutationFn: async (kind: 'course' | 'assessment' | 'announcement') => {
      if (offeringId === null) throw new Error('No course selected.');
      if (kind === 'course') {
        return (await aiOperationsApi.designCourse(offeringId, brief, weeks)).data;
      }
      if (kind === 'announcement') {
        return (await aiOperationsApi.generateAnnouncement(offeringId, brief)).data;
      }
      return (
        await aiOperationsApi.generateAssessment({
          course_offering: offeringId,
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
        <OfferingPicker value={offeringId} onChange={onOfferingChange} scope="teach" />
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

      {unrouted.length > 0 && (
        <p className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          {t('aiOps.generators.setupNeeded', {
            features: unrouted.map(featureLabel).join(', '),
          })}{' '}
          <Link to={AI_INFRASTRUCTURE_PATH} className="font-medium underline">
            {t('aiOps.routes.configureLink')}
          </Link>
        </p>
      )}

      <div className="flex items-center gap-2">
        <button
          disabled={
            generate.isPending || offeringId === null || !brief || isUnrouted('course')
          }
          onClick={() => generate.mutate('course')}
          className="rounded bg-indigo-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          Design a course
        </button>
        <button
          disabled={
            generate.isPending ||
            offeringId === null ||
            !brief ||
            isUnrouted('announcement')
          }
          onClick={() => generate.mutate('announcement')}
          className="rounded border px-3 py-1.5 text-sm font-medium disabled:opacity-50"
        >
          Draft an announcement
        </button>
        <button
          disabled={
            generate.isPending ||
            offeringId === null ||
            !outcomes.trim() ||
            isUnrouted('assessment')
          }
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

      <ModelPicker
        routedFeatures={routedFeatures}
        feature={feature}
        onChange={setFeature}
        options={models.data ?? []}
        isLoading={models.isLoading}
        isError={models.isError}
        onRetry={() => models.refetch()}
      />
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
  routedFeatures,
  feature,
  onChange,
  options,
  isLoading,
  isError,
  onRetry,
}: {
  routedFeatures: string[] | null;
  feature: string;
  onChange: (f: string) => void;
  options: ModelOption[];
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="rounded-lg border border-neutral-200 p-4">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">Models for this feature</h3>
        <select
          value={feature}
          onChange={(e) => onChange(e.target.value)}
          className="rounded border px-2 py-1 text-xs"
        >
          {['course_design', 'assessment_generation', 'announcement_generation', 'tutor', 'grading_feedback']
            .filter(
              (f) =>
                routedFeatures === null ||
                routedFeatures.includes(f) ||
                f === feature,
            )
            .map((f) => (
              <option key={f} value={f}>
                {featureLabel(f)}
                {routedFeatures !== null && !routedFeatures.includes(f)
                  ? ` (${t('aiOps.models.noRoute')})`
                  : ''}
              </option>
            ))}
        </select>
      </div>
      {isLoading ? (
        <p className="mt-2 text-sm text-neutral-500">{t('aiOps.models.loading')}</p>
      ) : isError ? (
        <p className="mt-2 text-sm text-red-700">
          {t('aiOps.models.loadError')}{' '}
          <button type="button" className="font-medium underline" onClick={onRetry}>
            {t('common.retry')}
          </button>
        </p>
      ) : options.length === 0 ? (
        <p className="mt-2 text-sm text-neutral-500">{t('aiOps.models.empty')}</p>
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
   * Whether this draft is the viewer's own — used only for the note under
   * the actions. Self-approval is allowed (27 Dec 2026 ruling), so this
   * never disables a button; it just tells the requester the audit trail
   * will record their approval.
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
            disabled={busy}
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

      {isMyDraft && draft.status !== 'published' && draft.status !== 'rejected' && (
        <p className="mt-2 text-xs text-neutral-600">
          <strong>Your draft:</strong> you may approve and publish it yourself. The audit trail
          records who approved, self-approval included.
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
                {event.action.replace(/_/g, ' ')}
                {event.action === 'refused' && event.detail
                  ? `: ${event.detail}`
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
function TutorThreads({
  offeringId,
  onOfferingChange,
}: {
  offeringId: number | null;
  onOfferingChange: (offeringId: number | null) => void;
}) {
  const { t } = useTranslation();
  const [openThread, setOpenThread] = useState<number | null>(null);

  const threads = useQuery({
    queryKey: ['ai-tutor-threads', offeringId],
    queryFn: async () =>
      (await aiOperationsApi.tutorThreads(offeringId as number)).data,
    enabled: offeringId !== null,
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
      <div className="max-w-md">
        <OfferingPicker value={offeringId} onChange={onOfferingChange} scope="teach" />
      </div>

      {offeringId === null && (
        <p className="text-sm text-neutral-500">{t('aiOps.tutor.pickCourse')}</p>
      )}

      {offeringId !== null && threads.isLoading && (
        <p className="text-sm text-neutral-500">{t('aiOps.tutor.loading')}</p>
      )}

      {offeringId !== null && threads.isError && (
        <p className="text-sm text-amber-800">
          {asRefusal(threads.error).detail}{' '}
          <button
            type="button"
            className="font-medium underline"
            onClick={() => threads.refetch()}
          >
            {t('common.retry')}
          </button>
        </p>
      )}

      {threads.data && threads.data.threads.length === 0 && (
        <p className="text-sm text-neutral-500">{t('aiOps.tutor.empty')}</p>
      )}

      {threads.data && threads.data.threads.length > 0 && (
        <>
          {threads.data.guardrails.total_blocked > 0 && (
            <p className="rounded bg-amber-50 px-3 py-2 text-sm text-amber-900">
              {threads.data.guardrails.total_blocked} question
              {threads.data.guardrails.total_blocked === 1 ? '' : 's'} declined:{' '}
              {Object.entries(threads.data.guardrails.by_guardrail)
                .map(([k, v]) => `${k.replace(/_/g, ' ')} ×${v}`)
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
                  {message.blocked
                    ? ` · declined (${message.guardrail.replace(/_/g, ' ')})`
                    : ''}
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

function IncidentLog({
  incidents,
  isLoading,
  isError,
  onRetry,
}: {
  incidents: Incident[];
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
        Provider incidents
      </h2>
      <p className="text-sm text-neutral-600">
        Every failed attempt is recorded, including the one where the whole chain was gone and the
        request was refused rather than answered from somewhere cheaper.
      </p>
      <SectionState
        isLoading={isLoading}
        isError={isError}
        onRetry={onRetry}
        loadingText={t('aiOps.incidents.loading')}
        errorText={t('aiOps.incidents.loadError')}
      >
      {incidents.length === 0 ? (
        <p className="text-sm text-neutral-500">{t('aiOps.incidents.empty')}</p>
      ) : (
        <ul className="space-y-2">
          {incidents.map((incident) => {
            // A served-but-unusable reply (empty_reply, not_json, …) is
            // neither "request refused" (the provider answered) nor
            // "served by" (nothing usable was served) — say which it was.
            const unusable =
              /^(empty_reply|not_json|truncated_json|missing_keys|wrong_count):/.test(
                incident.error,
              );
            return (
            <li key={incident.id} className="rounded border border-neutral-200 p-3 text-sm">
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-medium">
                  {featureLabel(incident.feature)} — {incident.provider}/{incident.model_id}
                  <span className="ml-2 text-xs font-normal text-neutral-500">
                    {when(incident.created_at)}
                  </span>
                </span>
                <span
                  className={`rounded px-2 py-0.5 text-xs ${
                    incident.all_providers_down
                      ? 'bg-red-100 text-red-800'
                      : 'bg-amber-100 text-amber-800'
                  }`}
                >
                  {incident.all_providers_down
                    ? t('aiOps.incidents.refused')
                    : unusable
                      ? t('aiOps.incidents.unusable')
                      : incident.served_by
                        ? t('aiOps.incidents.servedBy', {
                            model: incident.served_by,
                          })
                        : t('aiOps.incidents.notResolved')}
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
            );
          })}
        </ul>
      )}
      </SectionState>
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
  const { t } = useTranslation();
  const [offeringId, setOfferingId] = useState<number | null>(null);
  const [question, setQuestion] = useState('');
  const [conversation, setConversation] = useState<number | undefined>();
  const [transcript, setTranscript] = useState<
    { id: number; role: string; body: string; blocked: boolean; citations: { title: string }[] }[]
  >([]);
  const { toast } = useToast();

  const ask = useMutation({
    mutationFn: () => {
      if (offeringId === null) throw new Error('No course selected.');
      return aiOperationsApi
        .askTutor(offeringId, question, conversation)
        .then((r) => r.data);
    },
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
      const guidanceKey = refusalGuidanceKey(parsed.code);
      toast(
        guidanceKey ? `${parsed.detail} ${t(guidanceKey)}` : parsed.detail,
        'error',
      );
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

      <div className="max-w-md">
        <OfferingPicker
          value={offeringId}
          onChange={(id) => {
            // A conversation belongs to one course; carrying its id into
            // another course would only earn a refusal.
            setOfferingId(id);
            setConversation(undefined);
            setTranscript([]);
          }}
          scope="member"
        />
        {offeringId === null && (
          <p className="mt-1 text-sm text-neutral-500">{t('aiOps.student.pickCourse')}</p>
        )}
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
          disabled={ask.isPending || offeringId === null || question.trim().length < 4}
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
        <div className="mt-2">
          <SectionState
            isLoading={published.isLoading}
            isError={published.isError}
            onRetry={() => published.refetch()}
            loadingText={t('aiOps.student.publishedLoading')}
            errorText={t('aiOps.student.publishedLoadError')}
          >
            {(published.data ?? []).length === 0 ? (
              <p className="text-sm text-neutral-500">
                {t('aiOps.student.publishedEmpty')}
              </p>
            ) : (
              <ul className="space-y-2">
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
          </SectionState>
        </div>
      </section>
    </div>
  );
}