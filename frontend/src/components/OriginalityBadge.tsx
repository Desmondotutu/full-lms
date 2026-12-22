import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  checkSubmission,
  listForSubmission,
  similarityPercent,
  type OriginalityMatch,
  type OriginalityReport,
} from '@/api/originality';
import { Modal } from '@/components/Modal';
import { useToast } from '@/hooks/useToast';

/**
 * Originality (similarity) badge for one assignment submission (P0c).
 *
 * Self-contained: fetches the submission's reports, shows the latest
 * similarity as a colour-banded badge, and — when `canCheck` — a
 * Check / Re-check button that runs the internal peer comparison
 * (POST /api/originality/check_submission/). Clicking the badge opens
 * a modal with the matched sources and shared passages.
 *
 * Bands: <20% green, 20–50% amber, >50% red.
 */

function bandClasses(percent: number | null): string {
  if (percent === null) return 'bg-neutral-100 text-neutral-600';
  if (percent < 20) return 'bg-green-100 text-green-800';
  if (percent <= 50) return 'bg-amber-100 text-amber-800';
  return 'bg-red-100 text-red-800';
}

function formatPercent(percent: number): string {
  return `${percent.toFixed(percent % 1 === 0 ? 0 : 1)}%`;
}

function matchLabel(match: OriginalityMatch): string {
  if (match.source) return match.source;
  if (match.submission_id !== undefined) {
    return match.student_id !== undefined
      ? `Peer submission #${match.submission_id} (student #${match.student_id})`
      : `Peer submission #${match.submission_id}`;
  }
  if (match.attempt_id !== undefined) return `Peer attempt #${match.attempt_id}`;
  return 'Matched source';
}

function ReportDetail({ report }: { report: OriginalityReport }) {
  const percent = similarityPercent(report);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span
          className={`rounded-full px-2.5 py-1 text-sm font-semibold ${bandClasses(percent)}`}
        >
          {percent === null ? 'Not scored' : `${formatPercent(percent)} similar`}
        </span>
        <span className="text-sm text-neutral-500">
          {report.provider} check · {report.status}
          {report.checked_at
            ? ` · ${new Date(report.checked_at).toLocaleString()}`
            : ''}
        </span>
        {report.report_url && (
          <a
            href={report.report_url}
            target="_blank"
            rel="noreferrer"
            className="text-sm font-medium text-primary-600 hover:underline"
          >
            Full report
          </a>
        )}
      </div>

      {report.matches.length === 0 ? (
        <p className="text-sm text-neutral-600">
          No matching sources found among other submissions for this assignment.
        </p>
      ) : (
        <ul className="space-y-3">
          {report.matches.map((match, index) => (
            <li
              key={`${match.submission_id ?? match.attempt_id ?? index}-${index}`}
              className="rounded-lg border border-neutral-200 p-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-medium text-neutral-900">
                  {matchLabel(match)}
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 text-xs font-semibold ${bandClasses(match.similarity)}`}
                >
                  {formatPercent(match.similarity)}
                </span>
              </div>
              {match.passage && (
                <blockquote className="mt-2 border-l-2 border-neutral-300 pl-3 text-sm italic text-neutral-600">
                  “{match.passage}”
                </blockquote>
              )}
              {match.url && (
                <a
                  href={match.url}
                  target="_blank"
                  rel="noreferrer"
                  className="mt-1 inline-block text-sm font-medium text-primary-600 hover:underline"
                >
                  View source
                </a>
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-neutral-400">
        Internal check: compares the submission text (and plain-text
        attachments) against other students' latest submissions for the
        same assignment. Similarity is a flag for review, not proof of
        misconduct.
      </p>
    </div>
  );
}

export function OriginalityBadge({
  submissionId,
  canCheck,
}: {
  submissionId: number;
  canCheck: boolean;
}) {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const [detailOpen, setDetailOpen] = useState(false);
  const queryKey = ['originality', 'submission', submissionId];

  const reportsQuery = useQuery({
    queryKey,
    queryFn: () => listForSubmission(submissionId),
  });
  // Reports come back newest first.
  const latest = reportsQuery.data?.[0] ?? null;
  const percent = similarityPercent(latest);

  const checkMutation = useMutation({
    mutationFn: () => checkSubmission(submissionId),
    onSuccess: (report) => {
      queryClient.setQueryData<OriginalityReport[]>(queryKey, (old) => [
        report,
        ...(old ?? []),
      ]);
      const score = similarityPercent(report);
      toast(
        score === null
          ? 'Originality check complete.'
          : `Originality check complete: ${formatPercent(score)} similar.`,
        'success',
      );
    },
    onError: () => toast('Could not run the originality check.', 'error'),
  });

  if (reportsQuery.isLoading) {
    return <span className="text-xs text-neutral-400">Originality…</span>;
  }

  return (
    <span className="inline-flex items-center gap-2">
      {latest ? (
        <button
          type="button"
          onClick={() => setDetailOpen(true)}
          title="View originality report"
          className={`rounded-full px-2 py-0.5 text-xs font-semibold transition-opacity hover:opacity-80 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ${bandClasses(percent)}`}
        >
          {percent === null
            ? `Originality: ${latest.status}`
            : `${formatPercent(percent)} similar`}
        </button>
      ) : (
        <span className="text-xs text-neutral-400">
          {reportsQuery.isError ? 'Originality unavailable' : 'Not checked'}
        </span>
      )}
      {canCheck && (
        <button
          type="button"
          onClick={() => checkMutation.mutate()}
          disabled={checkMutation.isPending}
          className="rounded-md border border-neutral-300 px-2 py-0.5 text-xs font-medium text-neutral-700 transition-colors hover:bg-neutral-50 disabled:cursor-not-allowed disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
        >
          {checkMutation.isPending
            ? 'Checking…'
            : latest
              ? 'Re-check'
              : 'Check originality'}
        </button>
      )}
      {latest && (
        <Modal
          open={detailOpen}
          onClose={() => setDetailOpen(false)}
          title="Originality report"
        >
          <ReportDetail report={latest} />
        </Modal>
      )}
    </span>
  );
}
