/**
 * Scheduling (Phase 2, Sprint 10 — Part III §3.2 scheduling).
 *
 * The dispatcher's surface:
 * - **Bookings** over aircraft (type or tail), instructors and students,
 *   with a personal view (your own slots) and an operational view (the
 *   whole schedule, schedulers only) — the sprint's calendar-visibility
 *   task; the unified calendar is the separate /schedule surface.
 * - **Refusals you can act on**: a 409 renders its code, the plain-English
 *   why, and the alternative slots the backend suggests — one click books
 *   one instead.
 * - **Duty time**: your ledger (day/week/consecutive days against the
 *   active policy) plus the warnings the API attaches to a booking that
 *   lands close to a limit.
 * - **Policies** (schedulers): the configurable regulatory limits.
 *
 * Presentation only — every write is re-gated server-side by
 * schedule.manage, and the type-certificate/prerequisite/duty refusals
 * are shown, never worked around in the client.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  asRefusal,
  bookingsApi,
  dutyPoliciesApi,
  dutyStatusApi,
  schedulePeopleApi,
  type BookingInput,
  type BookingType,
  type DutyIssue,
  type DutyReport,
  type ResourceBooking,
  type SchedulePerson,
  type SchedulingAlternative,
} from '@/api/scheduling';
import { aircraftTypesApi, stagesApi, type AircraftType, type TrainingStage } from '@/api/aviation';
import { unpackList } from '@/api/pagination';
import { campusParts, campusTimezone, rememberCampusTimezone } from '@/lib/campusTime';
import { useRoles } from '@/hooks/useRoles';
import { useToast } from '@/hooks/useToast';

const STATUS_STYLE: Record<string, string> = {
  scheduled: 'bg-blue-100 text-blue-800',
  completed: 'bg-green-100 text-green-800',
  cancelled: 'bg-neutral-100 text-neutral-500',
};

const REFUSAL_HEADLINE: Record<string, string> = {
  conflict: 'Double-booked',
  duty: 'Duty-time limit',
  type_certificate: 'Not certificated on this type',
  prerequisite: 'Prerequisites not met',
};

/**
 * Wall clocks on this page are the campus's (`settings.TIME_ZONE`), which the
 * bookings payload names. Formatting them on the reader's laptop showed a
 * 10:00 slot as 11:00 one zone over, and the form then booked the wrong hour.
 */
