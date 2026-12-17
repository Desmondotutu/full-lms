/**
 * Certificate lifecycle (Phase 3, Sprint 16).
 *
 * Four surfaces, all answering the same question — *what is this qualification
 * waiting on?*
 * - **Desk** — every run grouped by what needs attention next, exceptions
 *   first: blocked, awaiting the examiner, awaiting approval, awaiting
 *   release, in progress, issued. A coordinator opening this page is looking
 *   for the run that is stuck, not the list.
 * - **Run** — the six stages as a rail, with exactly one action live at a time.
 *   The button shown is the only one the current stage allows, so a client
 *   never offers an action the API will refuse.
 * - **Templates** — admin surface. A template is a `{{placeholder}}` body, so
 *   the editor previews it against a real enrollment before anything is issued.
 * - **Mine** — what a student has. Before release that is a *promise*: the
 *   stage and "Pending approval", never a number and never a download link.
 *
 * Presentation only. The API is the authority and re-checks every transition;
 * a 403 here means "you never could", a 409 means "not yet, here is why".
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  asCertificateRefusal,
  BUCKET_LABEL,
  BUCKET_ORDER,
  certificatesApi,
  isPermissionRefusal,
  runStanding,
  STAGE_LABEL,
  STAGE_ORDER,
  type CertificateDesk,
  type CertificateRefusal,
  type CertificateRun,
  type CertificateTemplate,
  type Outcome,
  type Stage,
} from '@/api/certificates';
import { useRoles } from '@/hooks/useRoles';
import { useToast } from '@/hooks/useToast';
import { formatDate } from '@/lib/campusTime';

type Tab = 'desk' | 'mine' | 'templates';

/** Stable empties — a fresh `[]` on every render is a new identity. */
const NO_RUNS: CertificateRun[] = [];
const NO_TEMPLATES: CertificateTemplate[] = [];
const NO_BUCKETS: CertificateDesk['buckets'] = {
  blocked: NO_RUNS,
  awaiting_examiner: NO_RUNS,
  awaiting_approval: NO_RUNS,
  awaiting_release: NO_RUNS,
  issued: NO_RUNS,
  in_progress: NO_RUNS,
};

const OUTCOME_CHOICES: Outcome[] = ['pass', 'fail', 'conditional_pass', 'deferred'];

/**
 * The single action the current stage allows, and who may perform it.
 *
 * Mirrors the engine's authority model so the page never offers a button whose
 * answer is a guaranteed 403: the delivering instructor marks completion, the
 * examiner records, the coordinator verifies, and only an admin approves,
 * generates, releases or revokes.
 */
type Step = {
  key: string;
  label: string;
  stage: Stage;
  roles: readonly string[];
};

const STEPS: Step[] = [
  {
    key: 'markDelivered',
    label: 'Mark course complete',
    stage: 'course_completion',
    roles: ['instructor', 'chief_flight_instructor', 'course_admin', 'training_coordinator',
      'institution_admin', 'platform_admin'],
  },
  {
    key: 'recordResult',
    label: 'Record result',
    stage: 'examiner_assessment',
    roles: ['examiner', 'institution_admin', 'platform_admin'],
  },
  {
    key: 'verify',
    label: 'Verify pass mark',
    stage: 'pass_mark_verification',
    roles: ['training_coordinator', 'institution_admin', 'platform_admin'],
  },
  {
    key: 'approve',
    label: 'Approve',
    stage: 'admin_approval',
    roles: ['institution_admin', 'platform_admin'],
  },
  {
    key: 'generate',
    label: 'Generate & sign',
    stage: 'certificate_generation',
    roles: ['institution_admin', 'platform_admin'],
  },
  {
    key: 'release',
    label: 'Release to student',
    stage: 'student_release',
    roles: ['institution_admin', 'platform_admin'],
  },
];

function stepFor(stage: Stage): Step | undefined {
  return STEPS.find((s) => s.stage === stage);
}

