/**
 * Competency Dashboard (Phase 2, Sprint 9 — CBTA, Part III §3.2).
 *
 * Per-student competency progression under a framework: per-competency
 * averages, per-observable-behaviour last levels, and the framework
 * standard verdict. Framework import (EASA Area 100 KSA) is a one-click
 * program-owner action; grading happens at the point of instruction, this
 * page reads the aggregate.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  cbtaApi,
  type CompetencyFramework,
  type CompetencyProgress,
} from '@/api/aviation';
import { unpackList } from '@/api/pagination';
import { useAuth } from '@/hooks/useAuth';
import { useRoles } from '@/hooks/useRoles';

const CLUSTER_LABEL: Record<string, string> = {
  k: 'Knowledge',
  s: 'Skill',
  a: 'Attitude',
};

function levelColor(avg: number | null): string {
  if (avg === null) return 'bg-neutral-200';
  if (avg >= 4) return 'bg-green-500';
  if (avg >= 3) return 'bg-blue-500';
  if (avg >= 2) return 'bg-amber-500';
  return 'bg-red-500';
}

function CompetencyCard({
  row,
}: {
  row: CompetencyProgress['competencies'][number];
}) {
  const pct = row.average_level === null ? 0 : (row.average_level / 5) * 100;
  return (
    <div className="rounded-lg border border-neutral-200 bg-white p-4">
      <div className="flex items-baseline justify-between gap-2">
        <div>
          <span className="font-mono text-sm text-neutral-500">{row.competency.code}</span>
          <h3 className="font-medium text-neutral-900">{row.competency.title}</h3>
          <p className="text-xs text-neutral-500">
            {CLUSTER_LABEL[row.competency.cluster] ?? row.competency.cluster}
          </p>
        </div>
        <div className="text-right">
          <div className="text-lg font-semibold text-neutral-900">
            {row.average_level === null ? '—' : `${row.average_level} / 5`}
          </div>
          {row.meets_standard !== null && (
            <span
              className={`text-xs font-medium ${
                row.meets_standard ? 'text-green-700' : 'text-red-700'
              }`}
            >
              {row.meets_standard ? 'Meets standard' : 'Below standard'}
            </span>
          )}
        </div>
      </div>
      <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-neutral-100">
        <div
          className={`h-full rounded-full ${levelColor(row.average_level)}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <ul className="mt-3 space-y-1">
        {row.behaviours.map((b) => (
          <li key={b.observable_behaviour.id} className="flex items-start gap-2 text-sm">
            <span className="mt-0.5 font-mono text-xs text-neutral-500">
              {b.observable_behaviour.code}
            </span>
            <span className="flex-1 text-neutral-700">{b.observable_behaviour.description}</span>
            <span
              className={`rounded px-1.5 py-0.5 text-xs font-medium ${
                b.last_level === null
                  ? 'bg-neutral-100 text-neutral-500'
                  : b.last_level >= 3
                    ? 'bg-green-100 text-green-800'
                    : 'bg-amber-100 text-amber-800'
              }`}
            >
              {b.last_level ?? 'n/a'}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function CompetencyDashboard() {
  const { hasAnyRole } = useRoles();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  // Learners land on their own progression; staff type an ID to review
  // someone else's. (The backend re-checks the read rule either way.)
  const staffView = hasAnyRole(['institution_admin', 'platform_admin', 'course_admin', 'training_coordinator', 'chief_flight_instructor', 'instructor']);
  const [studentIdInput, setStudentIdInput] = useState('');
  const effectiveStudentId = staffView
    ? (Number(studentIdInput) || null)
    : (user?.id ?? null);

  const canImport = hasAnyRole(['institution_admin', 'platform_admin', 'course_admin', 'training_coordinator']);

  const frameworksQuery = useQuery({
    queryKey: ['competency-frameworks', 'active'],
    queryFn: async () =>
      unpackList((await cbtaApi.frameworks({ active: '1', page_size: '50' })).data),
  });

  const frameworks = frameworksQuery.data ?? [];
  const [selectedFrameworkId, setSelectedFrameworkId] = useState<number | null>(null);
  const framework: CompetencyFramework | null =
    frameworks.find((f) => f.id === selectedFrameworkId) ?? frameworks[0] ?? null;

  const progressQuery = useQuery({
    queryKey: ['cbta-progress', framework?.id, effectiveStudentId],
    enabled: Boolean(framework && effectiveStudentId),
    queryFn: async () => {
      const res = await cbtaApi.progress(framework!.id, effectiveStudentId!);
      return res.data as CompetencyProgress;
    },
  });

  const importMutation = useMutation({
    mutationFn: () => cbtaApi.importEasa100Ksa(),
    onSuccess: () => {
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ['competency-frameworks'] });
    },
    onError: (e: unknown) => {
      const msg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(msg ?? 'Import failed.');
    },
  });

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">Competency Dashboard</h1>
          <p className="text-sm text-neutral-600">
            CBTA progression per student — EASA Area 100 KSA observable behaviours.
          </p>
        </div>
        {canImport && (
          <button
            type="button"
            className="rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            onClick={() => importMutation.mutate()}
            disabled={importMutation.isPending}
          >
            {importMutation.isPending ? 'Importing…' : 'Import EASA 100 KSA'}
          </button>
        )}
      </header>

      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800">
          {error}
        </div>
      )}

      <div className="flex flex-wrap items-end gap-4">
        <label className="text-sm">
          <span className="mb-1 block font-medium text-neutral-700">Framework</span>
          <select
            className="min-w-64 rounded-md border border-neutral-300 bg-white px-3 py-1.5"
            value={framework?.id ?? ''}
            onChange={(e) => setSelectedFrameworkId(Number(e.target.value) || null)}
          >
            {frameworks.length === 0 && <option value="">No frameworks imported</option>}
            {frameworks.map((f) => (
              <option key={f.id} value={f.id}>
                {f.code} v{f.version} — {f.title}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="mb-1 block font-medium text-neutral-700">Student ID</span>
          <input
            className="w-32 rounded-md border border-neutral-300 px-3 py-1.5"
            value={studentIdInput}
            placeholder={staffView ? 'e.g. 42' : String(user?.id ?? '')}
            disabled={!staffView}
            onChange={(e) => setStudentIdInput(e.target.value.replace(/[^0-9]/g, ''))}
          />
        </label>
      </div>

      {framework && effectiveStudentId && progressQuery.data && (
        <>
          <div className="rounded-lg border border-neutral-200 bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="font-medium text-neutral-900">Framework average</h2>
                <p className="text-sm text-neutral-600">
                  {progressQuery.data.behaviours_observed} of{' '}
                  {progressQuery.data.behaviours_total} behaviours observed
                </p>
              </div>
              <div className="text-right">
                <div className="text-2xl font-semibold text-neutral-900">
                  {progressQuery.data.framework_average === null
                    ? '—'
                    : `${progressQuery.data.framework_average} / 5`}
                </div>
                <span
                  className={`text-sm font-medium ${
                    progressQuery.data.meets_standard ? 'text-green-700' : 'text-red-700'
                  }`}
                >
                  {progressQuery.data.meets_standard === null
                    ? 'No assessments yet'
                    : progressQuery.data.meets_standard
                      ? 'Meets the framework standard'
                      : 'Below the framework standard'}
                </span>
              </div>
            </div>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            {progressQuery.data.competencies.map((row) => (
              <CompetencyCard key={row.competency.id} row={row} />
            ))}
          </div>
        </>
      )}

      {framework && effectiveStudentId && progressQuery.isLoading && (
        <p className="text-sm text-neutral-500">Loading progress…</p>
      )}

      {(!framework || !effectiveStudentId) && (
        <p className="text-sm text-neutral-500">
          {staffView
            ? 'Pick a framework and a student ID to see competency progression.'
            : 'No competency framework has been imported yet.'}
        </p>
      )}
    </div>
  );
}
