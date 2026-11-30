/**
 * Compliance & Licensing (Phase 2, Sprint 11 — QMS/SMS + certification).
 *
 * Four surfaces the compliance officer works from:
 * - **Corrective actions** — the workflow, with the action buttons
 *   rendered from the API's `allowed_transitions`, so the UI can never
 *   offer a move the server will refuse. Evidence is captured inline;
 *   a refusal (409) is explained, not swallowed.
 * - **Safety risk register** — hazard, likelihood × severity band,
 *   controls and residual rating, with the register health line.
 * - **Currency** — a pilot's licences, medicals, ratings and proficiency
 *   checks with one state each, plus the expiry alert scan (dry run first).
 * - **Part-IS coverage** — the requirement catalogue, the coverage meter,
 *   and attaching/verifying evidence.
 *
 * Presentation only: every write is re-gated server-side (schedule.manage
 * or audit.export, plus the chief flight instructor).
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  asQmsRefusal,
  complianceApi,
  REFUSAL_HEADLINE,
  type ComplianceCoverage,
  type CorrectiveAction,
  type CorrectiveActionStatus,
  type CurrencyReport,
  type QmsRefusal,
  type RiskSummary,
  type SafetyRisk,
  type SchedulePerson,
} from '@/api/compliance';
import { unpackList } from '@/api/pagination';
import { ComplianceAuditTab } from '@/pages/ComplianceAuditTab';
import { useRoles } from '@/hooks/useRoles';
import { useAuth } from '@/hooks/useAuth';
import { useToast } from '@/hooks/useToast';

type Tab = 'actions' | 'risks' | 'currency' | 'coverage' | 'audit';

const ACTION_STYLE: Record<CorrectiveActionStatus, string> = {
  open: 'bg-neutral-100 text-neutral-700',
  in_progress: 'bg-blue-100 text-blue-800',
  evidence_submitted: 'bg-indigo-100 text-indigo-800',
  verified: 'bg-teal-100 text-teal-800',
  closed: 'bg-green-100 text-green-800',
  cancelled: 'bg-neutral-100 text-neutral-500',
};

const BAND_STYLE: Record<string, string> = {
  low: 'bg-green-100 text-green-800',
  medium: 'bg-yellow-100 text-yellow-800',
  high: 'bg-orange-100 text-orange-800',
  critical: 'bg-red-100 text-red-800',
};

const STATE_STYLE: Record<string, string> = {
  current: 'bg-green-100 text-green-800',
  expiring: 'bg-amber-100 text-amber-800',
  expired: 'bg-red-100 text-red-800',
  revoked: 'bg-neutral-200 text-neutral-700',
  not_yet_valid: 'bg-neutral-200 text-neutral-700',
};

const TRANSITION_LABEL: Record<CorrectiveActionStatus, string> = {
  open: 'Reopen',
  in_progress: 'Start work',
  evidence_submitted: 'Submit evidence',
  verified: 'Verify',
  closed: 'Close',
  cancelled: 'Cancel',
};

function shortDate(value?: string | null): string {
  if (!value) return '—';
  return new Date(value).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

const EVIDENCE_SOURCES = [
  { value: 'audit', label: 'Compliance audit' },
  { value: 'policy', label: 'Policy / procedure' },
  { value: 'document', label: 'Document' },
  { value: 'training_record', label: 'Training record' },
  { value: 'training', label: 'Training activity' },
  { value: 'system', label: 'System control' },
];

export default function Compliance() {
  const { hasAnyRole } = useRoles();
  const { user } = useAuth();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>('actions');
  const [refusal, setRefusal] = useState<QmsRefusal | null>(null);
  const [evidenceFor, setEvidenceFor] = useState<CorrectiveAction | null>(null);
  const [evidenceText, setEvidenceText] = useState('');
  const [pilotId, setPilotId] = useState('');
  const [evidenceRequirement, setEvidenceRequirement] = useState<number | null>(null);
  const [evidenceSource, setEvidenceSource] = useState('audit');
  const [evidenceRef, setEvidenceRef] = useState('');
  const [evidenceNote, setEvidenceNote] = useState('');
  const [evidenceVerified, setEvidenceVerified] = useState(false);
  const [scanResult, setScanResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const canWrite = hasAnyRole([
    'institution_admin', 'platform_admin', 'course_admin', 'training_coordinator',
    'compliance_officer', 'chief_flight_instructor',
  ]);
  // The readiness matrix is the audit trail, not the QMS: audit.view/export.
  const canReadAudit = hasAnyRole([
    'institution_admin', 'platform_admin', 'compliance_officer', 'ai_administrator',
  ]);
  // Taking a package out of the building needs audit.export (platform admin).
  const canExportAudit = hasAnyRole(['platform_admin']);

  const actionsQuery = useQuery({
    queryKey: ['aviation-corrective-actions'],
    queryFn: async () => unpackList((await complianceApi.actions.list({ page_size: '100' })).data),
  });
  const risksQuery = useQuery({
    queryKey: ['aviation-safety-risks'],
    queryFn: async () => unpackList((await complianceApi.risks.list()).data),
  });
  const riskSummaryQuery = useQuery({
    queryKey: ['aviation-safety-risk-summary'],
    queryFn: async () => (await complianceApi.risks.summary()).data,
  });
  const currencyQuery = useQuery({
    queryKey: ['aviation-currency', pilotId],
    queryFn: async () =>
      (await complianceApi.currency.report(pilotId ? { user: pilotId } : {})).data,
  });
  const peopleQuery = useQuery({
    queryKey: ['aviation-schedule-people'],
    queryFn: async () => (await complianceApi.people.list()).data?.results ?? [],
    enabled: canWrite,
  });
  const coverageQuery = useQuery({
    queryKey: ['aviation-coverage'],
    queryFn: async () => (await complianceApi.requirements.coverage()).data,
  });
  const requirementsQuery = useQuery({
    queryKey: ['aviation-requirements'],
    queryFn: async () => unpackList((await complianceApi.requirements.list({ authority: 'part_is' })).data),
  });

  const actions = actionsQuery.data ?? [];
  const risks = risksQuery.data ?? [];
  const summary = riskSummaryQuery.data as RiskSummary | undefined;
  const currency = currencyQuery.data as CurrencyReport | undefined;
  const people = (peopleQuery.data ?? []) as SchedulePerson[];
  const coverage = coverageQuery.data as ComplianceCoverage | undefined;
  const requirements = requirementsQuery.data ?? [];

  const onError = (e: unknown) => {
    const qms = asQmsRefusal(e);
    if (qms) {
      setRefusal(qms);
      setError(null);
      return;
    }
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
    setError(detail ?? 'The server refused this action.');
  };

  const transition = useMutation({
    mutationFn: ({ id, to, evidence, notes }: {
      id: number; to: CorrectiveActionStatus; evidence?: string; notes?: string;
    }) => complianceApi.actions.transition(id, {
      to_status: to, evidence, verification_notes: notes,
    }).then((r) => r.data),
    onSuccess: (action) => {
      setRefusal(null);
      setEvidenceFor(null);
      setEvidenceText('');
      toast(`${TRANSITION_LABEL[action.status]} — ${action.title}`, 'success');
      queryClient.invalidateQueries({ queryKey: ['aviation-corrective-actions'] });
    },
    onError,
  });

  const riskAction = useMutation({
    mutationFn: ({ id, kind }: { id: number; kind: 'mitigate' | 'accept' | 'close' }) =>
      complianceApi.risks[kind](id).then((r) => r.data),
    onSuccess: () => {
      setError(null);
      queryClient.invalidateQueries({ queryKey: ['aviation-safety-risks'] });
      queryClient.invalidateQueries({ queryKey: ['aviation-safety-risk-summary'] });
    },
    onError,
  });

  const runScan = useMutation({
    mutationFn: (dryRun: boolean) => complianceApi.currency.alerts({ horizon_days: 30, dry_run: dryRun }).then((r) => r.data),
    onSuccess: (result) => {
      setScanResult(
        `${result.pilots} pilot(s) with expiries in ${result.horizon_days} days — ` +
        `${result.dry_run ? 'would send' : 'sent'} ${result.alerts} alert(s).`,
      );
      if (!result.dry_run) queryClient.invalidateQueries({ queryKey: ['aviation-currency'] });
    },
    onError,
  });

  const addEvidence = useMutation({
    mutationFn: () => complianceApi.requirements.addEvidence({
      requirement: evidenceRequirement as number,
      source_type: evidenceSource,
      source_id: evidenceRef.trim(),
      note: evidenceNote.trim(),
      ...(evidenceVerified && user
        ? { verified_by: user.id, verified_on: new Date().toISOString().slice(0, 10) }
        : {}),
    }),
    onSuccess: () => {
      setEvidenceRequirement(null);
      setEvidenceRef('');
      setEvidenceNote('');
      setEvidenceVerified(false);
      toast('Evidence recorded.', 'success');
      queryClient.invalidateQueries({ queryKey: ['aviation-requirements'] });
      queryClient.invalidateQueries({ queryKey: ['aviation-coverage'] });
    },
    onError,
  });

  const importCatalogue = useMutation({
    mutationFn: () => complianceApi.requirements.importPartIs().then((r) => r.data),
    onSuccess: (result) => {
      toast(`Part-IS catalogue: ${result.created} added, ${result.updated} updated.`, 'success');
      queryClient.invalidateQueries({ queryKey: ['aviation-coverage'] });
      queryClient.invalidateQueries({ queryKey: ['aviation-requirements'] });
    },
    onError,
  });

  const tabs: { id: Tab; label: string }[] = [
    { id: 'actions', label: `Corrective actions${actions.length ? ` (${actions.length})` : ''}` },
    { id: 'risks', label: `Safety risks${risks.length ? ` (${risks.length})` : ''}` },
    { id: 'currency', label: 'Currency & licences' },
    { id: 'coverage', label: 'Part-IS coverage' },
    { id: 'audit', label: 'Audit readiness' },
  ];

  return (
    <main className="mx-auto max-w-6xl p-6" aria-labelledby="compliance-title">
      <header className="mb-6">
        <h1 id="compliance-title" className="text-2xl font-semibold">Compliance & Licensing</h1>
        <p className="mt-1 text-sm text-neutral-600">
          QMS audits and corrective actions, the safety risk register, pilot currency, and the
          Part-IS requirement map.
        </p>
      </header>

      {error && <div role="alert" className="mb-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</div>}

      {refusal && (
        <div role="alert" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-semibold">
            {REFUSAL_HEADLINE[refusal.code] ?? 'Refused'}
            <span className="ml-2 rounded bg-amber-200 px-1.5 py-0.5 font-mono text-xs">{refusal.code}</span>
          </p>
          <p className="mt-1">{refusal.detail}</p>
          <button className="mt-2 text-xs underline" onClick={() => setRefusal(null)}>Dismiss</button>
        </div>
      )}

      <div role="tablist" aria-label="Compliance sections" className="mb-4 flex flex-wrap gap-2 border-b">
        {tabs.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            onClick={() => setTab(t.id)}
            className={`px-3 py-2 text-sm ${tab === t.id ? 'border-b-2 border-blue-600 font-medium text-blue-700' : 'text-neutral-600'}`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* ── Corrective actions ─────────────────────────────────────────── */}
      {tab === 'actions' && (
        <section aria-label="Corrective actions">
          {actions.length === 0 && (
            <p className="text-sm text-neutral-600">No corrective actions — the QMS is clean.</p>
          )}
          <ul className="space-y-3">
            {actions.map((action) => (
              <li key={action.id} className="rounded-lg border p-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="font-medium">
                      {action.title}
                      <span className={`ml-2 rounded px-2 py-0.5 text-xs font-medium ${ACTION_STYLE[action.status]}`}>
                        {action.status.replace('_', ' ')}
                      </span>
                      {action.is_overdue && (
                        <span className="ml-1 rounded bg-red-100 px-2 py-0.5 text-xs text-red-700">overdue</span>
                      )}
                    </p>
                    <p className="mt-0.5 text-xs text-neutral-600">
                      Finding {action.finding_code || action.finding} — {action.finding_title} ·
                      owner {action.owner_name || 'unassigned'} · due {shortDate(action.due_on)} ·
                      {action.evidence_count} evidence item(s)
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {action.allowed_transitions.map((to) => (
                      <button
                        key={to}
                        onClick={() => {
                          if (to === 'evidence_submitted') {
                            setEvidenceFor(action);
                            setEvidenceText('');
                            return;
                          }
                          transition.mutate({ id: action.id, to });
                        }}
                        className="rounded border px-2 py-1 text-xs hover:bg-neutral-50"
                      >
                        {TRANSITION_LABEL[to]}
                      </button>
                    ))}
                  </div>
                </div>
                {action.evidence.length > 0 && (
                  <ul className="mt-2 space-y-1 border-l-2 border-neutral-200 pl-3 text-xs text-neutral-600">
                    {action.evidence.map((e, i) => (
                      <li key={i}>{e.note} <span className="text-neutral-400">— {e.recorded_by}</span></li>
                    ))}
                  </ul>
                )}
                {evidenceFor?.id === action.id && (
                  <form
                    className="mt-3 rounded border p-3"
                    onSubmit={(e) => {
                      e.preventDefault();
                      transition.mutate({ id: action.id, to: 'evidence_submitted', evidence: evidenceText });
                    }}
                  >
                    <label className="text-sm font-medium" htmlFor="evidence-note">
                      What was done? (evidence is required before verification)
                    </label>
                    <textarea
                      id="evidence-note"
                      required
                      rows={3}
                      value={evidenceText}
                      onChange={(e) => setEvidenceText(e.target.value)}
                      className="mt-1 w-full rounded border px-2 py-1.5 text-sm"
                      placeholder="Countersigned pages filed and scanned (ref EV-118)."
                    />
                    <div className="mt-2 flex gap-2">
                      <button type="submit" className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm text-white">
                        Submit evidence
                      </button>
                      <button type="button" className="rounded-lg border px-3 py-1.5 text-sm" onClick={() => setEvidenceFor(null)}>
                        Cancel
                      </button>
                    </div>
                  </form>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* ── Safety risk register ───────────────────────────────────────── */}
      {tab === 'risks' && (
        <section aria-label="Safety risk register">
          {summary && (
            <p className="mb-3 text-sm text-neutral-700">
              {summary.total} live risk(s) awaiting closure ·{' '}
              {(Object.entries(summary.by_band) as [string, number][]).map(([band, n]) => (
                <span key={band} className={`ml-1 rounded px-2 py-0.5 text-xs ${BAND_STYLE[band] ?? ''}`}>
                  {band} {n}
                </span>
              ))}
              {summary.unowned > 0 && <span className="ml-2 text-xs text-red-700">{summary.unowned} unowned</span>}
            </p>
          )}
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full text-left text-sm">
              <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
                <tr>
                  <th className="px-3 py-2">Hazard</th>
                  <th className="px-3 py-2">Area</th>
                  <th className="px-3 py-2">Initial</th>
                  <th className="px-3 py-2">Residual</th>
                  <th className="px-3 py-2">Owner</th>
                  <th className="px-3 py-2">Review</th>
                  <th className="px-3 py-2">Status</th>
                  {canWrite && <th className="px-3 py-2"><span className="sr-only">Actions</span></th>}
                </tr>
              </thead>
              <tbody>
                {risks.map((risk: SafetyRisk) => (
                  <tr key={risk.id} className="border-t">
                    <td className="px-3 py-2">{risk.hazard}</td>
                    <td className="px-3 py-2">{risk.area || '—'}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      <span className={`rounded px-2 py-0.5 text-xs ${BAND_STYLE[risk.risk_band]}`}>
                        {risk.initial_risk} · {risk.risk_band}
                      </span>
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      <span className={`rounded px-2 py-0.5 text-xs ${BAND_STYLE[risk.residual_band]}`}>
                        {risk.residual_risk} · {risk.residual_band}
                      </span>
                    </td>
                    <td className="px-3 py-2">{risk.owner_name || <span className="text-red-700">unowned</span>}</td>
                    <td className="px-3 py-2">
                      {shortDate(risk.review_due)}
                      {risk.review_overdue && <span className="ml-1 text-xs text-red-700">overdue</span>}
                    </td>
                    <td className="px-3 py-2 capitalize">{risk.status}</td>
                    {canWrite && (
                      <td className="px-3 py-2 text-right text-xs">
                        {risk.status === 'open' && (
                          <button className="mr-2 underline" onClick={() => riskAction.mutate({ id: risk.id, kind: 'mitigate' })}>
                            Mitigate
                          </button>
                        )}
                        {risk.status !== 'closed' && (
                          <button className="mr-2 underline" onClick={() => riskAction.mutate({ id: risk.id, kind: 'accept' })}>
                            Accept
                          </button>
                        )}
                        {risk.status !== 'closed' && (
                          <button className="underline" onClick={() => riskAction.mutate({ id: risk.id, kind: 'close' })}>
                            Close
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* ── Currency ──────────────────────────────────────────────────── */}
      {tab === 'currency' && (
        <section aria-label="Pilot currency">
          <div className="mb-4 flex flex-wrap items-end gap-3">
            <label className="text-sm">
              Pilot
              <select
                value={pilotId}
                onChange={(e) => setPilotId(e.target.value)}
                className="mt-1 block rounded border px-2 py-1.5"
              >
                <option value="">Me</option>
                {people.filter((p) => p.role === 'student' || p.role === 'instructor').map((p) => (
                  <option key={p.id} value={p.id}>{p.name} — {p.role}</option>
                ))}
              </select>
            </label>
            {canWrite && (
              <div className="flex gap-2">
                <button
                  onClick={() => runScan.mutate(true)}
                  className="rounded-lg border px-3 py-2 text-sm"
                >
                  Dry-run alert scan
                </button>
                <button
                  onClick={() => runScan.mutate(false)}
                  className="rounded-lg bg-blue-600 px-3 py-2 text-sm text-white hover:bg-blue-700"
                >
                  Send alerts
                </button>
              </div>
            )}
          </div>
          {scanResult && (
            <p className="mb-3 rounded-lg bg-blue-50 p-3 text-sm text-blue-800">{scanResult}</p>
          )}
          {currency && currency.items.length === 0 && (
            <p className="text-sm text-neutral-600">
              No credentials recorded{pilotId ? '.' : ' for you — pick a pilot above to read their currency.'}
            </p>
          )}
          {currency && (
            <>
              <p className="mb-2 text-sm">
                <span className={`rounded px-2 py-0.5 text-xs font-medium ${currency.can_fly ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'}`}>
                  {currency.can_fly ? 'May fly' : 'Blocked'}
                </span>{' '}
                <span className="text-neutral-700">
                  {currency.expired} expired · {currency.expiring} expiring within {currency.horizon_days} days
                </span>
              </p>
              <div className="overflow-x-auto rounded-lg border">
                <table className="w-full text-left text-sm">
                  <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
                    <tr>
                      <th className="px-3 py-2">Credential</th>
                      <th className="px-3 py-2">Reference</th>
                      <th className="px-3 py-2">Authority</th>
                      <th className="px-3 py-2">Expires</th>
                      <th className="px-3 py-2">Days</th>
                      <th className="px-3 py-2">State</th>
                    </tr>
                  </thead>
                  <tbody>
                    {currency.items.map((item, i) => (
                      <tr key={`${item.kind}-${item.id}-${i}`} className="border-t">
                        <td className="px-3 py-2">
                          {item.label}
                          {item.detail && <span className="block text-xs text-neutral-500">{item.detail}</span>}
                        </td>
                        <td className="px-3 py-2">{item.reference || '—'}</td>
                        <td className="px-3 py-2">{item.authority || '—'}</td>
                        <td className="px-3 py-2">{item.expires_on ?? 'perpetual'}</td>
                        <td className="px-3 py-2">{item.days_until_expiry ?? '—'}</td>
                        <td className="px-3 py-2">
                          <span className={`rounded px-2 py-0.5 text-xs ${STATE_STYLE[item.state] ?? ''}`}>
                            {item.state.replace('_', ' ')}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      )}

      {/* ── Audit readiness (Sprint 12) ────────────────────────────────── */}
      {tab === 'audit' && (
        <ComplianceAuditTab canRead={canReadAudit} canExport={canExportAudit} />
      )}

      {/* ── Part-IS coverage ──────────────────────────────────────────── */}
      {tab === 'coverage' && (
        <section aria-label="Part-IS coverage">
          {coverage && coverage.total > 0 ? (
            <>
              <p className="mb-3 text-sm text-neutral-700">
                <span className="font-medium">{coverage.coverage_percent}% covered</span> ·
                {' '}{coverage.met} met · {coverage.partial} partial · {coverage.gap} gap(s) ·
                {' '}{coverage.mandatory_gaps} mandatory gap(s)
              </p>
              <div className="overflow-x-auto rounded-lg border">
                <table className="w-full text-left text-sm">
                  <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
                    <tr>
                      <th className="px-3 py-2">Code</th>
                      <th className="px-3 py-2">Requirement</th>
                      <th className="px-3 py-2">Category</th>
                      <th className="px-3 py-2">Coverage</th>
                    </tr>
                  </thead>
                  <tbody>
                    {requirements.map((req) => (
                      <tr key={req.id} className="border-t">
                        <td className="px-3 py-2 font-mono text-xs">{req.code}</td>
                        <td className="px-3 py-2">{req.title}</td>
                        <td className="px-3 py-2">{req.category.replace('_', ' ')}</td>
                        <td className="px-3 py-2">
                          <span className={`rounded px-2 py-0.5 text-xs ${
                            req.coverage_state === 'met' ? 'bg-green-100 text-green-800'
                              : req.coverage_state === 'partial' ? 'bg-amber-100 text-amber-800'
                                : 'bg-red-100 text-red-800'}`}>
                            {req.coverage_state} ({req.evidence_count})
                          </span>
                          {canWrite && (
                            <button
                              onClick={() => {
                                setEvidenceRequirement(evidenceRequirement === req.id ? null : req.id);
                                setEvidenceRef('');
                                setEvidenceNote('');
                                setEvidenceVerified(false);
                              }}
                              aria-expanded={evidenceRequirement === req.id}
                              className="ml-2 text-xs text-blue-700 underline"
                            >
                              {evidenceRequirement === req.id ? 'Cancel' : 'Add evidence'}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {evidenceRequirement !== null && (
                  <form
                    className="mt-3 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm"
                    onSubmit={(e) => {
                      e.preventDefault();
                      addEvidence.mutate();
                    }}
                  >
                    <p className="mb-2 font-medium text-blue-900">
                      Evidence for {requirements.find((r) => r.id === evidenceRequirement)?.code}
                    </p>
                    <div className="flex flex-wrap items-end gap-3">
                      <label className="block">
                        Source
                        <select
                          value={evidenceSource}
                          onChange={(e) => setEvidenceSource(e.target.value)}
                          className="mt-1 block rounded border px-2 py-1.5"
                        >
                          {EVIDENCE_SOURCES.map((s) => (
                            <option key={s.value} value={s.value}>{s.label}</option>
                          ))}
                        </select>
                      </label>
                      <label className="block">
                        Reference
                        <input
                          value={evidenceRef}
                          onChange={(e) => setEvidenceRef(e.target.value)}
                          placeholder="AUD-2026-014"
                          className="mt-1 block rounded border px-2 py-1.5"
                        />
                      </label>
                      <label className="block grow">
                        Note
                        <input
                          value={evidenceNote}
                          onChange={(e) => setEvidenceNote(e.target.value)}
                          placeholder="What proves this requirement is met?"
                          className="mt-1 block w-full rounded border px-2 py-1.5"
                        />
                      </label>
                    </div>
                    <label className="mt-3 flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={evidenceVerified}
                        onChange={(e) => setEvidenceVerified(e.target.checked)}
                      />
                      Record as verified (counts towards coverage)
                    </label>
                    <button
                      type="submit"
                      disabled={addEvidence.isPending}
                      className="ml-4 rounded-lg bg-blue-600 px-3 py-1.5 text-white hover:bg-blue-700 disabled:opacity-60"
                    >
                      {addEvidence.isPending ? 'Saving…' : 'Record evidence'}
                    </button>
                  </form>
                )}
              </div>
            </>
          ) : (
            <div className="rounded-lg border p-4">
              <p className="text-sm text-neutral-700">
                No requirement catalogue imported yet. Importing seeds the EASA Part-IS
                information-security series as a starting point you extend with your own
                compliance matrix.
              </p>
              {canWrite && (
                <button
                  onClick={() => importCatalogue.mutate()}
                  className="mt-3 rounded-lg bg-blue-600 px-3 py-2 text-sm text-white hover:bg-blue-700"
                >
                  Import Part-IS catalogue
                </button>
              )}
            </div>
          )}
        </section>
      )}
    </main>
  );
}