function localInputValue(iso: string): string {
  const { day, hour, minute } = campusParts(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${day}T${pad(hour)}:${pad(minute)}`;
}

function formatRange(booking: ResourceBooking): string {
  const timeZone = campusTimezone();
  const start = new Date(booking.start_at);
  const end = new Date(booking.end_at);
  const day = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', timeZone })
    .format(start);
  const time = (d: Date) =>
    new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', timeZone }).format(d);
  return `${day} · ${time(start)}–${time(end)} (${booking.duration_minutes}m)`;
}

function emptyBooking(): BookingInput {
  const start = new Date();
  start.setMinutes(0, 0, 0);
  start.setHours(start.getHours() + 1);
  const end = new Date(start);
  end.setHours(end.getHours() + 1);
  return {
    booking_type: 'flight',
    aircraft_type: null,
    tail_number: '',
    student: null,
    instructor: null,
    stage: null,
    start_at: localInputValue(start.toISOString()),
    end_at: localInputValue(end.toISOString()),
    purpose: '',
  };
}

function DutyBar({ label, used, limit, warned, breached }: {
  label: string; used: number; limit: number; warned: boolean; breached: boolean;
}) {
  const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between text-xs text-neutral-600">
        <span>{label}</span>
        <span className={breached ? 'font-semibold text-red-700' : warned ? 'font-semibold text-amber-700' : ''}>
          {used.toFixed(1)} / {limit.toFixed(1)}h
        </span>
      </div>
      <div className="mt-1 h-2 w-full rounded bg-neutral-200" role="presentation">
        <div
          className={`h-2 rounded ${breached ? 'bg-red-600' : warned ? 'bg-amber-500' : 'bg-blue-600'}`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export default function Scheduling() {
  const { hasAnyRole } = useRoles();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const canSchedule = hasAnyRole([
    'institution_admin', 'platform_admin', 'course_admin', 'training_coordinator',
  ]);

  const [operational, setOperational] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<BookingInput>(emptyBooking);
  const [refusal, setRefusal] = useState<{ code: string; detail: string; alternatives: SchedulingAlternative[] } | null>(null);
  const [warnings, setWarnings] = useState<DutyIssue[]>([]);
  const [dutyFor, setDutyFor] = useState<string>('');
  const [error, setError] = useState<string | null>(null);

  const bookingsQuery = useQuery({
    queryKey: ['aviation-bookings', operational],
    queryFn: async () =>
      (await bookingsApi.list(operational ? { view: 'all' } : { view: 'mine' })).data,
  });

  const dutyQuery = useQuery({
    queryKey: ['aviation-duty-status', dutyFor],
    queryFn: async () => (await dutyStatusApi.get(dutyFor ? { user: dutyFor } : {})).data,
  });

  const typesQuery = useQuery({
    queryKey: ['aviation-aircraft-types'],
    queryFn: async () => unpackList((await aircraftTypesApi.list({ page_size: '100' })).data),
    enabled: showForm,
  });

  const stagesQuery = useQuery({
    queryKey: ['aviation-stages-all'],
    queryFn: async () => unpackList((await stagesApi.list({ page_size: '100' })).data),
    enabled: showForm,
  });

  const peopleQuery = useQuery({
    queryKey: ['aviation-schedule-people'],
    queryFn: async () => (await schedulePeopleApi.list()).data?.results ?? [],
    // Loaded for schedulers even with the form closed: the duty panel's
    // "Look up" picker is how a coordinator answers "can this student fly
    // today?", which is the question the whole surface exists for.
    enabled: canSchedule,
  });

  const policiesQuery = useQuery({
    queryKey: ['aviation-duty-policies'],
    queryFn: async () => unpackList((await dutyPoliciesApi.list()).data),
    enabled: canSchedule,
  });

  // The envelope names the zone its instants are read in; the rows are plain
  // instants, so the zone has to be held before anything formats them.
  rememberCampusTimezone(bookingsQuery.data?.timezone);
  const bookings = unpackList(bookingsQuery.data ?? []);
  const duty = dutyQuery.data as DutyReport | undefined;
  const types = (typesQuery.data ?? []) as AircraftType[];
  const stages = (stagesQuery.data ?? []) as TrainingStage[];
  const people = (peopleQuery.data ?? []) as SchedulePerson[];

  // Plain derivations: the `?? []` fallbacks above are new arrays each
  // render, so useMemo here would re-run anyway (and lint says so).
  const selectableTypes = types.filter(
    (t) => form.booking_type !== 'flight' || !t.simulator_only,
  );
  const pilots = people.filter((p) => p.role === 'student');
  const instructors = people.filter(
    (p) => p.role === 'instructor' || p.role === 'chief_flight_instructor',
  );

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['aviation-bookings'] });
    queryClient.invalidateQueries({ queryKey: ['aviation-duty-status'] });
  };

  const onRefusal = (e: unknown) => {
    const structured = asRefusal(e);
    if (structured) {
      setRefusal(structured);
      setError(null);
      return;
    }
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
    setError(detail ?? 'The server refused this booking.');
    setRefusal(null);
  };

  const createBooking = useMutation({
    mutationFn: (payload: BookingInput) => bookingsApi.create(payload).then((r) => r.data),
    onSuccess: (booking) => {
      setRefusal(null);
      setError(null);
      setWarnings(booking.duty_warnings ?? []);
      if ((booking.duty_warnings ?? []).length === 0) toast('Booking created.', 'success');
      setShowForm(false);
      setForm(emptyBooking());
      refresh();
    },
    onError: onRefusal,
  });

  const submitBooking = (payload: BookingInput) => {
    setWarnings([]);
    setError(null);
    if (!payload.student && !payload.instructor) {
      setError('A booking needs at least a student or an instructor.');
      return;
    }
    if (payload.booking_type !== 'ground' && !payload.aircraft_type) {
      setError('A flight or simulator booking needs an aircraft type.');
      return;
    }
    if (new Date(payload.end_at) <= new Date(payload.start_at)) {
      setError('A booking must end after it starts.');
      return;
    }
    createBooking.mutate({
      ...payload,
      start_at: new Date(payload.start_at).toISOString(),
      end_at: new Date(payload.end_at).toISOString(),
      aircraft_type: payload.booking_type === 'ground' ? null : payload.aircraft_type,
    });
  };

  const bookAlternative = (alt: SchedulingAlternative) => {
    setRefusal(null);
    submitBooking({ ...form, start_at: alt.start_at, end_at: alt.end_at });
  };

  const cancelBooking = useMutation({
    mutationFn: ({ id, reason }: { id: number; reason?: string }) =>
      bookingsApi.cancel(id, reason).then((r) => r.data),
    onSuccess: () => {
      toast('Booking cancelled — the slot is free again.', 'success');
      refresh();
    },
    onError: onRefusal,
  });

  const dayWindow = duty?.windows.find((w) => w.name === 'day');
  const weekWindow = duty?.windows.find((w) => w.name === 'week');

  return (
    <main className="mx-auto max-w-6xl p-6" aria-labelledby="scheduling-title">
      <header className="mb-6 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 id="scheduling-title" className="text-2xl font-semibold">Scheduling</h1>
          <p className="mt-1 text-sm text-neutral-600">
            Aircraft, instructor and student slots with conflict detection and duty limits.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {canSchedule && (
            <div className="flex rounded-lg border p-0.5 text-sm" role="group" aria-label="Calendar view">
              <button
                onClick={() => setOperational(false)}
                aria-pressed={!operational}
                className={`rounded px-3 py-1.5 ${!operational ? 'bg-blue-600 text-white' : 'text-neutral-700'}`}
              >
                My schedule
              </button>
              <button
                onClick={() => setOperational(true)}
                aria-pressed={operational}
                className={`rounded px-3 py-1.5 ${operational ? 'bg-blue-600 text-white' : 'text-neutral-700'}`}
              >
                Operational
              </button>
            </div>
          )}
          {canSchedule && (
            <button
              onClick={() => setShowForm((v) => !v)}
              className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              + New booking
            </button>
          )}
        </div>
      </header>

      {error && (
        <div role="alert" className="mb-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</div>
      )}

      {refusal && (
        <div role="alert" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-semibold">
            {REFUSAL_HEADLINE[refusal.code] ?? 'Booking refused'}
            <span className="ml-2 rounded bg-amber-200 px-1.5 py-0.5 font-mono text-xs">{refusal.code}</span>
          </p>
          <p className="mt-1">{refusal.detail}</p>
          {refusal.alternatives.length > 0 && (
            <div className="mt-3">
              <p className="text-xs font-semibold uppercase tracking-wide">Free alternatives</p>
              <ul className="mt-1 flex flex-wrap gap-2">
                {refusal.alternatives.map((alt) => (
                  <li key={`${alt.start_at}-${alt.end_at}`}>
                    <button
                      onClick={() => bookAlternative(alt)}
                      className="rounded border border-amber-400 bg-white px-2 py-1 text-xs hover:bg-amber-100"
                    >
                      {new Intl.DateTimeFormat(undefined, {
                        month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
                        timeZone: campusTimezone(),
                      }).format(new Date(alt.start_at))}
                      {' – '}
                      {new Intl.DateTimeFormat(undefined, {
                        hour: '2-digit', minute: '2-digit', timeZone: campusTimezone(),
                      }).format(new Date(alt.end_at))}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <button
            onClick={() => setRefusal(null)}
            className="mt-3 text-xs underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {warnings.length > 0 && (
        <div className="mb-4 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-semibold">Duty-time warning{warnings.length > 1 ? 's' : ''} — booking created</p>
          <ul className="mt-1 space-y-1">
            {warnings.map((w) => (
              <li
                key={w.code + w.message}
                className={`rounded px-2 py-1 ${
                  w.severity === 'blocked' ? 'bg-red-50 text-red-800' : 'text-amber-800'
                }`}
              >
                {w.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Duty-time ledger */}
      <section aria-labelledby="duty-title" className="mb-6 rounded-lg border p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 id="duty-title" className="text-lg font-semibold">Duty time</h2>
          {canSchedule && people.length > 0 && (
            <label className="text-sm text-neutral-700">
              Look up
              <select
                value={dutyFor}
                onChange={(e) => setDutyFor(e.target.value)}
                className="ml-2 rounded border px-2 py-1"
              >
                <option value="">Me</option>
                {people.map((p) => (
                  <option key={p.id} value={p.id}>{p.name} — {p.role}</option>
                ))}
              </select>
            </label>
          )}
        </div>
        {duty?.enforced === false && (
          <p className="text-sm text-neutral-600">
            No duty-time policy is active — nothing is enforced until a coordinator publishes one.
          </p>
        )}
        {duty?.enforced && (
          <>
            <p className="mb-3 text-sm text-neutral-600">
              {duty.policy?.name} ({duty.policy?.authority?.toUpperCase()}) · warns at{' '}
              {duty.policy?.warn_at_percent}% · {duty.policy?.hard_block ? 'breaches are blocked' : 'breaches are warnings'}
            </p>
            <div className="grid gap-4 sm:grid-cols-3">
              {dayWindow && (
                <DutyBar
                  label={`Day · ${dayWindow.date}`}
                  used={dayWindow.used_hours ?? 0}
                  limit={dayWindow.limit_hours ?? 0}
                  warned={dayWindow.warned}
                  breached={dayWindow.breached}
                />
              )}
              {weekWindow && (
                <DutyBar
                  label={`Week of ${weekWindow.week_start}`}
                  used={weekWindow.used_hours ?? 0}
                  limit={weekWindow.limit_hours ?? 0}
                  warned={weekWindow.warned}
                  breached={weekWindow.breached}
                />
              )}
              <div>
                <div className="flex items-baseline justify-between text-xs text-neutral-600">
                  <span>Consecutive days</span>
                  <span>{duty.consecutive_days} / {duty.policy?.max_consecutive_days}</span>
                </div>
                <div className="mt-1 h-2 w-full rounded bg-neutral-200" role="presentation">
                  <div
                    className="h-2 rounded bg-blue-600"
                    style={{
                      width: `${Math.min(100, Math.round((duty.consecutive_days / Math.max(1, duty.policy?.max_consecutive_days ?? 1)) * 100))}%`,
                    }}
                  />
                </div>
              </div>
            </div>
            {duty.issues.length > 0 && (
              <ul className="mt-3 space-y-1.5 text-sm">
                {duty.issues.map((issue) => (
                  <li
                    key={`${issue.code}-${issue.user_id}`}
                    className={`rounded px-2 py-1 ${
                      issue.severity === 'blocked'
                        ? 'bg-red-50 text-red-800'
                        : 'bg-amber-50 text-amber-800'
                    }`}
                  >
                    {issue.message}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </section>

      {/* New booking */}
      {canSchedule && showForm && (
        <form
          className="mb-6 grid grid-cols-1 gap-3 rounded-lg border p-4 sm:grid-cols-3"
          onSubmit={(e) => { e.preventDefault(); submitBooking(form); }}
        >
          <label className="text-sm">
            Type
            <select
              value={form.booking_type}
              onChange={(e) => setForm({ ...form, booking_type: e.target.value as BookingType })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            >
              <option value="flight">Flight</option>
              <option value="simulator">Simulator session</option>
              <option value="ground">Ground lesson / briefing</option>
            </select>
          </label>
          <label className="text-sm">
            Aircraft type
            <select
              required={form.booking_type !== 'ground'}
              value={form.aircraft_type ?? ''}
              disabled={form.booking_type === 'ground'}
              onChange={(e) => setForm({ ...form, aircraft_type: e.target.value ? Number(e.target.value) : null })}
              className="mt-1 w-full rounded border px-2 py-1.5 disabled:bg-neutral-100"
            >
              <option value="">— select —</option>
              {selectableTypes.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.code}{t.simulator_only ? ' (simulator)' : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            Tail number
            <input
              value={form.tail_number}
              placeholder="N12345 (optional)"
              onChange={(e) => setForm({ ...form, tail_number: e.target.value })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            />
          </label>
          <label className="text-sm">
            Student
            <select
              value={form.student ?? ''}
              onChange={(e) => setForm({ ...form, student: e.target.value ? Number(e.target.value) : null })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            >
              <option value="">— none —</option>
              {pilots.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}{p.type_codes.length ? ` · ${p.type_codes.join(', ')}` : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            Instructor
            <select
              value={form.instructor ?? ''}
              onChange={(e) => setForm({ ...form, instructor: e.target.value ? Number(e.target.value) : null })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            >
              <option value="">— none —</option>
              {instructors.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            Training stage
            <select
              value={form.stage ?? ''}
              onChange={(e) => setForm({ ...form, stage: e.target.value ? Number(e.target.value) : null })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            >
              <option value="">— none —</option>
              {stages.map((s) => (
                <option key={s.id} value={s.id}>{s.title}</option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            Starts
            <input
              type="datetime-local" required
              value={form.start_at}
              onChange={(e) => setForm({ ...form, start_at: e.target.value })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            />
          </label>
          <label className="text-sm">
            Ends
            <input
              type="datetime-local" required
              value={form.end_at}
              onChange={(e) => setForm({ ...form, end_at: e.target.value })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            />
          </label>
          <label className="text-sm">
            Purpose
            <input
              value={form.purpose}
              placeholder="Navigation lesson"
              onChange={(e) => setForm({ ...form, purpose: e.target.value })}
              className="mt-1 w-full rounded border px-2 py-1.5"
            />
          </label>
          <div className="flex items-end gap-2 sm:col-span-3">
            <button
              type="submit"
              disabled={createBooking.isPending}
              className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-60"
            >
              {createBooking.isPending ? 'Checking…' : 'Book slot'}
            </button>
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="rounded-lg border px-4 py-2 text-sm"
            >
              Close
            </button>
            <p className="text-xs text-neutral-500">
              Conflicts, duty limits, type certificates and prerequisites are checked server-side.
            </p>
          </div>
        </form>
      )}

      {/* Schedule */}
      <section aria-labelledby="bookings-title">
        <h2 id="bookings-title" className="mb-2 text-lg font-semibold">
          {operational ? 'All bookings' : 'My bookings'}
        </h2>
        {bookingsQuery.isLoading && <p className="text-sm text-neutral-600">Loading schedule…</p>}
        {bookings.length === 0 && !bookingsQuery.isLoading && (
          <p className="text-sm text-neutral-600">No bookings in this view yet.</p>
        )}
        {bookings.length > 0 && (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full text-left text-sm">
              <thead className="bg-neutral-50 text-xs uppercase tracking-wide text-neutral-600">
                <tr>
                  <th className="px-3 py-2">When</th>
                  <th className="px-3 py-2">Type</th>
                  <th className="px-3 py-2">Aircraft</th>
                  <th className="px-3 py-2">Student</th>
                  <th className="px-3 py-2">Instructor</th>
                  <th className="px-3 py-2">Purpose</th>
                  <th className="px-3 py-2">Status</th>
                  {canSchedule && <th className="px-3 py-2"><span className="sr-only">Actions</span></th>}
                </tr>
              </thead>
              <tbody>
                {bookings.map((b) => (
                  <tr key={b.id} className="border-t">
                    <td className="px-3 py-2 whitespace-nowrap">{formatRange(b)}</td>
                    <td className="px-3 py-2 capitalize">{b.booking_type}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {b.aircraft_type_code || '—'}
                      {b.tail_number ? ` · ${b.tail_number}` : ''}
                    </td>
                    <td className="px-3 py-2">{b.student_name || '—'}</td>
                    <td className="px-3 py-2">{b.instructor_name || '—'}</td>
                    <td className="px-3 py-2 text-neutral-700">{b.purpose || '—'}</td>
                    <td className="px-3 py-2">
                      <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[b.status] ?? ''}`}>
                        {b.status}
                      </span>
                    </td>
                    {canSchedule && (
                      <td className="px-3 py-2 text-right">
                        {b.status === 'scheduled' && (
                          <button
                            onClick={() => cancelBooking.mutate({ id: b.id })}
                            className="text-xs text-red-700 underline"
                          >
                            Cancel
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Policies */}
      {canSchedule && (
        <section aria-labelledby="policies-title" className="mt-8">
          <h2 id="policies-title" className="mb-2 text-lg font-semibold">Duty-time policies</h2>
          {(policiesQuery.data ?? []).length === 0 ? (
            <p className="text-sm text-neutral-600">
              No policy yet — bookings are unchecked until a coordinator publishes one.
            </p>
          ) : (
            <ul className="space-y-2">
              {(policiesQuery.data ?? []).map((p) => (
                <li key={p.id} className="rounded-lg border px-3 py-2 text-sm">
                  <span className="font-medium">{p.name}</span>{' '}
                  <span className="text-neutral-600">
                    ({p.authority.toUpperCase()} · {p.max_flight_hours_day}h/day ·{' '}
                    {p.max_flight_hours_week}h/week · {p.max_consecutive_days} days · warn{' '}
                    {p.warn_at_percent}% · {p.hard_block ? 'hard block' : 'warn only'})
                  </span>{' '}
                  {!p.is_active && <span className="text-neutral-400">(inactive)</span>}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </main>
  );
}
