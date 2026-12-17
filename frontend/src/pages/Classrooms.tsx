/**
 * Classrooms & Sessions (Phase 3, Sprint 13).
 *
 * Four surfaces a coordinator works from:
 * - **Rooms** — the registry grid with capacity, equipment, accessibility
 *   features and how much of the estate is booked.
 * - **Book a session** — pick a room, a window and a headcount; a clash comes
 *   back as a **409** whose banner names the session that holds the room and
 *   offers one-click alternatives (a free room, or the same room at a free
 *   hour). A refusal without a way forward is a bug, not a feature.
 * - **Availability** — the chosen room's day as an hour strip, every hour
 *   either free or in use, with utilisation derived server-side.
 * - **Calendar & conflicts** — the coming month's sessions, plus the audit
 *   aid that reports any overlap inside a room.
 *
 * Staffing lives here too, because the session is what you are staffing: each
 * session carries its roster, and a coordinator adds a name without leaving
 * the page. A refused assignment answers **409** naming the *cross-booking*
 * that holds the instructor — a flight, a simulator session or another room,
 * not just this page's own table — plus the covering absence, the duty
 * warnings, and one-click free alternatives.
 *
 * Presentation only: every write is re-gated server-side on schedule.manage.
 */
import { Fragment, useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  asBookingConflict,
  classroomsApi,
  SESSION_TYPE_LABELS,
  type Alternative,
  type BookingConflict,
  type BookingStatus,
  type CalendarEntry,
  type ClassroomBooking,
  type DayConflict,
  type RoomType,
  type SessionType,
} from '@/api/classrooms';
import {
  asAssignmentRefusal,
  CATEGORY_LABEL,
  instructorsApi,
  STATUS_STYLE as LIVE_STYLE,
  type AssignmentRefusal,
  type Assignment,
  type AssignmentRole,
  type Commitment,
  type StatusRow,
} from '@/api/instructors';
import { unpackList } from '@/api/pagination';
import {
  campusDayOffset,
  campusInstant,
  campusParts,
  formatDate,
  formatWhen,
  rememberCampusTimezone,
} from '@/lib/campusTime';
import { useRoles } from '@/hooks/useRoles';
import { useToast } from '@/hooks/useToast';

type Tab = 'rooms' | 'bookings' | 'calendar';

const ROOM_TYPE_LABEL: Record<RoomType, string> = {
  physical: 'Physical',
  virtual: 'Virtual',
  hybrid: 'Hybrid',
};

const STATUS_STYLE: Record<BookingStatus, string> = {
  scheduled: 'bg-blue-100 text-blue-800',
  cancelled: 'bg-neutral-100 text-neutral-500 line-through',
  completed: 'bg-green-100 text-green-800',
};

const ROLE_LABEL: Record<AssignmentRole, string> = {
  lead: 'Lead',
  assistant: 'Assistant',
  observer: 'Observer',
};

const SOURCE_LABEL: Record<Commitment['source'], string> = {
  flight: 'Flight',
  simulator: 'Simulator',
  ground: 'Ground school',
  room: 'Room',
};

/** Stable empty arrays — a fresh `[]` on every render is a new identity. */
const NO_BOOKINGS: ClassroomBooking[] = [];
const NO_ROWS: StatusRow[] = [];
const NO_ASSIGNMENTS: Assignment[] = [];

/** Campus-local clock range, e.g. `09:00–11:00`. */
function campusRange(startAt: string, endAt: string): string {
  const pad = (value: number) => String(value).padStart(2, '0');
  const start = campusParts(startAt);
  const end = campusParts(endAt);
  return `${pad(start.hour)}:${pad(start.minute)}–${pad(end.hour)}:${pad(end.minute)}`;
}

