/**
 * Unified calendar (Phase 4, Sprint 19, task 1).
 *
 * The page exists because the schedule was in five places: classroom bookings,
 * simulator and flight bookings, live sessions, the published timetable, and
 * term deadlines. A student assembling their own week from five screens is the
 * problem this replaces — so the whole day's rows come from one call, and the
 * thing to get right is not the layout but the *scoping*: nothing here is
 * read client-side from another system's rows.
 *
 * Two behaviours worth stating, because they look like bugs otherwise:
 *
 * - **A degraded source is reported, not hidden.** If the simulator board
 *   fails to load, the day still renders and a banner says which part is
 *   missing. Rendering an empty calendar silently would tell a student their
 *   day is clear when it is merely unknown.
 * - **Cancelled sessions are shown, struck through.** The failure mode of an
 *   aggregate is finding out at the gate that a session was cancelled.
 */
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import {
  collaborationApi,
  isFeatureDisabled,
  type CalendarDay,
  type CalendarSource,
  type UnifiedEvent,
} from '@/api/collaboration';
import { formatTime, rememberCampusTimezone } from '@/lib/campusTime';
import { useToast } from '@/hooks/useToast';

/** Stable empties — a fresh `[]` per render is a new identity each time. */
const NO_SOURCES: CalendarSource[] = [];
const NO_DAYS: CalendarDay[] = [];

const SOURCE_HINT: Record<string, string> = {
  flight: 'Flights, simulators and ground lessons you are booked on',
  classroom: 'Classrooms booked for your courses',
  live: 'Live sessions, with their join links',
  schedule: 'The timetable your course publishes',
  deadline: 'Term deadlines',
  manual: 'Holidays, exam weeks and other events',
};

function isoDay(offsetDays: number): string {
  const day = new Date();
  day.setDate(day.getDate() + offsetDays);
  return day.toISOString().slice(0, 10);
}

/**
 * A row's time, on the campus wall clock.
 *
 * These are instants, and the timetable says a class is at 10:00 *on the
 * campus*. Formatting on the reader's laptop turned that into 11:00 one zone
 * over — the same defect the course calendar had.
 */
function timeOf(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : formatTime(iso);
}

function rangeLabel(days: number): string {
  const end = isoDay(days - 1);
  return `${isoDay(0)} → ${end}`;
}

function EventRow({ event }: { event: UnifiedEvent }) {
  const cancelled = event.status === 'cancelled';
  return (
    <li className="flex items-start gap-3 border-l-4 py-2 pl-3"
        style={{ borderLeftColor: event.color || '#3b82f6' }}>
      <div className="w-24 shrink-0 text-sm tabular-nums text-neutral-600">
        {event.all_day ? 'All day' : timeOf(event.start)}
      </div>
      <div className="min-w-0 flex-1">
        <p className={`truncate text-sm font-medium ${cancelled ? 'text-neutral-400 line-through' : 'text-neutral-900'}`}>
          {event.title}
        </p>
        <p className="truncate text-xs text-neutral-500">
          <span className="uppercase tracking-wide">{event.kind.replace('_', ' ')}</span>
          {event.location ? ` · ${event.location}` : ''}
          {event.course_code ? ` · ${event.course_code}` : ''}
          {cancelled ? ' · cancelled' : ''}
        </p>
      </div>
      {event.url && !cancelled ? (
        <a href={event.url} target="_blank" rel="noreferrer"
           className="shrink-0 text-xs font-medium text-primary-700 hover:underline">
          Join
        </a>
      ) : null}
    </li>
  );
}

