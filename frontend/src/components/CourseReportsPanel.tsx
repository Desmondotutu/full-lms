import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';

import {
  activityAnalyticsApi,
  saveReportBlob,
  type CourseReportResult,
  type ReportParams,
} from '@/api/activityAnalytics';

/**
 * Course Reports catalogue (P2 item 9, Blackboard G4 "Run Report"):
 * the five named reports with date-range / student parameters, an
 * inline JSON preview, and CSV/PDF downloads of the same result.
 * Instructor-only (API 403s learners) — mount inside the course
 * Analytics tab for staff.
 */

export function CourseReportsPanel({ offeringId }: { offeringId: number }) {
  const [slug, setSlug] = useState<string>('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [studentId, setStudentId] = useState<number | undefined>(undefined);
  const [result, setResult] = useState<CourseReportResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const catalogue = useQuery({
    queryKey: ['course-reports', offeringId],
    queryFn: async () => (await activityAnalyticsApi.reportCatalogue(offeringId)).data,
    enabled: !!offeringId,
  });
  // Student picker options come from the activity table payload.
  const students = useQuery({
    queryKey: ['student-activity', offeringId],
    queryFn: async () => (await activityAnalyticsApi.studentActivity(offeringId)).data,
    enabled: !!offeringId,
  });

  const reports = catalogue.data?.reports ?? [];
  const selected = reports.find((r) => r.slug === slug) ?? reports[0];
  const params: ReportParams = {
    date_from: dateFrom || undefined,
    date_to: dateTo || undefined,
    student_id: studentId,
  };
  const canRun = !!selected && (!selected.requires_student || !!studentId);

  const run = useMutation({
    mutationFn: async () =>
      (await activityAnalyticsApi.runReport(offeringId, selected!.slug, params)).data,
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: () => setError('Report failed. Check the parameters and try again.'),
  });

  const download = useMutation({
    mutationFn: async (format: 'csv' | 'pdf') => {
      const response = await activityAnalyticsApi.downloadReport(
        offeringId,
        selected!.slug,
        params,
        format,
      );
      saveReportBlob(response.data, selected!.slug, offeringId, format);
    },
    onError: () => setError('Download failed. Check the parameters and try again.'),
  });

  if (catalogue.isLoading) return <p className="text-sm text-neutral-500">Loading reports…</p>;
  if (catalogue.isError) {
    return <p className="text-sm text-danger-700">Could not load the reports catalogue.</p>;
  }

  return (
    <section className="rounded border border-neutral-200 bg-white p-3">
      <h4 className="text-sm font-semibold text-neutral-800">Course Reports</h4>
      <p className="text-xs text-neutral-500">
        Run a named report for this course, preview it, or download CSV/PDF.
      </p>

      <div className="mt-3 flex flex-wrap items-end gap-3 text-xs text-neutral-700">
        <label>
          Report
          <select
            value={selected?.slug ?? ''}
            onChange={(e) => {
              setSlug(e.target.value);
              setResult(null);
            }}
            className="mt-0.5 block rounded border border-neutral-300 px-2 py-1.5"
          >
            {reports.map((report) => (
              <option key={report.slug} value={report.slug}>
                {report.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          From
          <input
            type="date"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
            className="mt-0.5 block rounded border border-neutral-300 px-2 py-1"
          />
        </label>
        <label>
          To
          <input
            type="date"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
            className="mt-0.5 block rounded border border-neutral-300 px-2 py-1"
          />
        </label>
        <label>
          Student{selected?.requires_student ? ' (required)' : ' (optional)'}
          <select
            value={studentId ?? ''}
            onChange={(e) =>
              setStudentId(e.target.value ? Number(e.target.value) : undefined)
            }
            className="mt-0.5 block rounded border border-neutral-300 px-2 py-1.5"
          >
            <option value="">All students</option>
            {(students.data?.students ?? []).map((s) => (
              <option key={s.student_id} value={s.student_id}>
                {s.student_name}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          disabled={!canRun || run.isPending}
          onClick={() => run.mutate()}
          className="rounded bg-primary-600 px-3 py-1.5 font-medium text-white disabled:opacity-50"
        >
          {run.isPending ? 'Running…' : 'Run report'}
        </button>
        <button
          type="button"
          disabled={!canRun || download.isPending}
          onClick={() => download.mutate('csv')}
          className="rounded border border-neutral-300 px-3 py-1.5 font-medium hover:bg-neutral-50 disabled:opacity-50"
        >
          Download CSV
        </button>
        <button
          type="button"
          disabled={!canRun || download.isPending}
          onClick={() => download.mutate('pdf')}
          className="rounded border border-neutral-300 px-3 py-1.5 font-medium hover:bg-neutral-50 disabled:opacity-50"
        >
          Download PDF
        </button>
      </div>

      {selected ? <p className="mt-2 text-xs text-neutral-500">{selected.description}</p> : null}
      {error ? <p className="mt-2 text-xs text-danger-700">{error}</p> : null}

      {result ? (
        <div className="mt-3">
          <p className="text-xs text-neutral-500">
            {result.title} · {result.row_count} row{result.row_count === 1 ? '' : 's'} ·
            generated {new Date(result.generated_at).toLocaleString()}
          </p>
          {result.rows.length === 0 ? (
            <p className="mt-1 text-xs text-neutral-500">
              No data for the selected parameters.
            </p>
          ) : (
            <div className="mt-1 max-h-96 overflow-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="text-neutral-500">
                    {result.headers.map((header) => (
                      <th key={header} scope="col" className="py-1 pr-2 font-medium">
                        {header}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-neutral-100 text-neutral-800">
                  {result.rows.map((row, i) => (
                    <tr key={i}>
                      {row.map((cell, j) => (
                        <td key={j} className="py-1 pr-2">
                          {String(cell)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}
