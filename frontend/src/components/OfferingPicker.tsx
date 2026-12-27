/**
 * Course-offering picker.
 *
 * Replaces raw "Course offering id" number inputs: nobody should have to know
 * a database id to use a page, and typing one that does not exist only earns
 * a refusal. A native `<select>` keeps keyboard type-ahead for free.
 *
 * Scopes mirror the Gradebook selector, so the picker cannot offer a section
 * the caller would then be refused for:
 *
 * - `teach` — an instructor sees the sections they teach
 *   (`instructor_id=<me>`); admins and other staff roles see every offering,
 *   exactly as in Gradebook/Enrollments.
 * - `member` — `member=1`, the server-side course-membership gate (students).
 * - `all` — no filter.
 *
 * Pagination: the API serves 25 rows per page and does not honour a
 * `page_size` override, so this follows `next` links (capped) instead of
 * silently truncating the list at the first page.
 */
import { useEffect, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import apiClient from '@/api/client';
import { unpackList, type PaginatedResponse } from '@/api/pagination';
import { useAuth } from '@/hooks/useAuth';
import type { CourseOffering } from '@/types/models';

export type OfferingScope = 'teach' | 'member' | 'all';

export interface OfferingPickerProps {
  value: number | null;
  onChange: (offeringId: number | null) => void;
  scope: OfferingScope;
  /** Defaults to the translated "Course". */
  label?: string;
  disabled?: boolean;
}

const MAX_PAGES = 20; // 20 × 25/page = 500 offerings, same cap the raw list asked for.

async function fetchOfferings(params: Record<string, string>): Promise<CourseOffering[]> {
  const all: CourseOffering[] = [];
  let url: string | null = '/offerings/';
  let first = true;
  for (let page = 0; url && page < MAX_PAGES; page += 1) {
    const res: { data: PaginatedResponse<CourseOffering> | CourseOffering[] } =
      await apiClient.get(url, first ? { params: { page_size: '500', ...params } } : undefined);
    first = false;
    all.push(...unpackList(res.data));
    const next: string | null = Array.isArray(res.data) ? null : res.data.next;
    // DRF's `next` is absolute and already includes the /api prefix that
    // apiClient's baseURL adds; strip both or the follow-up request 404s
    // (same handling as adminListAll in api/admin.ts).
    if (next && next.startsWith('http')) {
      const u = new URL(next);
      url = u.pathname + u.search;
    } else {
      url = next;
    }
    if (url?.startsWith('/api/')) url = url.slice('/api'.length);
  }
  return all;
}

export function OfferingPicker({
  value,
  onChange,
  scope,
  label,
  disabled,
}: OfferingPickerProps) {
  const { t } = useTranslation();
  const { user } = useAuth();

  const params: Record<string, string> = {};
  if (scope === 'member') params.member = '1';
  if (scope === 'teach' && user?.role === 'instructor') {
    params.instructor_id = String(user.id);
  }

  const offerings = useQuery({
    queryKey: ['offering-picker', scope, user?.id, user?.role],
    queryFn: () => fetchOfferings(params),
    staleTime: 60_000,
  });
  const options = useMemo(() => offerings.data ?? [], [offerings.data]);

  // Nothing to choose when there is exactly one offering — select it, as the
  // Gradebook does, instead of leaving actions disabled above a one-item list.
  useEffect(() => {
    if (value === null && options.length === 1) onChange(options[0].id);
  }, [value, options, onChange]);

  // A selection that is no longer in the list (scope changed, section removed)
  // must not linger invisibly behind a blank-looking select.
  useEffect(() => {
    if (value !== null && offerings.isSuccess && !options.some((o) => o.id === value)) {
      onChange(null);
    }
  }, [value, offerings.isSuccess, options, onChange]);

  const optionLabel = (offering: CourseOffering) => {
    const head = [offering.course_code, offering.course_title].filter(Boolean).join(' · ');
    const tail = [
      offering.section
        ? t('aiOps.picker.section', { section: offering.section })
        : '',
      offering.term_name ? `(${offering.term_name})` : '',
    ]
      .filter(Boolean)
      .join(' ');
    return tail ? `${head} — ${tail}` : head;
  };

  const emptyMessage =
    scope === 'member'
      ? t('aiOps.picker.emptyMember')
      : scope === 'teach'
        ? t('aiOps.picker.emptyTeach')
        : t('aiOps.picker.emptyAll');

  return (
    <div className="text-sm">
      <label className="block">
        <span className="font-medium">{label ?? t('aiOps.picker.label')}</span>
        <select
          value={value ?? ''}
          disabled={disabled || offerings.isLoading || options.length === 0}
          onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
          className="mt-1 w-full rounded border px-2 py-1 text-sm disabled:opacity-50"
        >
          <option value="">
            {offerings.isLoading
              ? t('aiOps.picker.loading')
              : t('aiOps.picker.placeholder')}
          </option>
          {options.map((offering) => (
            <option key={offering.id} value={offering.id}>
              {optionLabel(offering)}
            </option>
          ))}
        </select>
      </label>
      {offerings.isError ? (
        <p className="mt-1 text-sm text-red-700">
          {t('aiOps.picker.loadError')}{' '}
          <button
            type="button"
            className="font-medium underline"
            onClick={() => offerings.refetch()}
          >
            {t('common.retry')}
          </button>
        </p>
      ) : offerings.isSuccess && options.length === 0 ? (
        <p className="mt-1 text-sm text-neutral-500">{emptyMessage}</p>
      ) : null}
    </div>
  );
}
