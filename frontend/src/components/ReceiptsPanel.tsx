import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { listReceipts, receiptPdfUrl, type Receipt } from '@/api/receipts';

/**
 * Submission receipts panel.
 *
 * Students see their own receipts (confirmation number, item, kind,
 * submitted time, PDF). Staff see every receipt visible to them, with a
 * student search (a purely numeric entry is sent to the server as
 * ?student=<id>; text filters client-side over the loaded rows) and an
 * assignment/assessment filter built from the loaded rows.
 *
 * Limitation: the receipts API has no offering filter. Receipts are
 * narrowed to `offeringId` client-side only when the payload carries
 * offering info (offering / offering_id); otherwise all receipts visible
 * to the user are shown.
 */

function itemTitle(receipt: Receipt): string | null {
  if (receipt.assignment && typeof receipt.assignment === 'object') {
    return receipt.assignment.title;
  }
  if (receipt.assessment && typeof receipt.assessment === 'object') {
    return receipt.assessment.title;
  }
  return receipt.assignment_title ?? receipt.assessment_title ?? null;
}

function itemKey(receipt: Receipt): string | null {
  const title = itemTitle(receipt);
  if (title) return title;
  if (typeof receipt.assignment === 'number') return `assignment:${receipt.assignment}`;
  if (typeof receipt.assessment === 'number') return `assessment:${receipt.assessment}`;
  return null;
}

function receiptKind(receipt: Receipt): string {
  if (receipt.kind) return receipt.kind;
  if (receipt.assignment != null || receipt.assignment_title) return 'assignment';
  return 'assessment';
}

function studentName(receipt: Receipt): string | null {
  if (receipt.student && typeof receipt.student === 'object') return receipt.student.name;
  if (receipt.student_name) return receipt.student_name;
  const id = typeof receipt.student === 'number' ? receipt.student : receipt.student_id;
  return id != null ? `#${id}` : null;
}

function studentId(receipt: Receipt): number | null {
  if (receipt.student && typeof receipt.student === 'object') return receipt.student.id;
  if (typeof receipt.student === 'number') return receipt.student;
  return receipt.student_id ?? null;
}

function offeringOf(receipt: Receipt): number | null {
  return receipt.offering_id ?? receipt.offering ?? null;
}

