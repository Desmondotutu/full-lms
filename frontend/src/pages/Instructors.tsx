/**
 * Instructors (Phase 3, Sprint 14).
 *
 * Four surfaces, all answering one question — *can this person teach?*:
 * - **Board** — live status for every instructor, exceptions first. Derived
 *   server-side, never stored: a stored status is a lie the moment the
 *   timetable moves.
 * - **Availability & leave** — declared weekly windows (self-declared, or
 *   entered on someone's behalf and audited), plus dated absences.
 * - **Workload** — teaching load merged from *both* booking tables (flight
 *   and simulator from Sprint 10, rooms from Sprint 13) with the duty
 *   standing delegated to the Sprint 10 ledger rather than recomputed.
 * - **Calendar & gaps** — one feed from every resource type, plus the
 *   declared-but-unstaffed hours a coordinator would otherwise find by hand.
 *
 * Assignment itself lives on the Classrooms page, where the session being
 * staffed is chosen — including the refusal it answers with, which names the
 * clash and the instructors who are free. This page is where you go to fix
 * the underlying cause: the declaration, the leave or the duty load.
 *
 * Presentation only: every write is re-gated server-side.
 */
import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  CATEGORY_LABEL,
  instructorsApi,
  PREFERENCE_LABEL,
  STATUS_STYLE,
  type Absence,
  type AbsenceCategory,
  type CoverageGap,
  type DeclaredWindow,
  type Preference,
  type StatusRow,
  type UnifiedEntry,
} from '@/api/instructors';
import { unpackList } from '@/api/pagination';
import {
  formatDate,
  formatTime,
  formatWhen,
  rememberCampusTimezone,
} from '@/lib/campusTime';
import { useAuth } from '@/hooks/useAuth';
import { useRoles } from '@/hooks/useRoles';
import { useToast } from '@/hooks/useToast';

type Tab = 'board' | 'availability' | 'workload' | 'calendar';

/** A stable empty list, so "no board yet" has one identity, not a new one
 *  on every render. */
const EMPTY_ROWS: StatusRow[] = [];

const WEEKDAYS = [
  'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday',
];

