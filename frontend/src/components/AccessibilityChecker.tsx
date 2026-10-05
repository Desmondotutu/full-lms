import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Modal } from '@/components/Modal';
import { accessibilityApi } from '@/api/contentDelivery';
import type { AccessibilityIssue, AccessibilityReport } from '@/types/models';

const SEVERITY_ORDER: Record<AccessibilityIssue['severity'], number> = {
  error: 0,
  warning: 1,
  info: 2,
};

function scoreTone(score: number): string {
  if (score >= 90) return 'text-green-700 bg-green-50 border-green-200';
  if (score >= 70) return 'text-amber-700 bg-amber-50 border-amber-200';
  return 'text-red-700 bg-red-50 border-red-200';
}

function severityBadge(severity: AccessibilityIssue['severity']): string {
  switch (severity) {
    case 'error':
      return 'bg-red-100 text-red-800';
    case 'warning':
      return 'bg-amber-100 text-amber-800';
    default:
      return 'bg-neutral-100 text-neutral-700';
  }
}

function IssueRow({ issue }: { issue: AccessibilityIssue }) {
  const { t } = useTranslation();
  return (
    <li className="border border-neutral-200 rounded-md px-3 py-2">
      <div className="flex items-center gap-2 flex-wrap">
        <span
          className={`text-xs px-1.5 py-0.5 rounded font-medium ${severityBadge(issue.severity)}`}
        >
          {t(`accessibility.severity.${issue.severity}`)}
        </span>
        <span className="text-xs text-neutral-400 font-mono">{issue.code}</span>
        {issue.selector && (
          <span className="text-xs text-neutral-400 font-mono">
            &lt;{issue.selector}&gt;{issue.line ? `:${issue.line}` : ''}
          </span>
        )}
      </div>
      <p className="text-sm text-neutral-700 mt-1">{issue.message}</p>
      {issue.fix && (
        <p className="text-xs text-neutral-500 mt-1">
          {t('accessibility.fixHint')} {issue.fix}
        </p>
      )}
    </li>
  );
}

/**
 * Ally-style accessibility checker (gap-analysis row #23).
 *
 * Everyone with access to the item can see the latest report and the
 * alternative-format inventory; only course staff can run a new check
 * (the API enforces this — POST is staff-only and audited).
 */
export function AccessibilityChecker({
  itemId,
  itemTitle,
  open,
  onClose,
  canRunCheck,
}: {
  itemId: number;
  itemTitle: string;
  open: boolean;
  onClose: () => void;
  canRunCheck: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();

  const reportQuery = useQuery({
    queryKey: ['accessibility-report', itemId],
    queryFn: async () => {
      const res = await accessibilityApi.latestReport(itemId);
      return res.data;
    },
    enabled: open,
    retry: false,
  });

  const formatsQuery = useQuery({
    queryKey: ['alternative-formats', itemId],
    queryFn: async () => {
      const res = await accessibilityApi.alternativeFormats(itemId);
      return res.data;
    },
    enabled: open,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['accessibility-report', itemId] });
    queryClient.invalidateQueries({ queryKey: ['alternative-formats', itemId] });
  };

  const runCheck = useMutation({
    mutationFn: () => accessibilityApi.runCheck(itemId),
    onSuccess: () => invalidate(),
    meta: { toast: { success: t('accessibility.checkDone') } },
  });

  const report: AccessibilityReport | null =
    reportQuery.isSuccess && reportQuery.data ? reportQuery.data : null;
  // 404 = no report yet — that is a valid state, not an error.
  const noReport = reportQuery.isError && !reportQuery.isSuccess;
  const reportMissing =
    reportQuery.isError &&
    (reportQuery.error as { response?: { status?: number } })?.response
      ?.status === 404;

  const issues = [...(report?.issues ?? [])].sort(
    (a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity],
  );
  const formats = formatsQuery.data?.formats ?? [];

  return (
    <Modal open={open} onClose={onClose} title={t('accessibility.title', { title: itemTitle })} wide>
      <div className="space-y-5">
        {canRunCheck && (
          <div className="flex items-center gap-3">
            <button
              onClick={() => runCheck.mutate()}
              disabled={runCheck.isPending}
              className="px-3 py-1.5 rounded-md bg-primary-600 text-white text-sm hover:bg-primary-700 disabled:opacity-50 transition-colors"
            >
              {runCheck.isPending
                ? t('accessibility.running')
                : report
                  ? t('accessibility.recheck')
                  : t('accessibility.runCheck')}
            </button>
            <p className="text-xs text-neutral-500">
              {t('accessibility.staffOnlyHint')}
            </p>
          </div>
        )}

        {reportQuery.isLoading ? (
          <p className="text-sm text-neutral-500">{t('accessibility.loading')}</p>
        ) : noReport && !reportMissing ? (
          <p className="text-sm text-red-600">{t('accessibility.loadError')}</p>
        ) : report ? (
          <section aria-label={t('accessibility.reportLabel')}>
            <div className="flex items-center gap-4 flex-wrap">
              <div
                className={`text-2xl font-bold px-3 py-1.5 rounded-lg border ${scoreTone(report.score)}`}
                aria-label={t('accessibility.scoreLabel', { score: report.score })}
              >
                {report.score}/100
              </div>
              <div className="text-xs text-neutral-500 space-y-0.5">
                <p>
                  {t('accessibility.checkType.' + report.check_type)}
                  {' · '}
                  {new Date(report.checked_at).toLocaleString()}
                </p>
                {report.checked_by_name && (
                  <p>{t('accessibility.checkedBy', { name: report.checked_by_name })}</p>
                )}
                <p>
                  {t('accessibility.issueCount', {
                    errors: report.error_count,
                    warnings: report.warning_count,
                  })}
                </p>
              </div>
            </div>

            <h4 className="text-sm font-semibold text-neutral-900 mt-4 mb-2">
              {t('accessibility.issues')}
            </h4>
            {issues.length === 0 ? (
              <p className="text-sm text-green-700">{t('accessibility.noIssues')}</p>
            ) : (
              <ul className="space-y-2 max-h-64 overflow-y-auto pr-1">
                {issues.map((issue, idx) => (
                  <IssueRow key={`${issue.code}-${issue.selector ?? ''}-${issue.line ?? ''}-${idx}`} issue={issue} />
                ))}
              </ul>
            )}
          </section>
        ) : (
          <p className="text-sm text-neutral-500">{t('accessibility.noReport')}</p>
        )}

        <section aria-label={t('accessibility.formatsLabel')}>
          <h4 className="text-sm font-semibold text-neutral-900 mb-2">
            {t('accessibility.formats')}
          </h4>
          {formatsQuery.isLoading ? (
            <p className="text-sm text-neutral-500">{t('accessibility.loading')}</p>
          ) : (
            <ul className="space-y-1.5">
              {formats.map((f) => (
                <li
                  key={f.format}
                  className="flex items-center justify-between gap-3 border border-neutral-200 rounded-md px-3 py-1.5"
                >
                  <span className="text-sm text-neutral-700">{f.label}</span>
                  {f.available ? (
                    <span className="text-xs px-1.5 py-0.5 rounded bg-green-100 text-green-800">
                      {t('accessibility.available')}
                    </span>
                  ) : (
                    <span className="text-xs px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-500" title={f.reason}>
                      {t('accessibility.unavailable')}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </Modal>
  );
}
