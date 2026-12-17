/**
 * Live classroom page (Phase 3, Sprint 17).
 *
 * One page serves four roles, because the differences are all in what the
 * service will let them do:
 *
 * - an **instructor or host** schedules, ends and cancels, and reads the
 *   register and every recording;
 * - a **student** sees the classes on their courses, joins with one click,
 *   and sees only the recordings they are entitled to — a withheld recording
 *   is *absent* from their list rather than present and greyed out;
 * - everyone can open a class row and see the stage rail.
 */
import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/hooks/useToast';
import { useRoles } from '@/hooks/useRoles';
import {
  campusInstant,
  campusParts,
  formatWhen,
  rememberCampusTimezone,
} from '@/lib/campusTime';
import {
  STATUS_STYLE,
  asLiveRefusal,
  isPermissionRefusal,
  isJoinable,
  liveSessionsApi,
  type LiveRecording,
  type LiveSession,
} from '@/api/liveSessions';

/**
 * `datetime-local` wants `YYYY-MM-DDTHH:mm`, and the wall clock it means is
 * the *campus's* — the same clock the list is rendered on. Using the laptop's
 * zone here made a class scheduled at 10:00 land at 09:00 campus time.
 */
function toLocalInput(iso: string): string {
  const { day, hour, minute } = campusParts(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${day}T${pad(hour)}:${pad(minute)}`;
}

/** A `datetime-local` pick in campus zone → an unambiguous instant. */
function fromLocalInput(value: string): string {
  const [day, clock] = value.split('T');
  const [hour, minute] = (clock ?? '00:00').split(':').map(Number);
  return campusInstant(day, hour || 0, minute || 0);
}

function formatDuration(seconds: number): string {
  if (!seconds) return '—';
  const mins = Math.round(seconds / 60);
  return mins >= 60 ? `${Math.floor(mins / 60)}h ${mins % 60}m` : `${mins}m`;
}

export default function LiveClasses() {
  const { toast } = useToast();
  const { hasAnyRole } = useRoles();
  const queryClient = useQueryClient();

  const mayHost = hasAnyRole([
    'instructor', 'chief_flight_instructor', 'live_session_host',
    'institution_admin', 'platform_admin', 'course_admin', 'training_coordinator',
  ]);

  const [selected, setSelected] = useState<LiveSession | null>(null);
  const [refusal, setRefusal] = useState<{ code: string; detail: string } | null>(null);

  // ── the form ──────────────────────────────────────────────────────────
  const [offering, setOffering] = useState('');
  const [provider, setProvider] = useState('');
  const [title, setTitle] = useState('');
  const [startsAt, setStartsAt] = useState(() =>
    toLocalInput(new Date(Date.now() + 60 * 60 * 1000).toISOString()));
  const [minutes, setMinutes] = useState('60');
  const [agenda, setAgenda] = useState('');
  const [release, setRelease] = useState(false);

  const sessions = useQuery({
    queryKey: ['live-sessions'],
    queryFn: async () => (await liveSessionsApi.list()).data,
  });

  // The list names the zone its instants are read in; the form writes on that
  // same wall clock, so both go through `campusTime`.
  rememberCampusTimezone(sessions.data?.timezone);

  const offerings = useQuery({
    queryKey: ['live-offerings'],
    queryFn: async () => (await liveSessionsApi.offerings()).data,
    enabled: mayHost,
  });

  const providers = useQuery({
    queryKey: ['live-providers'],
    queryFn: async () => (await liveSessionsApi.providers()).data,
    enabled: mayHost,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['live-sessions'] });
  };

  const refuse = (error: unknown, fallback: string) => {
    const parsed = asLiveRefusal(error);
    if (parsed) setRefusal({ code: parsed.code, detail: parsed.detail });
    else setRefusal({ code: 'error', detail: fallback });
    if (isPermissionRefusal(error)) toast(parsed?.detail ?? fallback, 'error');
    else toast(parsed?.detail ?? fallback, 'error');
  };

  const schedule = useMutation({
    mutationFn: () =>
      liveSessionsApi.schedule({
        course_offering: Number(offering),
        provider: provider as never,
        title,
        // `datetime-local` is deliberately naive, and the wall clock it means
        // is the campus's, not the browser's — resolve it against that zone.
        starts_at: fromLocalInput(startsAt),
        duration_minutes: Number(minutes),
        agenda,
        student_recording_access: release,
      }),
    onSuccess: (response) => {
      setRefusal(null);
      setTitle('');
      setAgenda('');
      setSelected(response.data);
      invalidate();
      toast('Live class scheduled and posted to the calendar.', 'success');
    },
    onError: (error) => refuse(error, 'That class could not be scheduled.'),
  });

  const endClass = useMutation({
    mutationFn: (id: number) => liveSessionsApi.end(id),
    onSuccess: (response) => {
      setRefusal(null);
      setSelected(response.data);
      invalidate();
      toast('Class ended.', 'success');
    },
    onError: (error) => refuse(error, 'That class could not be ended.'),
  });

  const cancelClass = useMutation({
    mutationFn: (id: number) => liveSessionsApi.cancel(id),
    onSuccess: (response) => {
      setRefusal(null);
      setSelected(response.data);
      invalidate();
      toast('Class cancelled. Its calendar entry has gone too.', 'success');
    },
    onError: (error) => refuse(error, 'That class could not be cancelled.'),
  });

  const join = useMutation({
    mutationFn: (id: number) => liveSessionsApi.join(id),
    onSuccess: (response) => {
      setRefusal(null);
      // The launch url is signed server-side and single-use. A new tab,
      // because a room takes over the window it opens in.
      window.open(response.data.launch_url, '_blank', 'noopener');
      invalidate();
    },
    onError: (error) => refuse(error, 'You cannot join that class.'),
  });

  const availableProviders = useMemo(
    () => (providers.data?.results ?? []).filter((p) => p.is_available),
    [providers.data],
  );
  const unavailableProviders = useMemo(
    () => (providers.data?.results ?? []).filter((p) => !p.is_available),
    [providers.data],
  );

  const rows = sessions.data?.results ?? [];
  const live = rows.filter((r) => r.status === 'live');
  const upcoming = rows.filter((r) => r.status === 'scheduled');
  const past = rows.filter((r) => r.status === 'ended' || r.status === 'cancelled');

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Live classes</h1>
        <p className="text-sm text-neutral-600">
          Meet and Zoom inside the course, joined with one click and no second
          login. Attendance is written by the launch itself — nobody ticks a
          register.
        </p>
      </header>

      {mayHost && (
        <section className="rounded-lg border border-neutral-200 bg-white p-5">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
            Schedule a live class
          </h2>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <label className="text-xs">
              <span className="block text-neutral-600">Course</span>
              <select
                value={offering}
                onChange={(e) => setOffering(e.target.value)}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              >
                <option value="">Choose a course…</option>
                {(offerings.data?.results ?? []).map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.code} — {o.course} (section {o.section})
                  </option>
                ))}
              </select>
            </label>

            <label className="text-xs">
              <span className="block text-neutral-600">Provider</span>
              <select
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              >
                <option value="">Choose a provider…</option>
                {availableProviders.map((p) => (
                  <option key={p.key} value={p.key}>{p.name}</option>
                ))}
              </select>
            </label>

            <label className="text-xs">
              <span className="block text-neutral-600">Title</span>
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Radio navigation — live briefing"
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            </label>

            <label className="text-xs">
              <span className="block text-neutral-600">Starts</span>
              <input
                type="datetime-local"
                value={startsAt}
                onChange={(e) => setStartsAt(e.target.value)}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            </label>

            <label className="text-xs">
              <span className="block text-neutral-600">Minutes</span>
              <input
                type="number"
                min={5}
                value={minutes}
                onChange={(e) => setMinutes(e.target.value)}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            </label>

            <label className="flex items-end gap-2 text-xs pb-2">
              <input
                type="checkbox"
                checked={release}
                onChange={(e) => setRelease(e.target.checked)}
              />
              <span className="text-neutral-700">
                Release the recording to students afterwards
              </span>
            </label>
          </div>

          <label className="mt-3 block text-xs">
            <span className="block text-neutral-600">Agenda (optional)</span>
            <textarea
              value={agenda}
              onChange={(e) => setAgenda(e.target.value)}
              rows={2}
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>

          <button
            disabled={schedule.isPending || !offering || !provider || !title.trim()}
            onClick={() => schedule.mutate()}
            className="mt-3 rounded bg-primary-600 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
          >
            Schedule
          </button>

          {unavailableProviders.length > 0 && (
            <p className="mt-3 text-xs text-neutral-500">
              Not available:{' '}
              {unavailableProviders.map((p) => `${p.name} — ${p.unavailable_reason}`).join('; ')}
            </p>
          )}
        </section>
      )}

      {refusal && (
        <div className="rounded border border-amber-300 bg-amber-50 p-3">
          <p className="text-sm text-amber-900">{refusal.detail}</p>
          <p className="mt-1 font-mono text-xs text-amber-700">{refusal.code}</p>
        </div>
      )}

      {selected && <ClassPanel session={selected} mayHost={mayHost}
        onClose={() => setSelected(null)}
        onJoin={() => join.mutate(selected.id)}
        onEnd={() => endClass.mutate(selected.id)}
        onCancel={() => cancelClass.mutate(selected.id)}
        busy={join.isPending || endClass.isPending || cancelClass.isPending}
        canReadRegister={mayHost}
      />}

      {sessions.isLoading && <p className="text-sm text-neutral-500">Loading classes…</p>}

      {live.length > 0 && (
        <SessionTable caption="Running now" rows={live} onOpen={setSelected} />
      )}
      {upcoming.length > 0 && (
        <SessionTable caption="Scheduled" rows={upcoming} onOpen={setSelected} />
      )}
      {past.length > 0 && (
        <SessionTable caption="Finished" rows={past} onOpen={setSelected} />
      )}

      {sessions.data?.count === 0 && (
        <p className="text-sm text-neutral-600">
          No live classes yet. {mayHost ? 'Schedule one above.' : 'Your instructor has not scheduled any.'}
        </p>
      )}
    </div>
  );
}

function SessionTable({
  caption, rows, onOpen,
}: {
  caption: string;
  rows: LiveSession[];
  onOpen: (session: LiveSession) => void;
}) {
  return (
    <section className="space-y-2">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-neutral-500">
        {caption} ({rows.length})
      </h2>
      <div className="overflow-hidden rounded-lg border border-neutral-200 bg-white">
        <table className="min-w-full divide-y divide-neutral-200 text-sm">
          <thead className="bg-neutral-50 text-left text-xs uppercase text-neutral-500">
            <tr>
              <th className="px-3 py-2">Class</th>
              <th className="px-3 py-2">Course</th>
              <th className="px-3 py-2">When</th>
              <th className="px-3 py-2">Provider</th>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">Turned up</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {rows.map((s) => (
              <tr key={s.id} className="cursor-pointer hover:bg-neutral-50"
                onClick={() => onOpen(s)}>
                <td className="px-3 py-2">{s.title}</td>
                <td className="px-3 py-2">{s.course_code}</td>
                <td className="px-3 py-2">{formatWhen(s.starts_at)}</td>
                <td className="px-3 py-2">{s.provider_name}</td>
                <td className="px-3 py-2">
                  <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[s.status]}`}>
                    {s.status_display}
                  </span>
                </td>
                <td className="px-3 py-2">{s.attendance_count || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function ClassPanel({
  session, mayHost, canReadRegister, busy, onClose, onJoin, onEnd, onCancel,
}: {
  session: LiveSession;
  mayHost: boolean;
  canReadRegister: boolean;
  busy: boolean;
  onClose: () => void;
  onJoin: () => void;
  onEnd: () => void;
  onCancel: () => void;
}) {
  const register = useQuery({
    queryKey: ['live-register', session.id],
    queryFn: async () => (await liveSessionsApi.register(session.id)).data,
    enabled: canReadRegister,
    retry: false,
  });

  const recordings = useQuery({
    queryKey: ['live-recordings', session.id],
    queryFn: async () => (await liveSessionsApi.recordings(session.id)).data,
    retry: false,
  });

  return (
    <section className="rounded-lg border border-neutral-300 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold">{session.title}</h2>
          <p className="text-sm text-neutral-600">
            {session.course_code} · {session.provider_name} ·{' '}
            {formatWhen(session.starts_at)} · {session.duration_minutes} min
          </p>
        </div>
        <button onClick={onClose} className="text-sm text-neutral-500 hover:text-neutral-800">
          Close
        </button>
      </div>

      {session.agenda && <p className="mt-2 text-sm text-neutral-700">{session.agenda}</p>}

      <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-neutral-200 pt-4">
        <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[session.status]}`}>
          {session.status_display}
        </span>
        {isJoinable(session) && (
          <button
            disabled={busy}
            onClick={onJoin}
            className="rounded bg-green-700 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
          >
            Join with one click
          </button>
        )}
        {mayHost && session.status === 'scheduled' && (
          <>
            <button
              disabled={busy}
              onClick={onEnd}
              className="rounded border border-neutral-300 px-3 py-1.5 text-xs font-medium"
            >
              End it now
            </button>
            <button
              disabled={busy}
              onClick={onCancel}
              className="rounded border border-red-300 px-3 py-1.5 text-xs font-medium text-red-700"
            >
              Cancel
            </button>
          </>
        )}
      </div>

      {session.status === 'ended' && (
        <div className="mt-4 border-t border-neutral-200 pt-4">
          <h3 className="text-sm font-semibold">Recordings</h3>
          {recordings.isLoading && <p className="text-sm text-neutral-500">Checking…</p>}
          {recordings.isError && (
            <p className="text-sm text-neutral-600">
              You are not entitled to this recording.
            </p>
          )}
          {recordings.data?.length === 0 && (
            <p className="mt-1 text-sm text-neutral-600">
              {mayHost
                ? 'No recording has been attached to this class yet.'
                : 'No recording has been released for this class.'}
            </p>
          )}
          <ul className="mt-2 space-y-2">
            {(recordings.data ?? []).map((r: LiveRecording) => (
              <li key={r.id} className="flex items-center justify-between gap-3 text-sm">
                <span>{r.title}</span>
                <span className="flex items-center gap-3 text-xs text-neutral-600">
                  <span>{formatDuration(r.duration_seconds)}</span>
                  <a
                    className="rounded border border-neutral-300 px-2 py-1 font-medium text-neutral-800 hover:bg-neutral-50"
                    href={r.download_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Play
                  </a>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {canReadRegister && (
        <div className="mt-4 border-t border-neutral-200 pt-4">
          <h3 className="text-sm font-semibold">Register</h3>
          <p className="text-xs text-neutral-500">
            Written by the LTI launch, not by hand — every row cites the launch
            that produced it.
          </p>
          {register.isLoading && <p className="mt-1 text-sm text-neutral-500">Loading…</p>}
          {register.isError && (
            <p className="mt-1 text-sm text-neutral-600">
              You may not read this register.
            </p>
          )}
          {register.data && (
            <div className="mt-2 grid gap-4 sm:grid-cols-2">
              <div>
                <h4 className="text-xs font-semibold uppercase text-neutral-500">
                  Turned up ({register.data.counts.attended})
                </h4>
                <ul className="mt-1 space-y-1 text-sm">
                  {register.data.attended.map((row) => (
                    <li key={row.user} className="flex justify-between gap-2">
                      <span>
                        {row.student}
                        {row.is_host && <span className="ml-1 text-xs text-neutral-500">(host)</span>}
                      </span>
                      <span className="text-xs text-neutral-600">
                        {row.join_count > 1 && `rejoined ×${row.join_count} · `}
                        {row.minutes_attended} min
                      </span>
                    </li>
                  ))}
                  {register.data.attended.length === 0 && (
                    <li className="text-neutral-500">Nobody has launched into it yet.</li>
                  )}
                </ul>
              </div>
              <div>
                <h4 className="text-xs font-semibold uppercase text-neutral-500">
                  Did not show ({register.data.counts.absent})
                </h4>
                <ul className="mt-1 space-y-1 text-sm">
                  {register.data.absent.map((row) => (
                    <li key={row.enrollment}>{row.student}</li>
                  ))}
                  {register.data.absent.length === 0 && (
                    <li className="text-neutral-500">Everyone on the roster was here.</li>
                  )}
                </ul>
              </div>
            </div>
          )}
        </div>
      )}

      {!canReadRegister && session.status === 'ended' && (
        <p className="mt-4 text-xs text-neutral-500">
          Attendance for a live class is not shown to students.
        </p>
      )}
    </section>
  );
}
