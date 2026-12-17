/**
 * Simulator fleet (Phase 3, Sprint 15).
 *
 * Four surfaces, all answering the same operational question — *what can we
 * actually put a student in right now?*
 * - **Fleet** — every unit with its live state (available / in use /
 *   maintenance / reserved / retired), derived server-side, exceptions
 *   first, plus today's load and the day's utilisation.
 * - **Book & log** — reserve a unit for a window; a refusal names the other
 *   units of the same type that are free, and a delivered session is written
 *   straight into the student's training record rather than retyped.
 * - **Maintenance** — inspections, calibrations and qualification checks,
 *   each with the next check re-armed when one closes.
 * - **Hours** — a student's simulator hours against the configured
 *   authority, with the sessions behind the number.
 *
 * Presentation only: every write is re-gated server-side on schedule.manage.
 */
import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { unpackList } from '@/api/pagination';
import {
  asSimulatorRefusal,
  KIND_LABEL,
  simulatorsApi,
  STATUS_STYLE,
  unitAlternative,
  type BookableSession,
  type MaintenanceKind,
  type SimulatorRefusal,
  type SimulatorRow,
  type UnitStatus,
} from '@/api/simulators';
import { schedulePeopleApi, type SchedulePerson } from '@/api/scheduling';
import { formatDate, formatWhen } from '@/lib/campusTime';
import { useRoles } from '@/hooks/useRoles';
import { useToast } from '@/hooks/useToast';

type Tab = 'fleet' | 'sessions' | 'maintenance' | 'hours';

/** Stable empties — a fresh `[]` on every render is a new identity. */
const NO_ROWS: SimulatorRow[] = [];
const NO_PEOPLE: SchedulePerson[] = [];
const NO_BOOKABLE: BookableSession[] = [];

const STATUS_ORDER: UnitStatus[] = [
  'in_use', 'maintenance', 'reserved', 'available', 'retired',
];

function campusRange(startAt: string, endAt: string): string {
  return `${formatWhen(startAt)}–${formatWhen(endAt)}`;
}