export default function Certificates() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const { hasAnyRole, roles } = useRoles();

  const isStudent = roles.includes('student');
  const [tab, setTab] = useState<Tab>(isStudent ? 'mine' : 'desk');
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [selected, setSelected] = useState<CertificateRun | null>(null);
  const [refusal, setRefusal] = useState<CertificateRefusal | null>(null);
  const [outcome, setOutcome] = useState<Outcome>('pass');
  const [score, setScore] = useState('75');
  const [notes, setNotes] = useState('');
  const [revokeReason, setRevokeReason] = useState('');

  const desk = useQuery({
    queryKey: ['certificate-desk'],
    queryFn: async () => (await certificatesApi.desk()).data,
    enabled: tab === 'desk',
  });

  const mine = useQuery({
    queryKey: ['certificates-mine'],
    queryFn: async () => (await certificatesApi.mine()).data,
    enabled: tab === 'mine',
  });

  const templates = useQuery({
    queryKey: ['certificate-templates'],
    queryFn: async () => (await certificatesApi.templates()).data,
    enabled: tab === 'templates' && hasAnyRole(['institution_admin', 'platform_admin', 'course_admin']),
  });

  /**
   * Every transition is the same shape: call the service, then either toast the
   * new state or explain the refusal. Keeping it in one place is what stops the
   * six actions from drifting in how they report a 409.
   */
  const act = useMutation({
    mutationFn: async ({ run, step, body }: {
      run: CertificateRun;
      step: Step;
      body?: Record<string, unknown>;
    }) => {
      const id = run.id;
      switch (step.key) {
        case 'markDelivered':
          return (await certificatesApi.markDelivered(id, String(body?.note ?? ''))).data;
        case 'recordResult':
          return (await certificatesApi.recordResult(id, {
            outcome: (body?.outcome as Outcome) ?? 'pass',
            score: (body?.score as string) || null,
            notes: (body?.notes as string) ?? '',
          })).data;
        case 'verify':
          return (await certificatesApi.verify(id)).data;
        case 'approve':
          return (await certificatesApi.approve(id, String(body?.note ?? ''))).data;
        case 'generate':
          return (await certificatesApi.generate(id)).data;
        case 'release':
          return (await certificatesApi.release(id)).data;
        default:
          throw new Error(`unknown step ${step.key}`);
      }
    },
    onSuccess: (run) => {
      setRefusal(null);
      setSelected(run);
      queryClient.invalidateQueries({ queryKey: ['certificate-desk'] });
      queryClient.invalidateQueries({ queryKey: ['certificates-mine'] });
      toast(`${run.stage_display} — ${run.status_label ?? run.state}`, 'success');
    },
    onError: (error) => {
      const parsed = asCertificateRefusal(error);
      setRefusal(parsed);
      if (isPermissionRefusal(error)) {
        toast(parsed?.detail ?? 'You do not have permission to do that.', 'error');
      } else if (parsed?.remediation) {
        toast(parsed.detail, 'error');
      } else {
        toast(parsed?.detail ?? 'That did not work.', 'error');
      }
    },
  });

  const remediate = useMutation({
    mutationFn: async (run: CertificateRun) => (await certificatesApi.remediate(run.id)).data,
    onSuccess: (run) => {
      setRefusal(null);
      setSelected(run);
      queryClient.invalidateQueries({ queryKey: ['certificate-desk'] });
      toast(`Attempt ${run.attempt} opened — the first is kept on the record.`, 'success');
    },
    onError: (error) => {
      const parsed = asCertificateRefusal(error);
      setRefusal(parsed);
      toast(parsed?.detail ?? 'Remediation could not be started.', 'error');
    },
  });

  const revoke = useMutation({
    mutationFn: async ({ id, reason }: { id: number; reason: string }) =>
      (await certificatesApi.revoke(id, reason)).data,
    onSuccess: (run) => {
      setRevokeReason('');
      // The panel has to follow: without this it keeps offering a Revoke
      // button for a certificate that is already dead.
      setSelected(run);
      setRefusal(null);
      queryClient.invalidateQueries({ queryKey: ['certificates-mine'] });
      queryClient.invalidateQueries({ queryKey: ['certificate-desk'] });
      toast('Certificate revoked. It no longer verifies publicly.', 'success');
    },
    onError: (error) => {
      const parsed = asCertificateRefusal(error);
      setRefusal(parsed);
      toast(parsed?.detail ?? 'The certificate could not be revoked.', 'error');
    },
  });

  // The desk is six tables long. Opening a run from the last one would
  // otherwise leave the operator staring at a table with the panel
  // somewhere off the bottom of the page.
  useEffect(() => {
    if (selected) panelRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [selected]);

  const buckets = desk.data?.buckets ?? NO_BUCKETS;
  const counts = desk.data?.counts ?? {};

  const tabItems = useMemo(() => {
    const items: { key: Tab; label: string }[] = [];
    if (!isStudent) items.push({ key: 'desk', label: 'Desk' });
    items.push({ key: 'mine', label: 'My certificates' });
    if (hasAnyRole(['institution_admin', 'platform_admin', 'course_admin'])) {
      items.push({ key: 'templates', label: 'Templates' });
    }
    return items;
  }, [isStudent, hasAnyRole]);

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Certificates</h1>
        <p className="text-sm text-neutral-600">
          Six stages, and each one is entered by performing it. Nothing here can
          be skipped, and nothing a student sees appears before approval.
        </p>
      </header>

      <nav className="flex gap-2 border-b border-neutral-200" role="tablist">
        {tabItems.map((item) => (
          <button
            key={item.key}
            role="tab"
            aria-selected={tab === item.key}
            onClick={() => setTab(item.key)}
            className={`px-4 py-2 text-sm font-medium -mb-px border-b-2 ${
              tab === item.key
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-600 hover:text-neutral-900'
            }`}
          >
            {item.label}
          </button>
        ))}
      </nav>

      {selected && tab !== 'mine' && (
        <div ref={panelRef}>
        <RunPanel
          run={selected}
          refusal={refusal}
          outcome={outcome}
          score={score}
          notes={notes}
          revokeReason={revokeReason}
          busy={act.isPending || remediate.isPending || revoke.isPending}
          onClose={() => {
            setSelected(null);
            setRefusal(null);
          }}
          onOutcome={setOutcome}
          onScore={setScore}
          onNotes={setNotes}
          onRevokeReason={setRevokeReason}
          onRun={(step, body) => act.mutate({ run: selected, step, body })}
          onRemediate={() => remediate.mutate(selected)}
          onRevoke={(id) => revoke.mutate({ id, reason: revokeReason })}
        />
        </div>
      )}

      {tab === 'desk' && (
        <section className="space-y-6" aria-label="Certificate desk">
          {desk.isLoading && <p className="text-sm text-neutral-500">Loading the desk…</p>}
          {desk.isError && (
            <p className="text-sm text-red-700">The desk could not be loaded.</p>
          )}
          {desk.data && (
            <>
              <div className="flex flex-wrap gap-2">
                {BUCKET_ORDER.map((bucket) => (
                  <span
                    key={bucket}
                    className="rounded-full bg-neutral-100 px-3 py-1 text-xs text-neutral-700"
                  >
                    {BUCKET_LABEL[bucket]}
                    <span className="ml-2 font-semibold">{counts[bucket] ?? 0}</span>
                  </span>
                ))}
              </div>

              {desk.data.total === 0 && (
                <p className="text-sm text-neutral-600">
                  Nothing in flight. Open a run from a completed enrollment to start one.
                </p>
              )}

              {BUCKET_ORDER.filter((bucket) => buckets[bucket].length > 0).map((bucket) => (
                <div key={bucket}>
                  <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-neutral-500">
                    {BUCKET_LABEL[bucket]} ({buckets[bucket].length})
                  </h2>
                  <div className="overflow-hidden rounded-lg border border-neutral-200 bg-white">
                    <table className="min-w-full divide-y divide-neutral-200 text-sm">
                      <thead className="bg-neutral-50 text-left text-xs uppercase text-neutral-500">
                        <tr>
                          <th className="px-3 py-2">Student</th>
                          <th className="px-3 py-2">Course</th>
                          <th className="px-3 py-2">Stage</th>
                          <th className="px-3 py-2">State</th>
                          <th className="px-3 py-2">Score</th>
                          <th className="px-3 py-2">Attempt</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-neutral-100">
                        {buckets[bucket].map((run) => {
                          const standing = runStanding(run);
                          return (
                          <tr
                            key={run.id}
                            className="cursor-pointer hover:bg-neutral-50"
                            onClick={() => setSelected(run)}
                          >
                            <td className="px-3 py-2">{run.student}</td>
                            <td className="px-3 py-2">{run.course}</td>
                            <td className="px-3 py-2">{run.stage_display}</td>
                            <td className="px-3 py-2">
                              <span className={`rounded px-2 py-0.5 text-xs ${standing.style}`}>
                                {standing.label}
                              </span>
                            </td>
                            <td className="px-3 py-2">{run.final_score ?? '—'}</td>
                            <td className="px-3 py-2">{run.attempt}</td>
                          </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </>
          )}
        </section>
      )}

      {tab === 'mine' && (
        <section className="space-y-4" aria-label="My certificates">
          {mine.isLoading && <p className="text-sm text-neutral-500">Loading…</p>}
          {mine.data?.runs.length === 0 && (
            <p className="text-sm text-neutral-600">
              You have no certificate runs yet.
            </p>
          )}
          {(mine.data?.runs ?? NO_RUNS).map((run) => (
            <article
              key={run.id}
              className="rounded-lg border border-neutral-200 bg-white p-4"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="font-medium">{run.course}</h2>
                <span className="text-sm text-neutral-600">{run.status_label}</span>
              </div>

              <StageRail stage={run.stage} state={run.state} />

              <p className="mt-3 text-sm text-neutral-600">
                Stage {run.stage_index + 1} of {STAGE_ORDER.length} — {run.stage_display}
                {run.attempt > 1 && ` · attempt ${run.attempt}`}
              </p>
              {run.blocked_reason && (
                <p className="mt-2 rounded bg-red-50 px-3 py-2 text-sm text-red-800">
                  {run.blocked_reason}
                </p>
              )}

              {run.certificate ? (
                <div className="mt-3 space-y-2 rounded border border-green-200 bg-green-50 p-3">
                  <p className="text-sm font-medium">
                    {run.certificate.certificate_number}
                    {run.certificate.is_revoked && ' — revoked'}
                  </p>
                  <p className="text-xs text-neutral-600">
                    Signed {run.certificate.signature_method}
                    {run.certificate.signed_at && ` · ${formatDate(run.certificate.signed_at)}`}
                  </p>
                  {run.certificate.is_revoked && run.certificate.revocation_reason && (
                    <p className="text-xs text-red-800">
                      Reason: {run.certificate.revocation_reason}
                    </p>
                  )}
                  {!run.certificate.is_revoked && (
                    <div className="flex flex-wrap gap-2 pt-1">
                      <a
                        className="rounded border border-neutral-300 bg-white px-3 py-1 text-xs font-medium hover:bg-neutral-50"
                        href={certificatesApi.downloadUrl(run.certificate.id, 'pdf')}
                      >
                        Download PDF
                      </a>
                      <a
                        className="rounded border border-neutral-300 bg-white px-3 py-1 text-xs font-medium hover:bg-neutral-50"
                        href={certificatesApi.downloadUrl(run.certificate.id, 'docx')}
                      >
                        Download Word
                      </a>
                      <a
                        className="rounded border border-neutral-300 bg-white px-3 py-1 text-xs hover:bg-neutral-50"
                        href={run.certificate.verification_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Verify publicly
                      </a>
                    </div>
                  )}
                </div>
              ) : (
                <p className="mt-3 text-xs text-neutral-500">
                  The certificate number and the download appear here once it is
                  released.
                </p>
              )}
            </article>
          ))}
        </section>
      )}

      {tab === 'templates' && (
        <section className="space-y-4" aria-label="Certificate templates">
          {templates.isLoading && <p className="text-sm text-neutral-500">Loading…</p>}
          {(templates.data?.results ?? NO_TEMPLATES).length === 0 && !templates.isLoading && (
            <p className="text-sm text-neutral-600">
              No templates yet. One is required before a certificate can be
              generated — without it, generation refuses with{' '}
              <code>no_template</code> and a link to this page.
            </p>
          )}
          {(templates.data?.results ?? NO_TEMPLATES).map((template) => (
            <article
              key={template.id}
              className="rounded-lg border border-neutral-200 bg-white p-4"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="font-medium">{template.name}</h2>
                <div className="flex gap-2 text-xs">
                  <span className="rounded bg-neutral-100 px-2 py-0.5">{template.scope_display}</span>
                  {template.is_default && (
                    <span className="rounded bg-primary-100 px-2 py-0.5 text-primary-800">
                      default
                    </span>
                  )}
                  {!template.is_active && (
                    <span className="rounded bg-neutral-100 px-2 py-0.5 text-neutral-500">
                      inactive
                    </span>
                  )}
                </div>
              </div>
              <p className="mt-2 font-mono text-xs text-neutral-700">{template.body_template}</p>
              <p className="mt-2 text-xs text-neutral-500">
                Placeholders: student_name, course_name, course_code, institution,
                qualification, score, examiner, certificate_number, issued_date,
                attempt.
              </p>
            </article>
          ))}
        </section>
      )}

    </div>
  );
}

/** Six dots, filled up to where the run is. One glance, no reading. */
function StageRail({ stage, state }: { stage: Stage; state: CertificateRun['state'] }) {
  const here = STAGE_ORDER.indexOf(stage);
  return (
    <ol className="mt-3 flex items-center gap-1" aria-label="Stage progress">
      {STAGE_ORDER.map((step, index) => {
        const done = index < here;
        const current = index === here;
        return (
          <li key={step} className="flex flex-1 flex-col gap-1">
            <span
              className={`h-1.5 rounded-full ${
                done
                  ? 'bg-green-500'
                  : current
                    ? state === 'blocked'
                      ? 'bg-red-500'
                      : 'bg-primary-500'
                    : 'bg-neutral-200'
              }`}
            />
            <span
              className={`truncate text-[10px] ${
                current ? 'font-medium text-neutral-800' : 'text-neutral-400'
              }`}
              title={STAGE_LABEL[step]}
            >
              {STAGE_LABEL[step]}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function RunPanel({
  run,
  refusal,
  outcome,
  score,
  notes,
  revokeReason,
  busy,
  onClose,
  onOutcome,
  onScore,
  onNotes,
  onRevokeReason,
  onRun,
  onRemediate,
  onRevoke,
}: {
  run: CertificateRun;
  refusal: CertificateRefusal | null;
  outcome: Outcome;
  score: string;
  notes: string;
  revokeReason: string;
  busy: boolean;
  onClose: () => void;
  onOutcome: (value: Outcome) => void;
  onScore: (value: string) => void;
  onNotes: (value: string) => void;
  onRevokeReason: (value: string) => void;
  onRun: (step: Step, body?: Record<string, unknown>) => void;
  onRemediate: () => void;
  onRevoke: (certificateId: number) => void;
}) {
  const { roles } = useRoles();
  const step = stepFor(run.stage);
  const mayAct = step ? roles.some((role) => step.roles.includes(role)) : false;
  const terminal = run.stage === 'student_release' && run.state === 'completed';

  return (
    <div className="rounded-lg border border-neutral-300 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold">
            {run.student} — {run.course}
          </h2>
          <p className="text-sm text-neutral-600">
            Attempt {run.attempt} · pass mark {run.pass_threshold} · opened{' '}
            {formatDate(run.created_at)}
          </p>
        </div>
        <button onClick={onClose} className="text-sm text-neutral-500 hover:text-neutral-800">
          Close
        </button>
      </div>

      <StageRail stage={run.stage} state={run.state} />

      {run.blocked_reason && (
        <div className="mt-4 rounded border border-red-200 bg-red-50 p-3">
          <p className="text-sm text-red-800">{run.blocked_reason}</p>
          <button
            disabled={busy}
            onClick={onRemediate}
            className="mt-2 rounded bg-red-700 px-3 py-1 text-xs font-medium text-white disabled:opacity-50"
          >
            Start a remediation attempt
          </button>
        </div>
      )}

      {refusal && (
        <div className="mt-4 rounded border border-amber-300 bg-amber-50 p-3">
          <p className="text-sm text-amber-900">{refusal.detail}</p>
          <p className="mt-1 font-mono text-xs text-amber-700">{refusal.code}</p>
        </div>
      )}

      {!terminal && run.state !== 'blocked' && (
        <div className="mt-4 border-t border-neutral-200 pt-4">
          <p className="text-sm text-neutral-700">
            Next step: <strong>{step?.label ?? '—'}</strong>
          </p>

          {step?.key === 'recordResult' && mayAct && (
            <div className="mt-3 flex flex-wrap items-end gap-3">
              <label className="text-xs">
                <span className="block text-neutral-600">Outcome</span>
                <select
                  value={outcome}
                  onChange={(e) => onOutcome(e.target.value as Outcome)}
                  className="mt-1 rounded border border-neutral-300 px-2 py-1 text-sm"
                >
                  {OUTCOME_CHOICES.map((choice) => (
                    <option key={choice} value={choice}>
                      {choice.replace('_', ' ')}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs">
                <span className="block text-neutral-600">Score (0–100)</span>
                <input
                  value={score}
                  onChange={(e) => onScore(e.target.value)}
                  className="mt-1 w-24 rounded border border-neutral-300 px-2 py-1 text-sm"
                />
              </label>
              <label className="flex-1 text-xs">
                <span className="block text-neutral-600">Notes</span>
                <input
                  value={notes}
                  onChange={(e) => onNotes(e.target.value)}
                  className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                />
              </label>
            </div>
          )}

          <button
            disabled={!step || !mayAct || busy}
            onClick={() =>
              onRun(step!, step!.key === 'recordResult' ? { outcome, score, notes } : undefined)
            }
            className="mt-3 rounded bg-primary-600 px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-40"
            title={
              step && !mayAct
                ? 'Your role does not hold this step — the API would refuse it anyway'
                : undefined
            }
          >
            {step?.label ?? 'Nothing to do'}
          </button>
        </div>
      )}

      {run.certificate && (
        <div className="mt-4 border-t border-neutral-200 pt-4">
          <p className="text-sm">
            {run.certificate.certificate_number}
            {run.certificate.is_revoked && (
              <span className="ml-2 text-xs text-red-700">
                revoked — {run.certificate.revocation_reason}
              </span>
            )}
          </p>
          {!run.certificate.is_revoked && (
            <div className="mt-2 flex flex-wrap items-end gap-2">
              <label className="flex-1 text-xs">
                <span className="block text-neutral-600">Reason to revoke</span>
                <input
                  value={revokeReason}
                  onChange={(e) => onRevokeReason(e.target.value)}
                  className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
                />
              </label>
              <button
                disabled={busy || !revokeReason.trim()}
                onClick={() => onRevoke(run.certificate!.id)}
                className="rounded border border-red-300 px-3 py-1 text-xs font-medium text-red-700 disabled:opacity-40"
              >
                Revoke
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