export default function Classrooms() {
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const { hasAnyRole } = useRoles();
  // Mirrors the backend's RoomBooker: reading is open, writing needs
  // schedule.manage, which lands on coordinators and admins.
  const canBook = hasAnyRole([
    'platform_admin', 'institution_admin', 'course_admin', 'training_coordinator',
  ]);

  const [tab, setTab] = useState<Tab>('rooms');
  const [search, setSearch] = useState('');
  const [roomType, setRoomType] = useState('');
  const [selectedRoom, setSelectedRoom] = useState<number | null>(null);
  const [dayOffset, setDayOffset] = useState(1);
  const [conflict, setConflict] = useState<BookingConflict | null>(null);

  const [title, setTitle] = useState('');
  const [sessionType, setSessionType] = useState<SessionType>('lecture');
  const [startHour, setStartHour] = useState(9);
  const [endHour, setEndHour] = useState(11);
  const [headcount, setHeadcount] = useState(0);

  // Staffing state. `staffing` is the booking whose picker is open, so at
  // most one refusal banner is on screen and it always belongs to the
  // session the coordinator just clicked.
  const [staffing, setStaffing] = useState<number | null>(null);
  const [offered, setOffered] = useState('');
  const [assignRole, setAssignRole] = useState<AssignmentRole>('lead');
  const [enforceDeclared, setEnforceDeclared] = useState(false);
  const [refusal, setRefusal] = useState<AssignmentRefusal | null>(null);

  const targetDay = useMemo(() => {
    const day = new Date();
    day.setDate(day.getDate() + dayOffset);
    return day;
  }, [dayOffset]);
  const dayIso = useMemo(() => {
    const copy = new Date(targetDay);
    const offset = copy.getTimezoneOffset() * 60000;
    return new Date(copy.getTime() - offset).toISOString().slice(0, 10);
  }, [targetDay]);

  const rooms = useQuery({
    queryKey: ['classrooms', search, roomType],
    queryFn: async () => unpackList((await classroomsApi.list({ search, room_type: roomType })).data),
  });

  const bookings = useQuery({
    queryKey: ['classroom-bookings', selectedRoom],
    queryFn: async () =>
      unpackList((await classroomsApi.bookings(selectedRoom ? { classroom: selectedRoom } : {})).data),
  });

  const availability = useQuery({
    queryKey: ['room-availability', selectedRoom, dayIso],
    queryFn: async () => (await classroomsApi.availability(selectedRoom as number, dayIso)).data,
    enabled: selectedRoom !== null,
  });

  const calendar = useQuery({
    queryKey: ['room-calendar'],
    queryFn: async () => (await classroomsApi.calendar(30)).data,
    enabled: tab === 'calendar',
  });

  const conflicts = useQuery({
    queryKey: ['classroom-conflicts', dayIso],
    queryFn: async () => (await classroomsApi.conflicts(dayIso)).data,
    enabled: tab === 'calendar',
  });

  // Live instructor status, read fresh each time the tab opens: a stored
  // status would be wrong the moment the timetable moves.
  const board = useQuery({
    queryKey: ['instructor-board'],
    queryFn: async () => (await instructorsApi.board()).data,
    enabled: tab === 'bookings',
  });

  // Remember the campus zone from whichever payload answers first; every
  // subsequent render formats against it. Declared after the queries so the
  // dependencies exist.
  useEffect(() => {
    rememberCampusTimezone(
      availability.data?.timezone
        ?? calendar.data?.timezone
        ?? conflicts.data?.timezone
        ?? board.data?.timezone,
    );
  }, [
    availability.data?.timezone,
    calendar.data?.timezone,
    conflicts.data?.timezone,
    board.data?.timezone,
  ]);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['classrooms'] });
    queryClient.invalidateQueries({ queryKey: ['classroom-bookings'] });
    queryClient.invalidateQueries({ queryKey: ['room-availability'] });
    queryClient.invalidateQueries({ queryKey: ['room-calendar'] });
    queryClient.invalidateQueries({ queryKey: ['classroom-conflicts'] });
    // Staffing moves the board, the unified calendar and any coverage gap.
    queryClient.invalidateQueries({ queryKey: ['instructor-board'] });
    queryClient.invalidateQueries({ queryKey: ['instructor-workload'] });
    queryClient.invalidateQueries({ queryKey: ['unified-calendar'] });
    queryClient.invalidateQueries({ queryKey: ['coverage-gaps'] });
  };

  const book = useMutation({
    mutationFn: (body: Parameters<typeof classroomsApi.book>[0]) => classroomsApi.book(body),
    onSuccess: ({ data: booking }) => {
      setConflict(null);
      setTitle('');
      setSelectedRoom(booking.classroom);
      invalidate();
      toast(`${booking.classroom_code} booked for ${formatWhen(booking.start_at)}.`, 'success');
    },
    onError: (error) => {
      const clash = asBookingConflict(error);
      if (clash) {
        rememberCampusTimezone(clash.timezone);
        setConflict(clash);
        return;
      }
      const detail = (error as { response?: { data?: Record<string, unknown> } })?.response?.data;
      const message =
        typeof detail?.detail === 'string'
          ? detail.detail
          : typeof detail === 'object' && detail
            ? Object.values(detail).flat().join(' ') || 'The room could not be booked.'
            : 'The room could not be booked.';
      toast(message, 'error');
    },
  });

  const cancel = useMutation({
    mutationFn: ({ id, reason }: { id: number; reason: string }) => classroomsApi.cancel(id, reason),
    onSuccess: ({ data: booking }) => {
      invalidate();
      toast(`“${booking.title}” cancelled; ${booking.classroom_code} released.`, 'success');
    },
    onError: () => toast('That booking could not be cancelled.', 'error'),
  });

  const complete = useMutation({
    mutationFn: (id: number) => classroomsApi.complete(id),
    onSuccess: () => {
      invalidate();
      toast('Session marked complete.', 'success');
    },
    onError: () => toast('That session could not be completed.', 'error'),
  });

  const assign = useMutation({
    mutationFn: ({ bookingId, ...body }: {
      bookingId: number;
      instructor: number;
      role: AssignmentRole;
      enforce_declaration: boolean;
    }) => instructorsApi.assign(bookingId, body),
    onSuccess: ({ data }) => {
      setRefusal(null);
      setStaffing(null);
      setOffered('');
      invalidate();
      toast(
        `${data.instructor_name} is on as ${data.role === 'lead' ? 'lead instructor' : data.role}.`,
        'success',
      );
    },
    onError: (error) => {
      // A refusal is an answer, not a dead end: keep the banner and let the
      // coordinator read the clash and take one of the free names.
      const refused = asAssignmentRefusal(error);
      if (refused) {
        setRefusal(refused);
        return;
      }
      const detail = (error as { response?: { data?: Record<string, unknown> } })?.response?.data;
      const message =
        typeof detail?.detail === 'string'
          ? detail.detail
          : 'That instructor could not be added to the session.';
      toast(message, 'error');
    },
  });

  const unassign = useMutation({
    mutationFn: (assignmentId: number) => instructorsApi.unassign(assignmentId),
    onSuccess: () => {
      invalidate();
      toast('Removed from the roster.', 'success');
    },
    onError: () => toast('That instructor could not be removed.', 'error'),
  });

  const submitBooking = () => {
    if (selectedRoom === null) {
      toast('Choose a room first.', 'error');
      return;
    }
    if (!title.trim()) {
      toast('Give the session a title.', 'error');
      return;
    }
    if (endHour <= startHour) {
      toast('The session must end after it starts.', 'error');
      return;
    }
    setConflict(null);
    book.mutate({
      classroom_id: selectedRoom,
      title: title.trim(),
      session_type: sessionType,
      start_at: campusInstant(dayIso, startHour),
      end_at: campusInstant(dayIso, endHour),
      expected_attendance: Number(headcount) || 0,
    });
  };

  /** One-click way out of a clash: same room, different hour. */
  const takeAlternative = (alt: Alternative) => {
    const start = campusParts(alt.start_at);
    const end = campusParts(alt.end_at);
    setSelectedRoom(alt.classroom_id);
    if (alt.kind === 'slot') {
      setDayOffset(campusDayOffset(alt.start_at));
    }
    setStartHour(start.hour);
    setEndHour(end.hour > start.hour ? end.hour : start.hour + 1);
    setConflict(null);
    toast(
      alt.kind === 'slot'
        ? `${alt.code} moved to ${formatWhen(alt.start_at)} — book it to confirm.`
        : `${alt.code} is free for that window — book it to confirm.`,
      'info',
    );
  };

  /** One click on a free name takes the whole refusal's advice. */
  const takeFreeInstructor = (userId: number) => {
    setOffered(String(userId));
    setRefusal(null);
    assign.mutate({
      bookingId: staffing as number,
      instructor: userId,
      role: assignRole,
      enforce_declaration: enforceDeclared,
    });
  };

  const toggleStaffing = (bookingId: number) => {
    setRefusal(null);
    setOffered('');
    setStaffing((open) => (open === bookingId ? null : bookingId));
  };

  const submitStaffing = () => {
    if (staffing === null || !offered) return;
    setRefusal(null);
    assign.mutate({
      bookingId: staffing,
      instructor: Number(offered),
      role: assignRole,
      enforce_declaration: enforceDeclared,
    });
  };

  const bookingList = bookings.data ?? NO_BOOKINGS;
  const scheduledList = bookingList.filter((booking) => booking.status === 'scheduled');
  const unstaffedCount = scheduledList.filter(
    (booking) => (booking.assignments ?? NO_ASSIGNMENTS).length === 0,
  ).length;

  /** Free people first, exceptions after — but never hidden. */
  const staffableRows = useMemo(() => {
    const rows = board.data?.rows ?? NO_ROWS;
    const isFree = (row: StatusRow) =>
      row.status === 'available' || row.status === 'preferred';
    return [...rows].sort((a, b) => Number(isFree(b)) - Number(isFree(a)));
  }, [board.data]);

  const pickedRow = staffableRows.find((row) => String(row.user_id) === offered) ?? null;

  const roomsList = rooms.data ?? [];
  const activeRoom = roomsList.find((r) => r.id === selectedRoom) ?? null;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">Classrooms &amp; sessions</h1>
          <p className="text-sm text-neutral-500">
            {roomsList.length} room{roomsList.length === 1 ? '' : 's'} · book a session, read a
            day at a time, and keep one calendar.
          </p>
        </div>
        <div className="flex gap-1 rounded-lg bg-neutral-100 p-1">
          {(['rooms', 'bookings', 'calendar'] as Tab[]).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium capitalize ${
                tab === key ? 'bg-white text-neutral-900 shadow-sm' : 'text-neutral-600'
              }`}
            >
              {key === 'bookings' ? 'Book a session' : key}
            </button>
          ))}
        </div>
      </header>

      {tab === 'rooms' && (
        <>
          <div className="flex flex-wrap gap-3">
            <input
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Search code, name or building"
              className="rounded-lg border border-neutral-300 px-3 py-2 text-sm"
            />
            <select
              value={roomType}
              onChange={(event) => setRoomType(event.target.value)}
              className="rounded-lg border border-neutral-300 px-3 py-2 text-sm"
            >
              <option value="">Every room type</option>
              {Object.entries(ROOM_TYPE_LABEL).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {roomsList.map((room) => (
              <button
                key={room.id}
                type="button"
                onClick={() => setSelectedRoom(room.id)}
                className={`rounded-xl border p-4 text-left transition ${
                  selectedRoom === room.id
                    ? 'border-blue-500 ring-2 ring-blue-200'
                    : 'border-neutral-200 hover:border-neutral-300'
                }`}
              >
                <div className="flex items-baseline justify-between">
                  <span className="font-semibold text-neutral-900">{room.code}</span>
                  <span className="text-xs uppercase tracking-wide text-neutral-400">
                    {ROOM_TYPE_LABEL[room.room_type]}
                  </span>
                </div>
                <p className="text-sm text-neutral-600">{room.name}</p>
                <p className="mt-1 text-xs text-neutral-500">
                  {room.location || 'No location'} ·{' '}
                  {room.is_virtual ? 'unlimited seats' : `${room.capacity} seats`}
                </p>
                <p className="mt-2 text-xs text-neutral-400">
                  {room.upcoming_count} upcoming · {room.booking_count} total
                </p>
                {(room.equipment.length > 0 || room.accessibility_features.length > 0) && (
                  <p className="mt-2 flex flex-wrap gap-1">
                    {[...new Set([...room.equipment, ...room.accessibility_features])].map((item) => (
                      <span
                        key={item}
                        className="rounded bg-neutral-100 px-1.5 py-0.5 text-[11px] text-neutral-600"
                      >
                        {item.replace(/_/g, ' ')}
                      </span>
                    ))}
                  </p>
                )}
              </button>
            ))}
            {roomsList.length === 0 && (
              <p className="text-sm text-neutral-500">No rooms match that search.</p>
            )}
          </div>

          {activeRoom && (
            <section className="rounded-xl border border-neutral-200 bg-white p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="font-semibold text-neutral-900">
                  {activeRoom.code} · {activeRoom.name}
                </h2>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setDayOffset((d) => Math.max(0, d - 1))}
                    className="rounded border border-neutral-300 px-2 py-1 text-sm"
                  >
                    ←
                  </button>
                  <span className="text-sm text-neutral-600">{formatDate(dayIso)}</span>
                  <button
                    type="button"
                    onClick={() => setDayOffset((d) => d + 1)}
                    className="rounded border border-neutral-300 px-2 py-1 text-sm"
                  >
                    →
                  </button>
                </div>
              </div>

              {availability.data && (
                <>
                  <p className="mt-1 text-sm text-neutral-500">
                    {availability.data.booked_hours}h booked ·{' '}
                    {availability.data.utilisation_percent}% of the teaching day
                  </p>
                  <div className="mt-3 flex flex-wrap gap-1">
                    {availability.data.slots.map((slot) => (
                      <div
                        key={slot.hour}
                        title={
                          slot.booking
                            ? `${slot.booking.title} (${formatWhen(slot.booking.start_at)})`
                            : 'Free'
                        }
                        className={`h-9 w-11 rounded text-center text-[11px] leading-9 ${
                          slot.state === 'in_use'
                            ? 'bg-indigo-200 text-indigo-900'
                            : 'bg-neutral-100 text-neutral-400'
                        }`}
                      >
                        {String(slot.hour).padStart(2, '0')}
                      </div>
                    ))}
                  </div>
                </>
              )}

              {canBook && (
                <div className="mt-4 border-t border-neutral-100 pt-4">
                  <button
                    type="button"
                    onClick={() => {
                      setTab('bookings');
                      setDayOffset(1);
                    }}
                    className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700"
                  >
                    Book {activeRoom.code}
                  </button>
                </div>
              )}
            </section>
          )}
        </>
      )}

      {tab === 'bookings' && (
        <section className="rounded-xl border border-neutral-200 bg-white p-5">
          <h2 className="font-semibold text-neutral-900">Book a session</h2>
          {conflict && (
            <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 p-4">
              <p className="font-medium text-amber-900">{conflict.detail}</p>
              <p className="mt-1 text-sm text-amber-800">
                “{conflict.overlapping.title}” holds this room{' '}
                {formatWhen(conflict.overlapping.start_at)}–{formatWhen(conflict.overlapping.end_at)}
                {conflict.overlapping.instructor ? ` (${conflict.overlapping.instructor})` : ''}.
              </p>
              {conflict.alternatives.length > 0 ? (
                <>
                  <p className="mt-3 text-sm font-medium text-amber-900">
                    Free instead — one click to switch:
                  </p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {conflict.alternatives.map((alt) => (
                      <button
                        key={`${alt.kind}-${alt.classroom_id}-${alt.start_at}`}
                        type="button"
                        onClick={() => takeAlternative(alt)}
                        className="rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-sm text-amber-900 hover:bg-amber-100"
                      >
                        {alt.kind === 'slot' ? 'Same room · ' : `${alt.code} · `}
                        {formatWhen(alt.start_at)}
                        {alt.kind === 'room' && alt.capacity > 0 && ` (${alt.capacity} seats)`}
                      </button>
                    ))}
                  </div>
                </>
              ) : (
                <p className="mt-3 text-sm text-amber-800">
                  Nothing free in the next few days — try another room or day.
                </p>
              )}
            </div>
          )}

          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Room</span>
              <select
                value={selectedRoom ?? ''}
                onChange={(event) => setSelectedRoom(event.target.value ? Number(event.target.value) : null)}
                className="w-full rounded-lg border border-neutral-300 px-3 py-2"
              >
                <option value="">Choose a room…</option>
                {roomsList.map((room) => (
                  <option key={room.id} value={room.id}>
                    {room.code} · {room.name}
                    {room.is_virtual ? '' : ` (${room.capacity})`}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Title</span>
              <input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="Instrumentation"
                className="w-full rounded-lg border border-neutral-300 px-3 py-2"
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Session type</span>
              <select
                value={sessionType}
                onChange={(event) => setSessionType(event.target.value as SessionType)}
                className="w-full rounded-lg border border-neutral-300 px-3 py-2"
              >
                {Object.entries(SESSION_TYPE_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Day</span>
              <input
                type="date"
                value={dayIso}
                onChange={(event) => {
                  const chosen = new Date(`${event.target.value}T00:00:00`);
                  setDayOffset(
                    Math.round((chosen.getTime() - new Date().setHours(0, 0, 0, 0)) / 86_400_000),
                  );
                }}
                className="w-full rounded-lg border border-neutral-300 px-3 py-2"
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">From</span>
              <input
                type="time"
                value={String(startHour).padStart(2, '0') + ':00'}
                onChange={(event) => setStartHour(Number(event.target.value.slice(0, 2)))}
                className="w-full rounded-lg border border-neutral-300 px-3 py-2"
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Until</span>
              <input
                type="time"
                value={String(endHour).padStart(2, '0') + ':00'}
                onChange={(event) => setEndHour(Number(event.target.value.slice(0, 2)))}
                className="w-full rounded-lg border border-neutral-300 px-3 py-2"
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-neutral-600">Expected attendance</span>
              <input
                type="number"
                min={0}
                value={headcount}
                onChange={(event) => setHeadcount(Number(event.target.value))}
                className="w-full rounded-lg border border-neutral-300 px-3 py-2"
              />
            </label>
          </div>

          {activeRoom && !activeRoom.is_virtual && headcount > activeRoom.capacity && (
            <p className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
              {activeRoom.code} seats {activeRoom.capacity}; {headcount} expected.
            </p>
          )}

          {canBook ? (
            <button
              type="button"
              onClick={submitBooking}
              disabled={book.isPending}
              className="mt-4 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {book.isPending ? 'Booking…' : 'Book the room'}
            </button>
          ) : (
            <p className="mt-4 rounded-lg bg-neutral-100 px-3 py-2 text-sm text-neutral-600">
              Only coordinators and admins may book rooms.
            </p>
          )}

          <div className="mt-6 border-t border-neutral-100 pt-4">
            <h3 className="text-sm font-semibold text-neutral-700">
              {selectedRoom ? `Sessions in room ${activeRoom?.code ?? ''}` : 'All sessions'}
            </h3>
            <p className="mt-1 text-xs text-neutral-500">
              {unstaffedCount > 0
                ? `${unstaffedCount} of ${scheduledList.length} scheduled sessions still need an instructor.`
                : `Every scheduled session is staffed (${scheduledList.length} in all).`}
            </p>
            <table className="mt-2 w-full text-left text-sm">
              <thead className="text-xs uppercase text-neutral-400">
                <tr>
                  <th className="py-2">Session</th>
                  <th>Room</th>
                  <th>When</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th>Staffed by</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {bookingList.map((booking: ClassroomBooking) => {
                  const roster = booking.assignments ?? NO_ASSIGNMENTS;
                  const open = staffing === booking.id;
                  return (
                    <Fragment key={booking.id}>
                      <tr className="border-t border-neutral-100">
                        <td className="py-2 font-medium text-neutral-900">{booking.title}</td>
                        <td>{booking.classroom_code}</td>
                        <td className="text-neutral-600">{formatWhen(booking.start_at)}</td>
                        <td className="text-neutral-600">{booking.session_type_display}</td>
                        <td>
                          <span className={`rounded px-2 py-0.5 text-xs ${STATUS_STYLE[booking.status]}`}>
                            {booking.status}
                          </span>
                        </td>
                        <td>
                          {roster.length === 0 ? (
                            <span className="text-xs text-amber-700">Nobody yet</span>
                          ) : (
                            <ul className="space-y-0.5">
                              {roster.map((assignment) => (
                                <li key={assignment.id} className="flex items-center gap-1.5 text-xs">
                                  <span className="text-neutral-800">{assignment.instructor_name}</span>
                                  <span className="rounded bg-neutral-100 px-1 py-0.5 text-[10px] uppercase tracking-wide text-neutral-500">
                                    {ROLE_LABEL[assignment.role]}
                                  </span>
                                  {canBook && booking.status === 'scheduled' && (
                                    <button
                                      type="button"
                                      title={`Take ${assignment.instructor_name} off this session`}
                                      onClick={() => unassign.mutate(assignment.id)}
                                      className="text-neutral-400 hover:text-red-600"
                                    >
                                      ×
                                    </button>
                                  )}
                                </li>
                              ))}
                            </ul>
                          )}
                          {booking.instructor_name && (
                            <p className="mt-0.5 text-[11px] text-neutral-400">
                              Nominal: {booking.instructor_name}
                            </p>
                          )}
                        </td>
                        <td className="whitespace-nowrap text-right">
                          {canBook && booking.status === 'scheduled' && (
                            <span className="flex justify-end gap-2">
                              <button
                                type="button"
                                onClick={() => toggleStaffing(booking.id)}
                                className={`text-xs ${
                                  open
                                    ? 'font-semibold text-blue-700'
                                    : 'text-blue-600 hover:text-blue-800'
                                }`}
                              >
                                {open ? 'Close' : roster.length > 0 ? 'Add' : 'Staff'}
                              </button>
                              <button
                                type="button"
                                onClick={() => complete.mutate(booking.id)}
                                className="text-xs text-neutral-500 hover:text-neutral-800"
                              >
                                Complete
                              </button>
                              <button
                                type="button"
                                onClick={() => cancel.mutate({ id: booking.id, reason: 'Cancelled by coordinator' })}
                                className="text-xs text-red-600 hover:text-red-800"
                              >
                                Cancel
                              </button>
                            </span>
                          )}
                        </td>
                      </tr>

                      {open && (
                        <tr>
                          <td colSpan={7} className="border-t border-blue-100 bg-blue-50/40 p-4">
                            <div className="flex flex-wrap items-end gap-3">
                              <label className="text-sm">
                                <span className="mb-1 block text-neutral-600">Instructor</span>
                                <select
                                  value={offered}
                                  onChange={(event) => {
                                    setOffered(event.target.value);
                                    setRefusal(null);
                                  }}
                                  className="rounded-lg border border-neutral-300 px-3 py-2"
                                >
                                  <option value="">Choose an instructor…</option>
                                  {staffableRows.map((row) => (
                                    <option key={row.user_id} value={row.user_id}>
                                      {row.name} — {row.label}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <label className="text-sm">
                                <span className="mb-1 block text-neutral-600">Role</span>
                                <select
                                  value={assignRole}
                                  onChange={(event) => setAssignRole(event.target.value as AssignmentRole)}
                                  className="rounded-lg border border-neutral-300 px-3 py-2"
                                >
                                  {Object.entries(ROLE_LABEL).map(([value, label]) => (
                                    <option key={value} value={value}>{label}</option>
                                  ))}
                                </select>
                              </label>
                              <label className="flex items-center gap-2 pb-2 text-sm text-neutral-700">
                                <input
                                  type="checkbox"
                                  checked={enforceDeclared}
                                  onChange={(event) => setEnforceDeclared(event.target.checked)}
                                />
                                Refuse anyone who has not declared these hours
                              </label>
                              <button
                                type="button"
                                onClick={submitStaffing}
                                disabled={!offered || assign.isPending}
                                className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                              >
                                {assign.isPending ? 'Checking…' : 'Add to the session'}
                              </button>
                            </div>

                            {pickedRow && (
                              <p className="mt-2 flex flex-wrap items-center gap-2 text-xs text-neutral-600">
                                <span className={`rounded px-1.5 py-0.5 ${LIVE_STYLE[pickedRow.status]}`}>
                                  {pickedRow.label}
                                </span>
                                {pickedRow.detail || 'No declared windows today — this will be accepted as it stands.'}
                              </p>
                            )}

                            {refusal && (
                              <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 p-4">
                                <p className="font-medium text-amber-900">{refusal.detail}</p>

                                {refusal.clashes.length > 0 && (
                                  <ul className="mt-2 space-y-1 text-sm text-amber-800">
                                    {refusal.clashes.map((clash) => (
                                      <li key={`${clash.source}-${clash.reference}-${clash.start_at}`}>
                                        <span className="rounded bg-amber-200 px-1 py-0.5 text-[10px] uppercase tracking-wide">
                                          {SOURCE_LABEL[clash.source] ?? clash.source}
                                        </span>{' '}
                                        {clash.label}
                                        {clash.reference ? ` (${clash.reference})` : ''} ·{' '}
                                        {campusRange(clash.start_at, clash.end_at)}
                                        {clash.claims_duty ? ' · counts as duty' : ''}
                                      </li>
                                    ))}
                                  </ul>
                                )}

                                {refusal.absence && (
                                  <p className="mt-2 text-sm text-amber-800">
                                    On {CATEGORY_LABEL[refusal.absence.category] ?? refusal.absence.category.toLowerCase()}
                                    {refusal.absence.reason ? ` — ${refusal.absence.reason}` : ''} ({formatWhen(refusal.absence.start_at)}–{formatWhen(refusal.absence.end_at)})
                                    {refusal.absence.substitute ? `, cover: ${refusal.absence.substitute}` : ''}.
                                  </p>
                                )}

                                {refusal.outside_declaration && (
                                  <p className="mt-2 text-sm text-amber-800">
                                    Outside every declared window. Leave the box unticked to assign anyway,
                                    or tick it to treat this as a refusal.
                                  </p>
                                )}

                                {refusal.duty_warnings.length > 0 && (
                                  <ul className="mt-2 space-y-1 text-sm">
                                    {refusal.duty_warnings.map((warning, index) => (
                                      <li
                                        key={`${warning.code}-${index}`}
                                        className={
                                          warning.severity === 'blocked'
                                            ? 'text-red-700'
                                            : 'text-amber-800'
                                        }
                                      >
                                        {warning.message}
                                      </li>
                                    ))}
                                  </ul>
                                )}

                                {refusal.alternatives.length > 0 ? (
                                  <>
                                    <p className="mt-3 text-sm font-medium text-amber-900">
                                      Free instead — one click to staff:
                                    </p>
                                    <div className="mt-2 flex flex-wrap gap-2">
                                      {refusal.alternatives.map((alt) => (
                                        <button
                                          key={alt.user_id}
                                          type="button"
                                          onClick={() => takeFreeInstructor(alt.user_id)}
                                          disabled={assign.isPending}
                                          className="rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-sm text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                                        >
                                          {alt.name}
                                          {alt.declared ? ' (declared)' : ''}
                                        </button>
                                      ))}
                                    </div>
                                  </>
                                ) : (
                                  <p className="mt-3 text-sm text-amber-800">
                                    Nobody else is free for this window — move the session, or accept the
                                    duty warning and assign anyway.
                                  </p>
                                )}
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
                {bookingList.length === 0 && (
                  <tr>
                    <td colSpan={7} className="py-4 text-neutral-500">No sessions booked.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'calendar' && (
        <>
          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">Next 30 days</h2>
            <ul className="mt-3 divide-y divide-neutral-100">
              {(calendar.data?.entries ?? []).map((entry: CalendarEntry) => (
                <li key={entry.booking_id} className="flex flex-wrap items-center gap-x-3 py-2 text-sm">
                  <span className="w-40 shrink-0 text-neutral-500">{formatWhen(entry.start_at)}</span>
                  <span className="font-medium text-neutral-900">{entry.label}</span>
                  <span className="text-neutral-500">{SESSION_TYPE_LABELS[entry.session_type]}</span>
                  {entry.instructor && (
                    <span className="text-neutral-500">· {entry.instructor}</span>
                  )}
                  {entry.location && <span className="text-neutral-400">· {entry.location}</span>}
                </li>
              ))}
              {(calendar.data?.entries ?? []).length === 0 && (
                <li className="py-4 text-sm text-neutral-500">Nothing booked in the next 30 days.</li>
              )}
            </ul>
          </section>

          <section className="rounded-xl border border-neutral-200 bg-white p-5">
            <h2 className="font-semibold text-neutral-900">Overlaps on {formatDate(dayIso)}</h2>
            <p className="mt-1 text-sm text-neutral-500">
              A room should never hold two sessions at once. This is the audit aid that proves it
              still does not — it reports anything an import or a direct write left behind.
            </p>
            {conflicts.data && conflicts.data.count === 0 && (
              <p className="mt-3 rounded-lg bg-green-50 px-3 py-2 text-sm text-green-800">
                No overlaps — every room is singly booked.
              </p>
            )}
            {(conflicts.data?.conflicts ?? []).map((clash: DayConflict) => (
              <div
                key={`${clash.classroom_id}-${clash.earlier.id}-${clash.later.id}`}
                className="mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900"
              >
                {clash.code}: “{clash.earlier.title}” runs to{' '}
                {formatWhen(clash.earlier.end_at)} while “{clash.later.title}” starts at{' '}
                {formatWhen(clash.later.start_at)}.
              </div>
            ))}
          </section>
        </>
      )}
    </div>
  );
}