export default function Instructors() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const { user } = useAuth();
  const { hasAnyRole } = useRoles();

  const canManage = hasAnyRole([
    'platform_admin', 'institution_admin', 'course_admin', 'training_coordinator',
    'chief_flight_instructor',
  ]);

  const [tab, setTab] = useState<Tab>('board');
  const [selected, setSelected] = useState<number | null>(null);

  // The workload view defaults to the current week, which for a roster
  // planned a week ahead shows nothing. An explicit week anchor lets the
  // coordinator move to the week they are actually planning.
  const [weekAnchor, setWeekAnchor] = useState<string>('');
  const [weekday, setWeekday] = useState(1);
  const [startTime, setStartTime] = useState('09:00');
  const [endTime, setEndTime] = useState('16:00');
  const [preference, setPreference] = useState<Preference>('available');
  const [absenceStart, setAbsenceStart] = useState('');
  const [absenceEnd, setAbsenceEnd] = useState('');
  const [absenceCategory, setAbsenceCategory] =
    useState<AbsenceCategory>('leave');

  const board = useQuery({
    queryKey: ['instructor-board'],
    queryFn: async () => (await instructorsApi.board()).data,
  });
  rememberCampusTimezoneSafe(board.data?.timezone);

  // Derived, not memoized: a memo over `?? []` gives a new array identity on
  // every render anyway, which is exactly the instability the effect below
  // would otherwise depend on.
  const rows: StatusRow[] = board.data?.rows ?? EMPTY_ROWS;
  const activeId = selected ?? user?.id ?? rows[0]?.user_id ?? null;

  useEffect(() => {
    // Pick the first person once the board lands, so the panels are never
    // empty on a coordinator's first look.
    if (activeId === null && rows.length > 0) setSelected(rows[0].user_id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, board.data?.rows]);

  const windows = useQuery({
    queryKey: ['instructor-availability', activeId],
    queryFn: async () =>
      unpackList((await instructorsApi.availability({ instructor: activeId })).data),
    enabled: tab === 'availability' && activeId !== null,
  });

  const absences = useQuery({
    queryKey: ['instructor-absences', activeId],
    queryFn: async () =>
      unpackList((await instructorsApi.absences({ instructor: activeId })).data),
    enabled: tab === 'availability' && activeId !== null,
  });

  const workload = useQuery({
    queryKey: ['instructor-workload', activeId, weekAnchor],
    queryFn: async () =>
      (await instructorsApi.workload(activeId as number, weekAnchor || undefined)).data,
    enabled: tab === 'workload' && activeId !== null,
  });

  const shiftWeek = (weeks: number) => {
    const base = weekAnchor
      ? new Date(`${weekAnchor}T00:00:00`)
      : new Date();
    const moved = new Date(base.getTime() + weeks * 7 * 86_400_000);
    const local = new Date(moved.getTime() - moved.getTimezoneOffset() * 60000);
    setWeekAnchor(local.toISOString().slice(0, 10));
  };

  const calendar = useQuery({
    queryKey: ['unified-calendar'],
    queryFn: async () => (await instructorsApi.unifiedCalendar(30)).data,
    enabled: tab === 'calendar',
  });
  rememberCampusTimezoneSafe(calendar.data?.timezone);

  const gaps = useQuery({
    queryKey: ['coverage-gaps'],
    queryFn: async () => {
      const now = new Date();
      const from = new Date(now.getTime() + 86_400_000);
      const to = new Date(now.getTime() + 7 * 86_400_000);
      return (
        await instructorsApi.coverageGaps(from.toISOString(), to.toISOString())
      ).data;
    },
    enabled: tab === 'calendar',
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['instructor-board'] });
    queryClient.invalidateQueries({ queryKey: ['instructor-availability'] });
    queryClient.invalidateQueries({ queryKey: ['instructor-absences'] });
    queryClient.invalidateQueries({ queryKey: ['instructor-workload'] });
    queryClient.invalidateQueries({ queryKey: ['unified-calendar'] });
    queryClient.invalidateQueries({ queryKey: ['coverage-gaps'] });
  };

  const declare = useMutation({
    mutationFn: (target: number) =>
      instructorsApi.declareWindow({
        instructor: target,
        weekday,
        start_time: `${startTime}:00`,
        end_time: `${endTime}:00`,
        preference,
      }),
    onSuccess: ({ data }) => {
      invalidate();
      toast(
        `Declared ${WEEKDAYS[data.weekday]} ${data.start_time}–${data.end_time}.`,
        'success',
      );
    },
    onError: () => toast('That availability window was refused.', 'error'),
  });

  const recordAbsence = useMutation({
    mutationFn: (body: Parameters<typeof instructorsApi.recordAbsence>[0]) =>
      instructorsApi.recordAbsence(body),
    onSuccess: () => {
      invalidate();
      setAbsenceStart('');
      setAbsenceEnd('');
      toast('Absence recorded.', 'success');
    },
    onError: () => toast('That absence was refused.', 'error'),
  });

  const approve = useMutation({
    mutationFn: (id: number) => instructorsApi.approveAbsence(id),
    onSuccess: () => {
      invalidate();
      toast('Absence approved.', 'success');
    },
    onError: () => toast('That absence could not be approved.', 'error'),
  });

  const summary = useMemo(() => {
    const counts = board.data?.counts ?? {};
    return [
      { key: 'in_session', label: 'In session' },
      { key: 'on_leave', label: 'On leave' },
      { key: 'preferred', label: 'Preferred' },
      { key: 'available', label: 'Available' },
      { key: 'unavailable', label: 'Unavailable' },
    ].map((entry) => ({ ...entry, count: counts[entry.key] ?? 0 }));
  }, [board.data?.counts]);

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">Instructors</h1>
          <p className="text-sm text-neutral-500">
            {board.data?.total ?? 0} on the roster · who can teach, when, and within
            what duty limits.
          </p>
        </div>
        <div className="flex gap-1 rounded-lg bg-neutral-100 p-1">
          {([
            ['board', 'Board'],
            ['availability', 'Availability & leave'],
            ['workload', 'Workload'],
            ['calendar', 'Calendar & gaps'],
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

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {summary.map((entry) => (
          <div key={entry.key} className="rounded-xl border border-neutral-200 bg-white p-3">
            <p className="text-xs uppercase tracking-wide text-neutral-400">
              {entry.label}
            </p>
            <p className="text-2xl font-semibold text-neutral-900">{entry.count}</p>
          </div>
        ))}
      </div>

      <div className="flex flex-wrap gap-3">
        <select
          value={activeId ?? ''}
          onChange={(event) => setSelected(Number(event.target.value))}
          className="rounded-lg border border-neutral-300 px-3 py-2 text-sm"
        >
          {rows.map((row) => (
            <option key={row.user_id} value={row.user_id}>
              {row.name}
            </option>
          ))}
        </select>
      </div>

      {tab === 'board' && (
        <section className="rounded-xl border border-neutral-200 bg-white p-5">
          <h2 className="font-semibold text-neutral-900">Live status</h2>
          <p className="mt-1 text-sm text-neutral-500">
            Derived from the timetable and approved leave, not stored — the person
            in session is working even if an absence overlaps them.
          </p>
          <ul className="mt-4 divide-y divide-neutral-100">
            {rows.map((row: StatusRow) => (
              <li key={row.user_id} className="flex flex-wrap items-center gap-x-3 py-2">
                <span className="w-48 font-medium text-neutral-900">{row.name}</span>
                <span
                  className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[row.status]}`}
                >
                  {row.label}
                </span>
                <span className="text-sm text-neutral-500">{row.detail}</span>
                {row.declared_today.map((window) => (
                  <span
                    key={window.id}
                    className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px] text-neutral-600"
                  >
                    today {window.start_time}–{window.end_time}
                  </span>
                ))}
              </li>
            ))}
            {rows.length === 0 && (
              <li className="py-4 text-sm text-neutral-500">
                No instructors on the roster.
              </li>
            )}
          </ul>
        </section>
      )}

      {tab === 'availability' && (
        <>
          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">Declared availability</h2>
            <p className="mt-1 text-sm text-neutral-500">
              Recurring weekly hours, effective-dated so last term's declaration
              does not authorise this term's timetable.
            </p>
            <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <label className="text-sm">
                <span className="mb-1 block text-neutral-600">Day</span>
                <select
                  value={weekday}
                  onChange={(event) => setWeekday(Number(event.target.value))}
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                >
                  {WEEKDAYS.map((name, index) => (
                    <option key={name} value={index}>{name}</option>
                  ))}
                </select>
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-neutral-600">From</span>
                <input
                  type="time"
                  value={startTime}
                  onChange={(event) => setStartTime(event.target.value)}
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-neutral-600">Until</span>
                <input
                  type="time"
                  value={endTime}
                  onChange={(event) => setEndTime(event.target.value)}
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-neutral-600">Preference</span>
                <select
                  value={preference}
                  onChange={(event) => setPreference(event.target.value as Preference)}
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                >
                  {Object.entries(PREFERENCE_LABEL).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              <div className="flex items-end">
                <button
                  type="button"
                  disabled={declare.isPending || activeId === null}
                  onClick={() => declare.mutate(activeId as number)}
                  className="w-full rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {canManage ? 'Declare for them' : 'Declare my hours'}
                </button>
              </div>
            </div>

            <table className="mt-5 w-full text-left text-sm">
              <thead className="text-xs uppercase text-neutral-400">
                <tr>
                  <th className="py-2">Day</th>
                  <th>Hours</th>
                  <th>Preference</th>
                  <th>Entered by</th>
                </tr>
              </thead>
              <tbody>
                {(windows.data ?? []).map((window: DeclaredWindow) => (
                  <tr key={window.id} className="border-t border-neutral-100">
                    <td className="py-2 font-medium text-neutral-900">
                      {WEEKDAYS[window.weekday]}
                    </td>
                    <td>{window.start_time}–{window.end_time} ({window.minutes / 60}h)</td>
                    <td className="text-neutral-600">
                      {PREFERENCE_LABEL[window.preference]}
                    </td>
                    <td className="text-neutral-500">
                      {window.declared_on_behalf
                        ? `${window.declared_by_name || 'A coordinator'} (on their behalf)`
                        : 'Self-declared'}
                    </td>
                  </tr>
                ))}
                {(windows.data ?? []).length === 0 && (
                  <tr>
                    <td colSpan={4} className="py-4 text-neutral-500">
                      Nothing declared — this instructor reads as unavailable, not
                      as free.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </section>

          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">Leave &amp; absence</h2>
            <p className="mt-1 text-sm text-neutral-500">
              Only an <em>approved</em> absence blocks an assignment — a pending
              request is a request.
            </p>
            <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="text-sm">
                <span className="mb-1 block text-neutral-600">From</span>
                <input
                  type="datetime-local"
                  value={absenceStart}
                  onChange={(event) => setAbsenceStart(event.target.value)}
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-neutral-600">Until</span>
                <input
                  type="datetime-local"
                  value={absenceEnd}
                  onChange={(event) => setAbsenceEnd(event.target.value)}
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                />
              </label>
              <label className="text-sm">
                <span className="mb-1 block text-neutral-600">Category</span>
                <select
                  value={absenceCategory}
                  onChange={(event) =>
                    setAbsenceCategory(event.target.value as AbsenceCategory)
                  }
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2"
                >
                  {Object.entries(CATEGORY_LABEL).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              <div className="flex items-end">
                <button
                  type="button"
                  disabled={
                    recordAbsence.isPending ||
                    activeId === null ||
                    !absenceStart ||
                    !absenceEnd
                  }
                  onClick={() =>
                    recordAbsence.mutate({
                      instructor: activeId as number,
                      start_at: new Date(absenceStart).toISOString(),
                      end_at: new Date(absenceEnd).toISOString(),
                      category: absenceCategory,
                      status: canManage ? 'approved' : 'pending',
                    })
                  }
                  className="w-full rounded-lg border border-neutral-300 px-3 py-2 text-sm font-medium hover:bg-neutral-50 disabled:opacity-50"
                >
                  Record absence
                </button>
              </div>
            </div>

            <ul className="mt-4 divide-y divide-neutral-100">
              {(absences.data ?? []).map((absence: Absence) => (
                <li key={absence.id} className="flex flex-wrap items-center gap-x-3 py-2 text-sm">
                  <span className="w-10 font-medium text-neutral-900">
                    {absence.category_display}
                  </span>
                  <span className="text-neutral-600">
                    {formatWhen(absence.start_at)} → {formatTime(absence.end_at)}
                  </span>
                  {absence.reason && (
                    <span className="text-neutral-500">{absence.reason}</span>
                  )}
                  <span
                    className={`rounded px-2 py-0.5 text-xs ${
                      absence.status === 'approved'
                        ? 'bg-green-100 text-green-800'
                        : 'bg-amber-100 text-amber-800'
                    }`}
                  >
                    {absence.status}
                  </span>
                  {canManage && absence.status === 'pending' && (
                    <button
                      type="button"
                      onClick={() => approve.mutate(absence.id)}
                      className="text-xs text-blue-700 hover:text-blue-900"
                    >
                      Approve
                    </button>
                  )}
                </li>
              ))}
              {(absences.data ?? []).length === 0 && (
                <li className="py-4 text-sm text-neutral-500">No absence recorded.</li>
              )}
            </ul>
          </section>
        </>
      )}

      {tab === 'workload' && workload.data && (
        <section className="rounded-xl border border-neutral-200 bg-white p-5">
          <h2 className="font-semibold text-neutral-900">{workload.data.name}</h2>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm text-neutral-500">
              Week of {formatDate(workload.data.week_from)} –{' '}
              {formatDate(workload.data.week_to)}
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => shiftWeek(-1)}
                className="rounded border border-neutral-300 px-2 py-1 text-sm"
              >
                ←
              </button>
              {weekAnchor && (
                <button
                  type="button"
                  onClick={() => setWeekAnchor('')}
                  className="text-xs text-neutral-500 hover:text-neutral-800"
                >
                  This week
                </button>
              )}
              <button
                type="button"
                onClick={() => shiftWeek(1)}
                className="rounded border border-neutral-300 px-2 py-1 text-sm"
              >
                →
              </button>
            </div>
          </div>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {[
              ['Flight sessions', workload.data.teaching.flight_sessions],
              ['Simulator sessions', workload.data.teaching.simulator_sessions],
              ['Room sessions', workload.data.teaching.room_sessions],
              ['Total hours', `${workload.data.teaching.total_hours}h`],
            ].map(([label, value]) => (
              <div
                key={String(label)}
                className="rounded-xl border border-neutral-200 p-3"
              >
                <p className="text-xs uppercase tracking-wide text-neutral-400">
                  {label}
                </p>
                <p className="text-xl font-semibold text-neutral-900">{value}</p>
              </div>
            ))}
          </div>

          <h3 className="mt-6 text-sm font-semibold text-neutral-700">
            Duty standing
          </h3>
          {workload.data.duty_warnings.length === 0 ? (
            <p className="mt-2 rounded-lg bg-green-50 px-3 py-2 text-sm text-green-800">
              Within limits — {workload.data.teaching.flight_hours}h flown this week.
            </p>
          ) : (
            <ul className="mt-2 space-y-2">
              {workload.data.duty_warnings.map((warning, index) => (
                <li
                  key={`${warning.code}-${index}`}
                  className={`rounded-lg px-3 py-2 text-sm ${
                    warning.severity === 'blocked'
                      ? 'bg-red-50 text-red-800'
                      : 'bg-amber-50 text-amber-800'
                  }`}
                >
                  {warning.message}
                </li>
              ))}
            </ul>
          )}

          <h3 className="mt-6 text-sm font-semibold text-neutral-700">By day</h3>
          <ul className="mt-2 divide-y divide-neutral-100">
            {workload.data.days.map((day) => (
              <li key={day.date} className="py-2">
                <p className="text-sm font-medium text-neutral-900">
                  {formatDate(day.date)} · {day.hours}h
                </p>
                <ul className="mt-1 space-y-1">
                  {day.items.map((item) => (
                    <li key={item.reference} className="text-sm text-neutral-600">
                      {formatTime(item.start_at)}–{formatTime(item.end_at)} ·{' '}
                      {item.label}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
            {workload.data.days.length === 0 && (
              <li className="py-3 text-sm text-neutral-500">
                Nothing scheduled this week.
              </li>
            )}
          </ul>
        </section>
      )}

      {tab === 'calendar' && (
        <>
          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">One calendar</h2>
            <p className="mt-1 text-sm text-neutral-500">
              Rooms and aircraft in a single feed — planning a week should not
              mean opening three screens.
            </p>
            <p className="mt-2 text-xs text-neutral-400">
              {Object.entries(calendar.data?.by_resource ?? {})
                .map(([key, value]) => `${value} ${key}`)
                .join(' · ')}
            </p>
            <ul className="mt-3 divide-y divide-neutral-100">
              {(calendar.data?.entries ?? []).map((entry: UnifiedEntry) => (
                <li
                  key={entry.reference}
                  className="flex flex-wrap items-center gap-x-3 py-2 text-sm"
                >
                  <span className="w-44 shrink-0 text-neutral-500">
                    {formatWhen(entry.start_at)}
                  </span>
                  <span className="font-medium text-neutral-900">{entry.label}</span>
                  <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px] text-neutral-600">
                    {entry.resource}
                  </span>
                  {entry.instructor && (
                    <span className="text-neutral-500">· {entry.instructor}</span>
                  )}
                </li>
              ))}
              {(calendar.data?.entries ?? []).length === 0 && (
                <li className="py-4 text-sm text-neutral-500">
                  Nothing scheduled in the next 30 days.
                </li>
              )}
            </ul>
          </section>

          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">
              Declared but unstaffed
            </h2>
            <p className="mt-1 text-sm text-neutral-500">
              Hours instructors advertised and nobody is assigned to — the gaps a
              coordinator would otherwise find by hand.
            </p>
            {(gaps.data?.gaps ?? []).length === 0 && (
              <p className="mt-3 rounded-lg bg-green-50 px-3 py-2 text-sm text-green-800">
                Every declared hour in the coming week has somebody free.
              </p>
            )}
            <ul className="mt-3 divide-y divide-neutral-100">
              {(gaps.data?.gaps ?? []).map((gap: CoverageGap) => (
                <li key={`${gap.date}-${gap.start_time}`} className="py-2 text-sm">
                  <p className="font-medium text-neutral-900">
                    {formatDate(gap.date)} from {gap.start_time} ·{' '}
                    {gap.uncovered_hours}h open
                  </p>
                  <p className="text-xs text-neutral-400">
                    {gap.hours.slice(0, 8).join(', ')}
                    {gap.hours.length > 8 && '…'}
                  </p>
                  <p className="mt-1 text-neutral-600">
                    {gap.free_instructors.map((person) => person.name).join(', ')}
                  </p>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}

/**
 * Read a scheduling payload's declared zone into module state.
 *
 * Called during render rather than in an effect so the first paint is already
 * in campus time — an effect would render one frame in the laptop's zone,
 * which is exactly the one-hour drift this exists to prevent.
 */
function rememberCampusTimezoneSafe(tz: string | undefined): void {
  if (tz) rememberCampusTimezone(tz);
}