export default function UnifiedCalendar() {
  const { toast } = useToast();
  const [days, setDays] = useState(7);
  const [hiddenSources, setHiddenSources] = useState<string[]>([]);

  const calendarQuery = useQuery({
    queryKey: ['unified-calendar', days],
    queryFn: async () =>
      (await collaborationApi.getUnifiedCalendar({
        from: `${isoDay(0)}T00:00:00+00:00`,
        to: `${isoDay(days)}T00:00:00+00:00`,
      })).data,
  });

  const sourcesQuery = useQuery({
    queryKey: ['calendar-sources'],
    queryFn: async () => (await collaborationApi.getCalendarSources()).data.sources ?? NO_SOURCES,
  });

  const sources = sourcesQuery.data ?? NO_SOURCES;
  const calendar = calendarQuery.data;
  // The payload names the zone its instants are read in; keep it current before
  // any row renders (module-level, as `campusTime` documents).
  rememberCampusTimezone(calendar?.timezone);
  const byDay: CalendarDay[] = calendar?.by_day ?? NO_DAYS;

  const visibleDays = useMemo(
    () =>
      byDay
        .map((day) => ({
          ...day,
          events: day.events.filter((event) => !hiddenSources.includes(event.source)),
        }))
        .filter((day) => day.events.length > 0),
    [byDay, hiddenSources],
  );

  const toggleSource = (key: string) => {
    setHiddenSources((current) =>
      current.includes(key) ? current.filter((s) => s !== key) : [...current, key],
    );
  };

  if (calendarQuery.isError && isFeatureDisabled(calendarQuery.error)) {
    return (
      <div className="p-6">
        <h1 className="text-xl font-semibold text-neutral-900">Schedule</h1>
        <p className="mt-3 text-sm text-neutral-600">
          The unified calendar is not enabled for this institution yet. An institution
          administrator can switch it on under feature flags.
        </p>
      </div>
    );
  }

  const degraded = Object.entries(calendar?.sources_degraded ?? {});

  return (
    <div className="space-y-6 p-6">
      <header className="flex flex-wrap items-baseline justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-neutral-900">My schedule</h1>
          <p className="text-sm text-neutral-600">
            Flights, classrooms, live sessions, your timetable and deadlines in
            one place · {rangeLabel(days)}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {[1, 7, 14, 30].map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setDays(option)}
              aria-pressed={days === option}
              className={`rounded px-2 py-1 text-xs ${days === option
                ? 'bg-primary-700 text-white'
                : 'bg-neutral-100 text-neutral-700 hover:bg-neutral-200'}`}
            >
              {option === 1 ? 'Today' : `${option} days`}
            </button>
          ))}
        </div>
      </header>

      <section aria-label="Calendar sources" className="flex flex-wrap gap-2">
        {sources.map((source) => {
          const off = hiddenSources.includes(source.key);
          return (
            <button
              key={source.key}
              type="button"
              onClick={() => toggleSource(source.key)}
              title={SOURCE_HINT[source.key]}
              aria-pressed={!off}
              className={`flex items-center gap-2 rounded-full border px-3 py-1 text-xs ${
                off
                  ? 'border-neutral-200 bg-white text-neutral-400'
                  : 'border-neutral-300 bg-white text-neutral-800'}`}
            >
              <span className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: off ? '#cbd5e1' : source.color }} />
              {source.label}
              {!source.enabled ? <em className="not-italic text-neutral-400">(off)</em> : null}
            </button>
          );
        })}
      </section>

      {degraded.length > 0 ? (
        <div role="status"
             className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-medium">Part of your schedule could not be loaded:</p>
          <ul className="mt-1 list-inside list-disc text-xs">
            {degraded.map(([source, reason]) => (
              <li key={source}><strong>{source}</strong>: {reason}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {calendarQuery.isLoading ? (
        <p className="text-sm text-neutral-500">Loading your schedule…</p>
      ) : visibleDays.length === 0 ? (
        <p className="text-sm text-neutral-600">
          Nothing scheduled in this window.
        </p>
      ) : (
        <div className="space-y-5">
          {visibleDays.map((day) => (
            <section key={day.date}>
              <h2 className="text-sm font-semibold text-neutral-700">{day.date}</h2>
              <ul className="mt-1 divide-y divide-neutral-100 rounded border border-neutral-200 bg-white">
                {day.events.map((event) => (
                  <EventRow key={event.uid} event={event} />
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}

      <section className="rounded border border-neutral-200 bg-neutral-50 p-4 text-sm">
        <h2 className="font-medium text-neutral-800">Subscribe from another calendar</h2>
        <p className="mt-1 text-neutral-600">
          Your schedule syncs to Apple Calendar, Outlook or Thunderbird as a
          CalDAV collection, or as a plain iCal feed.
        </p>
        <div className="mt-2 flex flex-wrap gap-2">
          <button
            type="button"
            className="rounded bg-white px-3 py-1 text-xs font-medium text-neutral-800 ring-1 ring-neutral-300"
            onClick={() => {
              navigator.clipboard
                ?.writeText(`${window.location.origin}${collaborationApi.icsFeedUrl()}`)
                .then(() => toast('iCal feed URL copied', 'success'))
                .catch(() =>
                  toast('Copy the URL from the address bar instead', 'info'),
                );
            }}
          >
            Copy iCal feed URL
          </button>
          <code className="rounded bg-white px-3 py-1 text-xs text-neutral-700 ring-1 ring-neutral-300">
            {`${window.location.origin}/api/collaboration/caldav/`}
          </code>
        </div>
      </section>
    </div>
  );
}