export default function Simulators() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const { hasAnyRole } = useRoles();
  // Mirrors the API: reading the fleet is open (story S8 — a student needs to
  // see what is free before asking), writing needs schedule.manage.
  const canManage = hasAnyRole([
    'platform_admin', 'institution_admin', 'course_admin', 'training_coordinator',
  ]);

  const [tab, setTab] = useState<Tab>('fleet');
  const [booking, setBooking] = useState<SimulatorRow | null>(null);
  const [refusal, setRefusal] = useState<SimulatorRefusal | null>(null);
  const [startAt, setStartAt] = useState('');
  const [endAt, setEndAt] = useState('');
  const [student, setStudent] = useState('');
  const [instructor, setInstructor] = useState('');
  const [purpose, setPurpose] = useState('');
  const [logFor, setLogFor] = useState<number | null>(null);
  const [minutes, setMinutes] = useState('120');
  const [scenario, setScenario] = useState('');
  const [who, setWho] = useState('');
  const [authority, setAuthority] = useState('easa');
  const [maintenanceKind, setMaintenanceKind] =
    useState<MaintenanceKind>('calibration');
  const [maintenanceFor, setMaintenanceFor] = useState('');
  const [maintenanceAt, setMaintenanceAt] = useState('');

  const board = useQuery({
    queryKey: ['simulator-board'],
    queryFn: async () => (await simulatorsApi.board()).data,
  });

  const roster = useQuery({
    queryKey: ['schedule-people'],
    queryFn: async () => (await schedulePeopleApi.list()).data.results,
    enabled: (tab === 'sessions' || tab === 'hours') && canManage,
  });

  /** Booked, unlogged sessions — the worklist the logging form offers. */
  const bookable = useQuery({
    queryKey: ['simulator-bookable'],
    queryFn: async () => await simulatorsApi.bookable(),
    enabled: tab === 'sessions' && canManage,
  });

  const utilisation = useQuery({
    queryKey: ['simulator-utilisation'],
    queryFn: async () => (await simulatorsApi.utilisation()).data,
    enabled: tab === 'fleet',
  });

  const sessions = useQuery({
    queryKey: ['simulator-sessions'],
    queryFn: async () => unpackList((await simulatorsApi.sessions()).data),
    enabled: tab === 'sessions',
  });

  const maintenance = useQuery({
    queryKey: ['simulator-maintenance'],
    queryFn: async () => unpackList((await simulatorsApi.maintenance({ open: '1' })).data),
    enabled: tab === 'maintenance',
  });

  const compliance = useQuery({
    queryKey: ['simulator-compliance', who, authority],
    queryFn: async () =>
      (await simulatorsApi.compliance({
        ...(who ? { user: Number(who) } : {}),
        authority,
      })).data,
    enabled: tab === 'hours',
  });

  const invalidate = () => {
    // A booking or a logged session moves the board, the timetable, the
    // compliance figures and the training record, so all of them are stale.
    for (const key of [
      ['simulator-board'],
      ['simulator-sessions'],
      ['simulator-bookable'],
      ['simulator-maintenance'],
      ['simulator-compliance'],
      ['simulator-utilisation'],
      ['aviation-bookings'],
      ['schedule-people'],
    ]) {
      queryClient.invalidateQueries({ queryKey: key });
    }
  };

  const book = useMutation({
    mutationFn: (body: Parameters<typeof simulatorsApi.book>[1]) =>
      simulatorsApi.book(booking?.id as number, body),
    onSuccess: () => {
      setBooking(null);
      setRefusal(null);
      setPurpose('');
      invalidate();
      toast(`${booking?.code} reserved — the session is on the calendar.`, 'success');
    },
    onError: (error) => {
      const refused = asSimulatorRefusal(error);
      if (refused) {
        setRefusal(refused);
        return;
      }
      const detail = (error as { response?: { data?: Record<string, unknown> } })
        ?.response?.data;
      toast(
        typeof detail?.detail === 'string'
          ? detail.detail
          : 'That session could not be booked.',
        'error',
      );
    },
  });

  const log = useMutation({
    mutationFn: (bookingId: number) =>
      simulatorsApi.logSession(bookingId, {
        duration_minutes: Number(minutes) || undefined,
        scenario,
      }),
    onSuccess: ({ data }) => {
      setLogFor(null);
      setScenario('');
      invalidate();
      toast(
        `${data.duration_minutes} minutes written to ${data.student_name}'s training record.`,
        'success',
      );
    },
    onError: (error) => {
      const refused = asSimulatorRefusal(error);
      toast(
        refused?.detail
          ?? 'Those hours could not be logged into the training record.',
        'error',
      );
    },
  });

  const cancelSession = useMutation({
    mutationFn: (bookingId: number) =>
      simulatorsApi.cancelSession(bookingId, 'Cancelled from the fleet page'),
    onSuccess: () => {
      setLogFor(null);
      invalidate();
      toast('Session cancelled — the unit is free again.', 'success');
    },
    onError: (error) => {
      const refused = asSimulatorRefusal(error);
      toast(refused?.detail ?? 'That session could not be cancelled.', 'error');
    },
  });

  const addMaintenance = useMutation({
    mutationFn: (body: Parameters<typeof simulatorsApi.createMaintenance>[0]) =>
      simulatorsApi.createMaintenance(body),
    onSuccess: ({ data }) => {
      invalidate();
      toast(
        `${data.simulator_code} is booked out for ${data.kind_display.toLowerCase()}.`,
        'success',
      );
    },
    onError: () => toast('That maintenance record could not be saved.', 'error'),
  });

  const completeMaintenance = useMutation({
    mutationFn: (id: number) => simulatorsApi.completeMaintenance(id, {}),
    onSuccess: ({ data }) => {
      invalidate();
      toast(
        `${data.simulator_code} back in service — next check ${data.next_due
          ? formatDate(data.next_due)
          : 'not scheduled'}.`,
        'success',
      );
    },
    onError: (error) => {
      const detail = (error as { response?: { data?: { detail?: string } } })
        ?.response?.data;
      toast(detail?.detail ?? 'That record could not be completed.', 'error');
    },
  });

  const rows = board.data?.rows ?? NO_ROWS;
  const counts = board.data?.counts ?? {};
  const sessionList = sessions.data ?? [];
  const maintenanceList = maintenance.data ?? [];
  const peopleList = roster.data ?? NO_PEOPLE;
  const bookableList = bookable.data ?? NO_BOOKABLE;

  const grouped = useMemo(
    () =>
      STATUS_ORDER.map((status) => ({
        status,
        rows: rows.filter((row) => row.status === status),
      })).filter((group) => group.rows.length > 0),
    [rows],
  );

  const openBooking = (row: SimulatorRow) => {
    setBooking(row);
    setRefusal(null);
    const start = new Date();
    start.setHours(start.getHours() + 1, 0, 0, 0);
    const end = new Date(start);
    end.setHours(end.getHours() + 2);
    setStartAt(toLocalInput(start));
    setEndAt(toLocalInput(end));
  };

  const submitBooking = () => {
    if (!booking) return;
    if (!student && !instructor) {
      toast('Name a student or an instructor to book for.', 'error');
      return;
    }
    setRefusal(null);
    book.mutate({
      start_at: new Date(startAt).toISOString(),
      end_at: new Date(endAt).toISOString(),
      student: student ? Number(student) : null,
      instructor: instructor ? Number(instructor) : null,
      purpose,
    });
  };

  /** One-click way out: switch to the unit the refusal named. */
  const takeUnit = (unitId: number) => {
    const alternative = rows.find((row) => row.id === unitId);
    if (!alternative) return;
    setBooking(alternative);
    setRefusal(null);
    toast(
      `${alternative.code} is free for that window — book it to confirm.`,
      'info',
    );
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">Simulator fleet</h1>
          <p className="text-sm text-neutral-500">
            {rows.length} unit{rows.length === 1 ? '' : 's'} · live availability, booking,
            session logging and the hours it writes to the record.
          </p>
        </div>
        <div className="flex gap-1 rounded-lg bg-neutral-100 p-1">
          {([
            ['fleet', 'Fleet'],
            ['sessions', 'Book & log'],
            ['maintenance', 'Maintenance'],
            ['hours', 'Hours'],
          ] as [Tab, string][]).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                tab === key ? 'bg-white text-neutral-900 shadow-sm' : 'text-neutral-600'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </header>

      {tab === 'fleet' && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {STATUS_ORDER.filter((status) => status !== 'retired').map((status) => (
              <div key={status} className="rounded-xl border border-neutral-200 bg-white p-4">
                <p className="text-xs uppercase tracking-wide text-neutral-400">
                  {status.replace('_', ' ')}
                </p>
                <p className="text-2xl font-semibold text-neutral-900">
                  {counts[status] ?? 0}
                </p>
              </div>
            ))}
          </div>

          <p className="text-sm text-neutral-500">
            {board.data
              ? `${board.data.today.sessions} session${
                  board.data.today.sessions === 1 ? '' : 's'
                } today · ${board.data.today.booked_hours}h booked${
                  board.data.open_maintenance
                    ? ` · ${board.data.open_maintenance} open maintenance record${
                        board.data.open_maintenance === 1 ? '' : 's'
                      }`
                    : ''
                }`
              : 'Reading the fleet…'}
            {utilisation.data && (
              <> · fleet utilisation {utilisation.data.utilisation_percent}% of the open day</>
            )}
          </p>

          {grouped.map((group) => (
            <section key={group.status} className="rounded-xl border border-neutral-200 bg-white p-5">
              <h2 className="font-semibold text-neutral-900">
                {group.rows[0].label === 'Retired' ? 'Retired' : group.status.replace('_', ' ')}
                <span className="ml-2 text-sm font-normal text-neutral-400">
                  {group.rows.length}
                </span>
              </h2>
              <ul className="mt-3 space-y-2">
                {group.rows.map((row) => (
                  <li
                    key={row.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-neutral-100 p-3"
                  >
                    <div className="min-w-0">
                      <p className="flex items-center gap-2 text-sm font-medium text-neutral-900">
                        {row.code}
                        <span className="text-neutral-500">{row.name}</span>
                        <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[row.status]}`}>
                          {row.label}
                        </span>
                      </p>
                      <p className="text-xs text-neutral-500">
                        {row.qualification_level_display} · {row.location || 'no location'} ·{' '}
                        {row.detail}
                      </p>
                      {row.next_booking && row.status !== 'in_use' && (
                        <p className="text-xs text-neutral-400">
                          Next: {formatWhen(row.next_booking.start_at)}
                          {row.next_booking.student ? ` · ${row.next_booking.student}` : ''}
                        </p>
                      )}
                      {row.next_due && (
                        <p className="text-xs text-amber-700">
                          Maintenance due {formatWhen(row.next_due)}
                        </p>
                      )}
                    </div>
                    {canManage && row.status !== 'retired' && (
                      <button
                        type="button"
                        onClick={() => openBooking(row)}
                        className="rounded-lg border border-neutral-300 px-3 py-1.5 text-sm text-neutral-700 hover:bg-neutral-50"
                      >
                        Book
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}

          {booking && (
            <section className="rounded-xl border-2 border-blue-200 bg-white p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-semibold text-neutral-900">
                  Book {booking.code} · {booking.name}
                </h2>
                <button
                  type="button"
                  onClick={() => {
                    setBooking(null);
                    setRefusal(null);
                  }}
                  className="text-sm text-neutral-500 hover:text-neutral-800"
                >
                  Close
                </button>
              </div>

              {refusal && (
                <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 p-4">
                  <p className="font-medium text-amber-900">{refusal.detail}</p>
                  {refusal.alternatives.length > 0 ? (
                    <>
                      <p className="mt-2 text-sm font-medium text-amber-900">
                        Free instead — one click to switch:
                      </p>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {refusal.alternatives.map((alternative) =>
                          unitAlternative(alternative) ? (
                            <button
                              key={`unit-${alternative.id}`}
                              type="button"
                              onClick={() => takeUnit(alternative.id)}
                              className="rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-sm text-amber-900 hover:bg-amber-100"
                            >
                              {alternative.code}
                              {alternative.location ? ` · ${alternative.location}` : ''}
                            </button>
                          ) : (
                            <span
                              key={`slot-${alternative.start_at}`}
                              className="rounded-lg border border-amber-200 bg-white px-3 py-1.5 text-sm text-amber-800"
                            >
                              {campusRange(alternative.start_at, alternative.end_at)}
                            </span>
                          ),
                        )}
                      </div>
                    </>
                  ) : (
                    <p className="mt-2 text-sm text-amber-800">
                      Nothing else is free for that window — try another time.
                    </p>
                  )}
                </div>
              )}

              <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">From</span>
                  <input
                    type="datetime-local"
                    value={startAt}
                    onChange={(event) => setStartAt(event.target.value)}
                    className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                  />
                </label>
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Until</span>
                  <input
                    type="datetime-local"
                    value={endAt}
                    onChange={(event) => setEndAt(event.target.value)}
                    className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                  />
                </label>
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Student</span>
                  <select
                    value={student}
                    onChange={(event) => setStudent(event.target.value)}
                    className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                  >
                    <option value="">No student</option>
                    {peopleList
                      .filter((person) => person.role === 'student')
                      .map((person) => (
                        <option key={person.id} value={person.id}>
                          {person.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Instructor</span>
                  <select
                    value={instructor}
                    onChange={(event) => setInstructor(event.target.value)}
                    className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                  >
                    <option value="">No instructor</option>
                    {peopleList
                      .filter(
                        (person) =>
                          person.role === 'instructor' ||
                          person.role === 'chief_flight_instructor',
                      )
                      .map((person) => (
                        <option key={person.id} value={person.id}>
                          {person.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label className="text-sm sm:col-span-2 lg:col-span-4">
                  <span className="mb-1 block text-neutral-600">Purpose</span>
                  <input
                    value={purpose}
                    onChange={(event) => setPurpose(event.target.value)}
                    placeholder="PPL stage 3 — IFR approach in cloud"
                    className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                  />
                </label>
              </div>
              <button
                type="button"
                onClick={submitBooking}
                disabled={book.isPending}
                className="mt-4 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
              >
                {book.isPending ? 'Checking…' : 'Book the unit'}
              </button>
            </section>
          )}
        </>
      )}

      {tab === 'sessions' && (
        <>
          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">Booked sessions</h2>
            <p className="mt-1 text-sm text-neutral-500">
              A delivered session is logged once, and logging is what writes the hours
              into the student's training record.
            </p>
            <table className="mt-3 w-full text-left text-sm">
              <thead className="text-xs uppercase text-neutral-400">
                <tr>
                  <th className="py-2">Unit</th>
                  <th>When</th>
                  <th>Who</th>
                  <th>Purpose</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {sessionList.map((session) => (
                  <tr key={session.booking} className="border-t border-neutral-100">
                    <td className="py-2 font-medium text-neutral-900">
                      {session.simulator_code}
                    </td>
                    <td className="text-neutral-600">
                      {formatWhen(session.start_at)}–{formatWhen(session.end_at)}
                    </td>
                    <td className="text-neutral-600">
                      {session.student_name}
                      {session.instructor_name ? ` · ${session.instructor_name}` : ''}
                    </td>
                    <td className="text-neutral-600">{session.scenario || '—'}</td>
                    <td className="text-right text-xs text-neutral-400">
                      booking {session.booking} → log #{session.log_entry}
                    </td>
                  </tr>
                ))}
                {sessionList.length === 0 && (
                  <tr>
                    <td colSpan={5} className="py-4 text-neutral-500">
                      No sessions have been logged yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </section>

          {canManage && (
            <section className="rounded-xl border border-neutral-200 bg-white p-5">
              <h2 className="font-semibold text-neutral-900">Log a delivered session</h2>
              <p className="mt-1 text-sm text-neutral-500">
                Pick the booking, enter what was actually flown. The hours default to the
                booked slot.
              </p>
              <div className="mt-3 flex flex-wrap items-end gap-3">
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Session</span>
                  <select
                    value={logFor ?? ''}
                    onChange={(event) => setLogFor(Number(event.target.value))}
                    className="rounded-lg border border-neutral-300 px-3 py-2"
                  >
                    <option value="">Choose a booking…</option>
                    {bookableList.map((entry) => (
                      <option key={entry.booking} value={entry.booking}>
                        {entry.unit} · {formatWhen(entry.start_at)} · {entry.student}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Minutes</span>
                  <input
                    type="number"
                    min={1}
                    value={minutes}
                    onChange={(event) => setMinutes(event.target.value)}
                    className="w-28 rounded-lg border border-neutral-300 px-3 py-2"
                  />
                </label>
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Scenario</span>
                  <input
                    value={scenario}
                    onChange={(event) => setScenario(event.target.value)}
                    placeholder="Engine failure after V1"
                    className="rounded-lg border border-neutral-300 px-3 py-2"
                  />
                </label>
                <button
                  type="button"
                  disabled={!logFor || log.isPending}
                  onClick={() => log.mutate(logFor as number)}
                  className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {log.isPending ? 'Writing…' : 'Write to the record'}
                </button>
                <button
                  type="button"
                  disabled={!logFor || cancelSession.isPending}
                  onClick={() => cancelSession.mutate(logFor as number)}
                  className="rounded-lg border border-neutral-300 px-4 py-2 text-sm text-neutral-700 hover:bg-neutral-50 disabled:opacity-50"
                >
                  {cancelSession.isPending ? 'Cancelling…' : 'Cancel booking'}
                </button>
              </div>
            </section>
          )}
        </>
      )}

      {tab === 'maintenance' && (
        <>
          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">Open maintenance</h2>
            <p className="mt-1 text-sm text-neutral-500">
              A record that has started takes the unit out of service; one scheduled for
              next week is work in hand, not an outage. Completing a record is what
              re-arms the next check.
            </p>
            <ul className="mt-3 space-y-2">
              {maintenanceList.map((record) => (
                <li
                  key={record.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-neutral-100 p-3 text-sm"
                >
                  <div>
                    <p className="font-medium text-neutral-900">
                      {record.simulator_code} · {record.kind_display}
                      {record.reference ? ` (${record.reference})` : ''}
                    </p>
                    <p className="text-xs text-neutral-500">
                      {record.status_display} · {formatWhen(record.scheduled_for)}
                      {record.is_out_of_service ? ' · unit out of service' : ''}
                      {record.next_due ? ` · next due ${formatWhen(record.next_due)}` : ''}
                    </p>
                  </div>
                  {canManage && (
                    <button
                      type="button"
                      onClick={() => completeMaintenance.mutate(record.id)}
                      disabled={completeMaintenance.isPending}
                      className="rounded-lg border border-neutral-300 px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-50 disabled:opacity-50"
                    >
                      Mark complete
                    </button>
                  )}
                </li>
              ))}
              {maintenanceList.length === 0 && (
                <li className="py-2 text-sm text-neutral-500">
                  Nothing open — every unit is in service.
                </li>
              )}
            </ul>
          </section>

          {canManage && (
            <section className="rounded-xl border border-neutral-200 bg-white p-5">
              <h2 className="font-semibold text-neutral-900">Schedule a check</h2>
              <div className="mt-3 flex flex-wrap items-end gap-3">
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Unit</span>
                  <select
                    value={maintenanceFor}
                    onChange={(event) => setMaintenanceFor(event.target.value)}
                    className="rounded-lg border border-neutral-300 px-3 py-2"
                  >
                    <option value="">Choose a unit…</option>
                    {rows
                      .filter((row) => row.status !== 'retired')
                      .map((row) => (
                        <option key={row.id} value={row.id}>
                          {row.code} · {row.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">Kind</span>
                  <select
                    value={maintenanceKind}
                    onChange={(event) =>
                      setMaintenanceKind(event.target.value as MaintenanceKind)
                    }
                    className="rounded-lg border border-neutral-300 px-3 py-2"
                  >
                    {Object.entries(KIND_LABEL).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="text-sm">
                  <span className="mb-1 block text-neutral-600">From</span>
                  <input
                    type="datetime-local"
                    value={maintenanceAt}
                    onChange={(event) => setMaintenanceAt(event.target.value)}
                    className="rounded-lg border border-neutral-300 px-3 py-2"
                  />
                </label>
                <button
                  type="button"
                  disabled={!maintenanceFor || !maintenanceAt}
                  onClick={() =>
                    addMaintenance.mutate({
                      simulator: Number(maintenanceFor),
                      kind: maintenanceKind,
                      scheduled_for: new Date(maintenanceAt).toISOString(),
                    })
                  }
                  className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  Book the unit out
                </button>
              </div>
            </section>
          )}
        </>
      )}

      {tab === 'hours' && (
        <section className="rounded-xl border border-neutral-200 bg-white p-5">
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Student</span>
              <select
                value={who}
                onChange={(event) => setWho(event.target.value)}
                className="rounded-lg border border-neutral-300 px-3 py-2"
              >
                <option value="">Me</option>
                {peopleList
                  .filter((person) => person.role === 'student')
                  .map((person) => (
                    <option key={person.id} value={person.id}>
                      {person.name}
                    </option>
                  ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Authority</span>
              <select
                value={authority}
                onChange={(event) => setAuthority(event.target.value)}
                className="rounded-lg border border-neutral-300 px-3 py-2"
              >
                {(compliance.data?.authorities ?? ['easa', 'faa']).map((code) => (
                  <option key={code} value={code}>
                    {code.toUpperCase()}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {compliance.data && (
            <>
              <div className="mt-4 grid gap-3 sm:grid-cols-3">
                {[
                  ['Simulator hours', compliance.data.simulator_hours],
                  ['Log entries', compliance.data.sessions],
                  ['Total hours', compliance.data.total_hours],
                ].map(([label, value]) => (
                  <div
                    key={String(label)}
                    className="rounded-xl border border-neutral-200 p-3"
                  >
                    <p className="text-xs uppercase tracking-wide text-neutral-400">{label}</p>
                    <p className="text-xl font-semibold text-neutral-900">{value}</p>
                  </div>
                ))}
              </div>

              {compliance.data.authority_hours.length > 0 && (
                <ul className="mt-4 space-y-1 text-sm">
                  {compliance.data.authority_hours.map((rule) => (
                    <li
                      key={rule.key}
                      className={rule.met ? 'text-green-800' : 'text-amber-800'}
                    >
                      {rule.label} ({rule.reference}) — {rule.simulator_hours}h simulator
                      time counted toward it
                    </li>
                  ))}
                </ul>
              )}

              <h3 className="mt-5 text-sm font-semibold text-neutral-700">
                Sessions behind the hours
              </h3>
              <ul className="mt-2 divide-y divide-neutral-100">
                {compliance.data.session_log.map((session) => (
                  <li key={session.session_id} className="py-2 text-sm">
                    <span className="font-medium text-neutral-900">{session.simulator}</span>{' '}
                    <span className="text-neutral-500">
                      {formatDate(session.date)} · {session.duration_minutes}m ·{' '}
                      {session.scenario || 'no scenario'}
                    </span>
                    <span className="text-neutral-400"> · {session.instructor}</span>
                  </li>
                ))}
                {compliance.data.session_log.length === 0 && (
                  <li className="py-2 text-sm text-neutral-500">
                    No simulator sessions logged for this student.
                  </li>
                )}
              </ul>
              {/* The count above is every simulator entry in the record; this
                  list is only the ones a unit can be named against. Saying
                  so stops "3" beside two rows reading as a missing session. */}
              {compliance.data.sessions - compliance.data.session_log.length > 0 && (
                <p className="mt-2 text-xs text-neutral-500">
                  {compliance.data.sessions - compliance.data.session_log.length} further
                  simulator{' '}
                  {compliance.data.sessions - compliance.data.session_log.length === 1
                    ? 'entry was'
                    : 'entries were'}{' '}
                  logged without a unit, so there is no bay to show for{' '}
                  {compliance.data.sessions - compliance.data.session_log.length === 1
                    ? 'it'
                    : 'them'}
                  .
                </p>
              )}
            </>
          )}
        </section>
      )}
    </div>
  );
}

function toLocalInput(date: Date): string {
  const offset = date.getTimezoneOffset() * 60000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}
