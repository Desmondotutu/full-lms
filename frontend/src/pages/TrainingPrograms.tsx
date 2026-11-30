/**
 * Training Programs (Phase 2, Sprint 7 — TG-7.1).
 *
 * The program owner's surface: syllabi with their version workflow
 * (submit → approve → publish), the stages that hang off them with their
 * prerequisites, and the aircraft type catalogue with pilot certificates.
 *
 * Presentation only: every action calls an endpoint whose backend gate
 * (course.create / schedule.manage / an approver role) is the authority,
 * and a 403 renders as the inline error rather than a hidden failure.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  aircraftTypesApi,
  stagesApi,
  syllabiApi,
  syllabusVersionsApi,
  type AircraftType,
  type Syllabus,
  type SyllabusVersion,
  type TrainingStage,
} from '@/api/aviation';
import { institutionsApi } from '@/api/reference';
import { unpackList } from '@/api/pagination';
import { useRoles } from '@/hooks/useRoles';

const STATE_STYLE: Record<string, string> = {
  draft: 'bg-neutral-200 text-neutral-700',
  submitted: 'bg-amber-100 text-amber-800',
  approved: 'bg-green-100 text-green-800',
  published: 'bg-blue-100 text-blue-800',
  retired: 'bg-neutral-100 text-neutral-500',
};

function Badge({ state }: { state: string }) {
  return (
    <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${STATE_STYLE[state] ?? 'bg-neutral-100 text-neutral-600'}`}>
      {state}
    </span>
  );
}

export default function TrainingPrograms() {
  const { hasAnyRole } = useRoles();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [selectedSyllabusId, setSelectedSyllabusId] = useState<number | null>(null);
  const [newSyllabus, setNewSyllabus] = useState({ code: '', title: '', authority: 'easa' });
  const [showNewSyllabus, setShowNewSyllabus] = useState(false);

  const canAuthor = hasAnyRole(['institution_admin', 'platform_admin', 'course_admin', 'training_coordinator']);

  const institutionsQuery = useQuery({
    queryKey: ['institutions'],
    queryFn: async () => unpackList((await institutionsApi.list({ page_size: '100' })).data),
  });

  const syllabiQuery = useQuery({
    queryKey: ['aviation-syllabi'],
    queryFn: async () => unpackList((await syllabiApi.list({ page_size: '100' })).data),
  });

  const syllabi: Syllabus[] = syllabiQuery.data ?? [];
  const activeSyllabus = syllabi.find((s) => s.id === selectedSyllabusId) ?? syllabi[0] ?? null;

  const versionsQuery = useQuery({
    queryKey: ['aviation-versions', activeSyllabus?.id],
    queryFn: async () => unpackList(
      (await syllabusVersionsApi.list(
        activeSyllabus ? { syllabus: String(activeSyllabus.id) } : {},
      )).data,
    ),
    enabled: !!activeSyllabus,
  });

  const stagesQuery = useQuery({
    queryKey: ['aviation-stages', activeSyllabus?.id],
    queryFn: async () => unpackList(
      (await stagesApi.list(
        activeSyllabus ? { syllabus: String(activeSyllabus.id) } : {},
      )).data,
    ),
    enabled: !!activeSyllabus,
  });

  const typesQuery = useQuery({
    queryKey: ['aviation-aircraft-types'],
    queryFn: async () => unpackList((await aircraftTypesApi.list({ page_size: '100' })).data),
  });

  const versions: SyllabusVersion[] = versionsQuery.data ?? [];
  const stages: TrainingStage[] = stagesQuery.data ?? [];
  const aircraftTypes: AircraftType[] = typesQuery.data ?? [];

  const onError = (e: unknown) => {
    const err = e as { response?: { data?: { detail?: string } } };
    setError(err.response?.data?.detail ?? 'The server refused this action.');
  };

  const invalidate = (keys: string[]) =>
    keys.forEach((k) => queryClient.invalidateQueries({ queryKey: [k] }));

  const createSyllabus = useMutation({
    mutationFn: async () => {
      const institution = institutionsQuery.data?.[0];
      if (!institution) throw new Error('No institution exists yet.');
      return syllabiApi.create({ ...newSyllabus, institution: institution.id });
    },
    onSuccess: () => {
      setNewSyllabus({ code: '', title: '', authority: 'easa' });
      setShowNewSyllabus(false);
      setError(null);
      invalidate(['aviation-syllabi']);
    },
    onError,
  });

  const transition = useMutation({
    mutationFn: async ({ id, action }: { id: number; action: 'submit' | 'approve' | 'publish' }) => {
      if (action === 'submit') return syllabusVersionsApi.submit(id);
      if (action === 'approve') return syllabusVersionsApi.approve(id);
      return syllabusVersionsApi.publish(id);
    },
    onSuccess: () => {
      setError(null);
      invalidate(['aviation-versions', 'aviation-syllabi']);
    },
    onError,
  });

  const createVersion = useMutation({
    mutationFn: async () => {
      if (!activeSyllabus) throw new Error('Select a syllabus first.');
      return syllabusVersionsApi.create({
        syllabus: activeSyllabus.id,
        version_number: versions.length + 1,
        effective_from: new Date().toISOString().slice(0, 10),
        content: {},
      });
    },
    onSuccess: () => {
      setError(null);
      invalidate(['aviation-versions']);
    },
    onError,
  });

  return (
    <main className="mx-auto max-w-6xl p-6" aria-labelledby="training-programs-title">
      <header className="mb-6 flex items-start justify-between">
        <div>
          <h1 id="training-programs-title" className="text-2xl font-semibold">Training Programs</h1>
          <p className="mt-1 text-sm text-neutral-600">
            Syllabi, stage progression and aircraft type qualification.
          </p>
        </div>
        {canAuthor && (
          <button
            onClick={() => setShowNewSyllabus((v) => !v)}
            className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            + New Syllabus
          </button>
        )}
      </header>

      {error && (
        <div role="alert" className="mb-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">
          {error}
        </div>
      )}

      {showNewSyllabus && (
        <form
          className="mb-6 grid grid-cols-1 gap-3 rounded-lg border p-4 sm:grid-cols-4"
          onSubmit={(e) => { e.preventDefault(); createSyllabus.mutate(); }}
        >
          <label className="text-sm">
            Code
            <input
              required value={newSyllabus.code}
              onChange={(e) => setNewSyllabus({ ...newSyllabus, code: e.target.value })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            />
          </label>
          <label className="text-sm sm:col-span-2">
            Title
            <input
              required value={newSyllabus.title}
              onChange={(e) => setNewSyllabus({ ...newSyllabus, title: e.target.value })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            />
          </label>
          <label className="text-sm">
            Authority
            <select
              value={newSyllabus.authority}
              onChange={(e) => setNewSyllabus({ ...newSyllabus, authority: e.target.value })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            >
              {['easa', 'faa', 'icao', 'caac', 'casa', 'tcca', 'none'].map((a) => (
                <option key={a} value={a}>{a.toUpperCase()}</option>
              ))}
            </select>
          </label>
          <div className="sm:col-span-4">
            <button
              type="submit"
              disabled={createSyllabus.isPending}
              className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              Create syllabus
            </button>
          </div>
        </form>
      )}

      {syllabiQuery.isLoading ? (
        <p className="text-sm text-neutral-500">Loading syllabi…</p>
      ) : syllabi.length === 0 ? (
        <p className="rounded-lg bg-neutral-50 p-6 text-sm text-neutral-500">
          No syllabi yet. Create one to define your first training program.
        </p>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[280px_1fr]">
          <nav aria-label="Syllabi" className="rounded-lg border">
            <ul>
              {syllabi.map((s) => (
                <li key={s.id}>
                  <button
                    onClick={() => setSelectedSyllabusId(s.id)}
                    aria-current={activeSyllabus?.id === s.id || undefined}
                    className={`block w-full px-4 py-3 text-left text-sm hover:bg-neutral-50 ${
                      activeSyllabus?.id === s.id ? 'border-l-4 border-blue-600 bg-blue-50 font-medium' : ''
                    }`}
                  >
                    <span className="font-mono text-xs text-neutral-500">{s.code}</span>
                    <span className="block">{s.title}</span>
                    <span className="block text-xs text-neutral-500">
                      {s.authority !== 'none' ? s.authority.toUpperCase() : 'internal'}
                      {' · '}{s.stage_count ?? 0} stages
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>

          <section aria-label="Syllabus detail">
            {activeSyllabus && (
              <>
                <div className="mb-4 flex items-center justify-between">
                  <h2 className="text-lg font-medium">{activeSyllabus.title}</h2>
                  {canAuthor && (
                    <button
                      onClick={() => createVersion.mutate()}
                      disabled={createVersion.isPending}
                      className="rounded border px-3 py-1.5 text-sm hover:bg-neutral-50 disabled:opacity-50"
                    >
                      + New version
                    </button>
                  )}
                </div>

                <h3 className="mb-2 text-sm font-semibold uppercase tracking-wide text-neutral-500">
                  Versions
                </h3>
                <ul className="mb-6 divide-y rounded-lg border">
                  {versions.map((v) => (
                    <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                      <div className="text-sm">
                        <span className="font-mono">v{v.version_number}</span>{' '}
                        <Badge state={v.state} />{' '}
                        {v.effective_from && (
                          <span className="text-neutral-500">effective {v.effective_from}</span>
                        )}
                        {v.superseded_at && (
                          <span className="text-neutral-400"> · superseded</span>
                        )}
                      </div>
                      {canAuthor && (
                        <div className="flex gap-2">
                          {v.state === 'draft' && (
                            <button
                              onClick={() => transition.mutate({ id: v.id, action: 'submit' })}
                              className="rounded border px-3 py-1 text-xs hover:bg-neutral-50"
                            >
                              Submit
                            </button>
                          )}
                          {v.state === 'submitted' && (
                            <button
                              onClick={() => transition.mutate({ id: v.id, action: 'approve' })}
                              className="rounded border px-3 py-1 text-xs hover:bg-neutral-50"
                            >
                              Approve
                            </button>
                          )}
                          {v.state === 'approved' && (
                            <button
                              onClick={() => transition.mutate({ id: v.id, action: 'publish' })}
                              className="rounded bg-blue-600 px-3 py-1 text-xs text-white hover:bg-blue-700"
                            >
                              Publish
                            </button>
                          )}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>

                <h3 className="mb-2 text-sm font-semibold uppercase tracking-wide text-neutral-500">
                  Stages
                </h3>
                {stages.length === 0 ? (
                  <p className="text-sm text-neutral-500">No stages defined yet.</p>
                ) : (
                  <ol className="space-y-2">
                    {stages.map((st) => (
                      <li key={st.id} className="rounded-lg border px-4 py-3 text-sm">
                        <span className="font-mono text-xs text-neutral-500">{st.order}.</span>{' '}
                        <span className="font-medium">{st.title}</span>
                        {st.prerequisite_ids.length > 0 && (
                          <span className="ml-2 text-xs text-neutral-500">
                            requires {st.prerequisite_ids.length} prerequisite
                            {st.prerequisite_ids.length === 1 ? '' : 's'}
                          </span>
                        )}
                      </li>
                    ))}
                  </ol>
                )}
              </>
            )}
          </section>
        </div>
      )}

      <section aria-label="Aircraft types" className="mt-10">
        <h2 className="mb-2 text-lg font-medium">Aircraft types</h2>
        {aircraftTypes.length === 0 ? (
          <p className="text-sm text-neutral-500">
            No aircraft types recorded. Type certificates gate who can be scheduled on each.
          </p>
        ) : (
          <div className="overflow-hidden rounded-lg border">
            <table className="w-full text-sm">
              <thead className="bg-neutral-50 text-left text-xs uppercase tracking-wide text-neutral-500">
                <tr>
                  <th className="px-4 py-2">Type</th>
                  <th className="px-4 py-2">Manufacturer / model</th>
                  <th className="px-4 py-2">Simulator only</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {aircraftTypes.map((t) => (
                  <tr key={t.id}>
                    <td className="px-4 py-2 font-mono">{t.code}</td>
                    <td className="px-4 py-2">{[t.manufacturer, t.model].filter(Boolean).join(' ') || '—'}</td>
                    <td className="px-4 py-2">{t.simulator_only ? 'Yes' : 'No'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}