function formatDate(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function ReceiptsPanel({
  offeringId,
  isStaff,
}: {
  offeringId: number;
  isStaff: boolean;
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const [itemFilter, setItemFilter] = useState('');

  const trimmed = search.trim();
  const numericStudentId = isStaff && /^\d+$/.test(trimmed) ? Number(trimmed) : undefined;

  const receiptsQuery = useQuery({
    queryKey: ['receipts', isStaff ? (numericStudentId ?? 'all') : 'own'],
    queryFn: () => listReceipts(numericStudentId != null ? { student: numericStudentId } : undefined),
  });
  const loaded = useMemo(() => receiptsQuery.data ?? [], [receiptsQuery.data]);

  // Keep every item title seen so far: a server-side student filter must
  // not shrink the assignment filter's options.
  const [knownItems, setKnownItems] = useState<string[]>([]);
  useEffect(() => {
    const titles = loaded.map(itemKey).filter((key): key is string => !!key);
    if (titles.length === 0) return;
    setKnownItems((current) => {
      const merged = [...new Set([...current, ...titles])].sort((a, b) => a.localeCompare(b));
      return merged.length === current.length ? current : merged;
    });
  }, [loaded]);

  const receipts = useMemo(() => {
    let rows = [...loaded];
    // Narrow to this offering only when the payload carries offering info.
    if (rows.some((row) => offeringOf(row) != null)) {
      rows = rows.filter((row) => offeringOf(row) === offeringId);
    }
    if (isStaff && trimmed) {
      const needle = trimmed.toLowerCase();
      rows = rows.filter((row) => {
        if (numericStudentId != null && studentId(row) === numericStudentId) return true;
        return (studentName(row) ?? '').toLowerCase().includes(needle);
      });
    }
    if (isStaff && itemFilter) {
      rows = rows.filter((row) => itemKey(row) === itemFilter);
    }
    rows.sort((a, b) => (b.submitted_at ?? '').localeCompare(a.submitted_at ?? ''));
    return rows;
  }, [loaded, offeringId, isStaff, trimmed, numericStudentId, itemFilter]);

  const hasFilters = isStaff && (trimmed !== '' || itemFilter !== '');

  return (
    <section className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-neutral-900">
          {t('receipts.title', { defaultValue: 'Submission receipts' })}
        </h2>
        {isStaff ? (
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder={t('receipts.searchStudent', {
                defaultValue: 'Search student name or ID',
              })}
              aria-label={t('receipts.searchStudent', {
                defaultValue: 'Search student name or ID',
              })}
              className="rounded border border-neutral-300 px-2 py-1 text-xs"
            />
            {knownItems.length > 0 ? (
              <select
                value={itemFilter}
                onChange={(event) => setItemFilter(event.target.value)}
                aria-label={t('receipts.filterItem', {
                  defaultValue: 'Filter by assignment or assessment',
                })}
                className="rounded border border-neutral-300 px-2 py-1 text-xs"
              >
                <option value="">
                  {t('receipts.allItems', { defaultValue: 'All assignments / assessments' })}
                </option>
                {knownItems.map((key) => (
                  <option key={key} value={key}>
                    {key}
                  </option>
                ))}
              </select>
            ) : null}
          </div>
        ) : null}
      </header>

      {receiptsQuery.isLoading ? (
        <p className="text-sm text-neutral-500">
          {t('receipts.loading', { defaultValue: 'Loading receipts…' })}
        </p>
      ) : receiptsQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error', { defaultValue: 'Something went wrong.' })}</p>
      ) : receipts.length === 0 ? (
        <div className="rounded-lg border border-neutral-200 bg-white p-10 text-center">
          <p className="text-sm text-neutral-600">
            {hasFilters
              ? t('receipts.noMatches', { defaultValue: 'No receipts match your filters.' })
              : t('receipts.empty', { defaultValue: 'No submission receipts yet' })}
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-neutral-200 bg-white">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-neutral-50 text-left">
                <th scope="col" className="px-3 py-2 font-medium text-neutral-500">
                  {t('receipts.confirmationNumber', { defaultValue: 'Confirmation number' })}
                </th>
                {isStaff ? (
                  <th scope="col" className="px-3 py-2 font-medium text-neutral-500">
                    {t('receipts.student', { defaultValue: 'Student' })}
                  </th>
                ) : null}
                <th scope="col" className="px-3 py-2 font-medium text-neutral-500">
                  {t('receipts.item', { defaultValue: 'Assignment / assessment' })}
                </th>
                <th scope="col" className="px-3 py-2 font-medium text-neutral-500">
                  {t('receipts.kind', { defaultValue: 'Kind' })}
                </th>
                <th scope="col" className="px-3 py-2 font-medium text-neutral-500">
                  {t('receipts.submittedAt', { defaultValue: 'Submitted' })}
                </th>
                <th scope="col" className="px-3 py-2 font-medium text-neutral-500">
                  {t('receipts.pdf', { defaultValue: 'PDF' })}
                </th>
              </tr>
            </thead>
            <tbody>
              {receipts.map((receipt) => (
                <tr key={receipt.id} className="border-t border-neutral-100">
                  <td className="px-3 py-2 font-mono text-neutral-800">
                    {receipt.receipt_id ?? '—'}
                  </td>
                  {isStaff ? (
                    <td className="px-3 py-2 text-neutral-700">{studentName(receipt) ?? '—'}</td>
                  ) : null}
                  <td className="px-3 py-2 text-neutral-700">
                    {itemTitle(receipt) ??
                      (receipt.attempt != null
                        ? t('receipts.attempt', {
                            defaultValue: 'Attempt #{{id}}',
                            id: receipt.attempt,
                          })
                        : '—')}
                  </td>
                  <td className="px-3 py-2 capitalize text-neutral-700">{receiptKind(receipt)}</td>
                  <td className="whitespace-nowrap px-3 py-2 text-neutral-700">
                    {formatDate(receipt.submitted_at)}
                  </td>
                  <td className="px-3 py-2">
                    <a
                      href={receiptPdfUrl(receipt.id)}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded border border-neutral-300 px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
                    >
                      {t('receipts.downloadPdf', { defaultValue: 'Download PDF' })}
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
