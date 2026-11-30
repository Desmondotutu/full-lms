import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';

import { courseCalendarApi, type CourseCalendarEvent } from '@/api/courseTabs';
import {
  campusInstant,
  campusParts,
  rememberCampusTimezone,
} from '@/lib/campusTime';
import { useToast } from '@/hooks/useToast';

/**
 * The Calendar tab: one course's month.
 *
 * The endpoint behind this assembles the course's published timetable, the
 * sessions it actually ran, its live sessions, its room bookings, its term
 * deadlines and the events authored against it. The tab's job is to make that
 * legible without pretending the sources are the same thing: each source keeps
 * its own colour and can be switched off, because "the timetable says Monday
 * 09:00 and the booking says Monday 10:00" is information, not noise.
 *
 * Two behaviours worth stating because they look like bugs otherwise:
 *
 * - **A degraded source is named, not hidden.** If one adapter fails the day
 *   still renders and a banner says which part is missing. An empty day must
 *   never mean "unknown".
 * - **The grid is built from the month, not from the events.** Days with
 *   nothing on them are still cells, so an empty week reads as an empty week.
 */

const DAY_MS = 86_400_000;

function startOfMonth(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), 1);
}

/** The Monday on or before the given day — the grid starts on a Monday. */
function gridStart(month: Date): Date {
  const first = startOfMonth(month);
  const weekday = (first.getDay() + 6) % 7; // 0 = Monday
  return new Date(first.getFullYear(), first.getMonth(), first.getDate() - weekday);
}

function isoDay(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

function isoMonth(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`;
}

/** `?month=YYYY-MM` → the first of that month; anything else is this month. */
function monthFromParam(raw: string | null): Date {
  const match = raw ? /^(\d{4})-(\d{2})$/.exec(raw) : null;
  if (!match) return startOfMonth(new Date());
  const month = Number(match[2]);
  if (month < 1 || month > 12) return startOfMonth(new Date());
  return new Date(Number(match[1]), month - 1, 1);
}

/**
 * `?day=YYYY-MM-DD` → that day, or `null` for anything unreadable.
 *
 * A pasted or hand-edited link is not trustworthy input: `2026-02-31` is not a
 * date, and formatting an invalid one throws (the heading is built from it), so
 * an unreadable day is treated as "none picked" rather than rendered.
 */
function dayFromParam(raw: string | null): string | null {
  const match = raw ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw) : null;
  if (!match) return null;
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const date = new Date(year, month - 1, day);
  // `Date` rolls 2026-02-31 into March, so the round-trip is the real check.
  if (
    date.getFullYear() !== year ||
    date.getMonth() !== month - 1 ||
    date.getDate() !== day
  ) {
    return null;
  }
  return isoDay(date);
}

/** `?section=<id>` → a positive integer id, or `null`. */
function sectionFromParam(raw: string | null): number | null {
  if (!raw || !/^\d+$/.test(raw)) return null;
  const id = Number(raw);
  return id > 0 ? id : null;
}

const EVENT_TYPE_CHOICES = [
  'exam', 'deadline', 'class_session', 'registration', 'holiday', 'announcement', 'other',
] as const;

/** Roles that mean "I attend this section" rather than "I staff it". */
const LEARNER_VIEWER_ROLES = new Set(['student', 'guest']);

/**
 * The section this viewer belongs to.
 *
 * The offerings list is every section of the course, in whatever order the
 * API returns them, so opening `offerings[0]` showed a student or a TA
 * another section's timetable. `viewer_role` (the offerings list computes it
 * per section) says which one is theirs; a teaching role wins over an
 * enrolment, because someone who both teaches and takes a section needs the
 * one they teach.
 */
function ownSectionFor(
  offerings: { id: number; viewer_role?: string }[],
  fallbackId: number,
): number {
  const staffRow = offerings.find(
    (row) => row.viewer_role && !LEARNER_VIEWER_ROLES.has(row.viewer_role),
  );
  const learnerRow = offerings.find((row) => row.viewer_role);
  return (staffRow ?? learnerRow)?.id ?? fallbackId;
}

/**
 * The form works in *campus* wall time — the zone the payload names as
 * `timezone` and `campusTime` holds. A course is taught at 10:00 where the
 * campus is, so the grid and the form must both read `10:00` off that clock.
 * They used to read UTC while the grid formatted on the reader's laptop, which
 * is the same class appearing at two different hours.
 */
function clockTime(iso: string): string {
  const { hour, minute } = campusParts(iso);
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
}

/**
 * An end time the form can submit. An all-day (or zero-length) event has no
 * usable wall-clock end — 00:00 would be "before" a 00:00 start and the form
 * would refuse to save — so it is offered as one hour later, which the author
 * can change.
 */
function wallEnd(event: CourseCalendarEvent): string {
  const end = clockTime(event.end);
  const start = clockTime(event.start);
  if (end && end > start) return end;
  const [hours, minutes] = start.split(':').map(Number);
  return `${String((hours + 1) % 24).padStart(2, '0')}:${String(minutes || 0).padStart(2, '0')}`;
}

/** A `"HH:MM"` pick → the hour and minute a wall clock is built from. */
function pick(value: string): [number, number] {
  const [hours, minutes] = value.split(':').map(Number);
  return [hours || 0, minutes || 0];
}

interface EventFormValues {
  title: string;
  date: string;
  start: string;
  end: string;
  event_type: string;
  description: string;
}

export function CourseCalendarTab({
  offeringId,
  offerings = [],
  canView = true,
}: {
  offeringId: number;
  /**
   * The course's other sections. A calendar belongs to one offering — its
   * timetable, its sessions — so a multi-section course picks one rather than
   * rendering every section's events in one grid, where a student could not
   * tell which class a row belonged to.
   */
  offerings?: { id: number; section: string; term_name?: string; viewer_role?: string }[];
  /** False for a role the spec keeps out of the calendar (unused today). */
  canView?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const locale = i18n.language || 'en';

  /**
   * Month, day, section and hidden sources live in the URL, like `?tab=`.
   * A refresh — or a link pasted into a chat — must reopen the month being
   * discussed, not drop everyone back on today.
   */
  const [searchParams, setSearchParams] = useSearchParams();
  const update = (patch: Record<string, string | null>) => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const [key, value] of Object.entries(patch)) {
          if (value) next.set(key, value);
          else next.delete(key);
        }
        return next;
      },
      { replace: true },
    );
  };

  // `null` means "nothing picked yet": the tab opens the viewer's own section
  // (ownSectionFor) rather than the first row of the course's list.
  const chosenSectionId = sectionFromParam(searchParams.get('section'));
  const activeOfferingId =
    chosenSectionId != null && offerings.some((row) => row.id === chosenSectionId)
      ? chosenSectionId
      : ownSectionFor(offerings, offeringId);
  const month = useMemo(() => monthFromParam(searchParams.get('month')), [searchParams]);
  const selectedDay = useMemo(() => dayFromParam(searchParams.get('day')), [searchParams]);
  const hiddenSources = useMemo(
    () => (searchParams.get('hidden') ?? '').split(',').filter(Boolean),
    [searchParams],
  );
  const [showAdd, setShowAdd] = useState(false);
  // Editing/deleting only ever applies to authored events: the endpoint marks
  // a row `editable` when it belongs to this offering and the caller staffs
  // it, so timetable and deadline rows never offer these controls.
  const [editingEvent, setEditingEvent] = useState<CourseCalendarEvent | null>(null);
  const [deletingEvent, setDeletingEvent] = useState<CourseCalendarEvent | null>(null);

  const from = gridStart(month);
  const to = new Date(from.getTime() + 42 * DAY_MS);

  const calendarQuery = useQuery({
    queryKey: ['course-calendar', activeOfferingId, isoDay(from), isoDay(to)],
    queryFn: async () =>
      (await courseCalendarApi.get(activeOfferingId, {
        from: `${isoDay(from)}T00:00:00+00:00`,
        to: `${isoDay(to)}T00:00:00+00:00`,
      })).data,
    // `activeOfferingId` is 0 until the course's offerings arrive (the parent
    // passes 0 as its fallback), and asking the server about offering 0 is a
    // 404 on every first paint.
    enabled: canView && activeOfferingId > 0,
  });

  const payload = calendarQuery.data;
  /**
   * Authoring controls come from the active section's payload, not from a
   * course-level prop: the endpoint answers `can_edit` for the section it was
   * asked about, so switching to a section this person does not staff takes
   * the controls away with it.
   */
  const canEdit = payload?.can_edit === true;

  /**
   * The zone the timetable is authored in — the campus, as the payload names
   * it. Instants are formatted *there*, not on the reader's laptop: that
   * mismatch is exactly what turned a 10:00 class into 11:00.
   */
  const timeZone = payload?.timezone ?? 'UTC';
  // `campusParts`/`campusInstant` resolve wall clock against the module-level
  // campus zone; keeping it current while rendering is what makes the edit form
  // read and write the same clock the grid displays.
  rememberCampusTimezone(payload?.timezone);

  const dayFormatter = useMemo(
    () => new Intl.DateTimeFormat(locale, { year: 'numeric', month: 'long' }),
    [locale],
  );
  const dateFormatter = useMemo(
    () => new Intl.DateTimeFormat(locale, {
      day: 'numeric',
      month: 'short',
      weekday: 'short',
      timeZone,
    }),
    [locale, timeZone],
  );
  const timeFormatter = useMemo(
    () => new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit', timeZone }),
    [locale, timeZone],
  );
  // Weekday headers label the grid's own columns, which are plain browser-local
  // dates — so they are computed locally. (The previous UTC-anchored date read
  // Sunday as the first column west of Greenwich.)
  const weekdayNames = useMemo(() => {
    const formatter = new Intl.DateTimeFormat(locale, { weekday: 'short' });
    return Array.from({ length: 7 }, (_, index) =>
      // 2024-01-01 was a Monday.
      formatter.format(new Date(2024, 0, 1 + index)),
    );
  }, [locale]);

  const sourceLabels: Record<string, string> = {
    attendance: t('courseCalendar.sourceAttendance'),
    schedule: t('courseCalendar.sourceSchedule'),
    classroom: t('courseCalendar.sourceClassroom'),
    live: t('courseCalendar.sourceLive'),
    deadline: t('courseCalendar.sourceDeadline'),
    manual: t('courseCalendar.sourceManual'),
  };

  const byDay = useMemo(() => {
    const map = new Map<string, CourseCalendarEvent[]>();
    for (const day of payload?.by_day ?? []) {
      const visible = day.events.filter((event) => !hiddenSources.includes(event.source));
      if (visible.length) map.set(day.date, visible);
    }
    return map;
  }, [payload, hiddenSources]);

  /**
   * One chip per source the server *queried*, not per source that happened to
   * return a row.
   *
   * Building this from the events hid a source with nothing on it: a course
   * with no live sessions simply lost its chip, which reads exactly like a
   * source that failed to load. `sources_queried` is the list of adapters that
   * actually ran, so a zero count here means "nothing scheduled", and the
   * greyed-out chip says so. A *degraded* source is deliberately absent from
   * that list — it is named in the warning banner instead.
   */
  const sourceRows = useMemo(() => {
    const counts = new Map<string, number>();
    for (const event of payload?.events ?? []) {
      counts.set(event.source, (counts.get(event.source) ?? 0) + 1);
    }
    return (payload?.sources_queried ?? []).map((source) => ({
      source,
      count: counts.get(source) ?? 0,
      color:
        (payload?.events ?? []).find((event) => event.source === source)?.color ?? '#94a3b8',
    }));
  }, [payload]);

  const cells = useMemo(() => {
    return Array.from({ length: 42 }, (_, index) => {
      const date = new Date(from.getTime() + index * DAY_MS);
      const key = isoDay(date);
      return {
        key,
        date,
        inMonth: date.getMonth() === month.getMonth(),
        events: byDay.get(key) ?? [],
      };
    });
  }, [from, month, byDay]);

  const todayKey = isoDay(new Date());
  const selectedEvents = selectedDay ? byDay.get(selectedDay) ?? [] : [];

  const addEvent = useMutation({
    mutationFn: (data: EventFormValues) =>
      courseCalendarApi.createEvent({
        course_offering: activeOfferingId,
        title: data.title,
        description: data.description,
        event_type: data.event_type,
        start_datetime: campusInstant(data.date, ...pick(data.start)),
        end_datetime: campusInstant(data.date, ...pick(data.end)),
      }),
    onSuccess: () => {
      setShowAdd(false);
      queryClient.invalidateQueries({ queryKey: ['course-calendar', activeOfferingId] });
      toast(t('courseCalendar.eventSaved'), 'success');
    },
    onError: () => toast(t('courseCalendar.eventSaveFailed'), 'error'),
  });

  const updateEvent = useMutation({
    mutationFn: ({ id, values }: { id: number; values: EventFormValues }) =>
      courseCalendarApi.updateEvent(id, {
        title: values.title,
        description: values.description,
        event_type: values.event_type,
        start_datetime: campusInstant(values.date, ...pick(values.start)),
        end_datetime: campusInstant(values.date, ...pick(values.end)),
      }),
    onSuccess: () => {
      setEditingEvent(null);
      queryClient.invalidateQueries({ queryKey: ['course-calendar', activeOfferingId] });
      toast(t('courseCalendar.eventUpdated'), 'success');
    },
    onError: () => toast(t('courseCalendar.eventUpdateFailed'), 'error'),
  });

  const deleteEvent = useMutation({
    mutationFn: (id: number) => courseCalendarApi.deleteEvent(id),
    onSuccess: () => {
      setDeletingEvent(null);
      queryClient.invalidateQueries({ queryKey: ['course-calendar', activeOfferingId] });
      toast(t('courseCalendar.eventDeleted'), 'success');
    },
    onError: () => toast(t('courseCalendar.eventDeleteFailed'), 'error'),
  });

  /**
   * Paging months also drops the selected day: it belongs to the month being
   * left, so keeping it would point the panel at a day the grid no longer
   * shows — and whose events were never loaded.
   */
  const showMonth = (next: Date) => update({ month: isoMonth(next), day: null });

  const toggleSource = (source: string) => {
    const next = hiddenSources.includes(source)
      ? hiddenSources.filter((entry) => entry !== source)
      : [...hiddenSources, source];
    update({ hidden: next.length ? next.join(',') : null });
  };

  const degraded = Object.entries(payload?.sources_degraded ?? {});

  if (!canView) return null;

  return (
    <section aria-label={t('courseCalendar.title')} className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => showMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}
            aria-label={t('courseCalendar.previousMonth')}
            className="h-8 w-8 rounded border border-neutral-300 bg-white text-neutral-700 hover:bg-neutral-50"
          >
            ‹
          </button>
          <h3 className="min-w-[10rem] text-sm font-semibold text-neutral-800">
            {dayFormatter.format(month)}
          </h3>
          <button
            type="button"
            onClick={() => showMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}
            aria-label={t('courseCalendar.nextMonth')}
            className="h-8 w-8 rounded border border-neutral-300 bg-white text-neutral-700 hover:bg-neutral-50"
          >
            ›
          </button>
          <button
            type="button"
            onClick={() => update({ month: null, day: null })}
            className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-50"
          >
            {t('courseCalendar.today')}
          </button>
        </div>

        <div className="flex items-center gap-2">
          {offerings.length > 1 ? (
            <label className="text-xs text-neutral-600">
              {t('courseCalendar.section')}
              <select
                value={activeOfferingId}
                onChange={(event) => update({ section: event.target.value })}
                className="ml-1 rounded border border-neutral-300 px-2 py-1 text-xs"
              >
                {offerings.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.section}
                    {row.term_name ? ` · ${row.term_name}` : ''}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {payload ? (
            <span className="text-xs text-neutral-500">
              {t('courseCalendar.eventCount', { count: payload.events.length })}
            </span>
          ) : null}
          {canEdit ? (
            <button
              type="button"
              onClick={() => setShowAdd(true)}
              className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800"
            >
              {t('courseCalendar.addEvent')}
            </button>
          ) : null}
        </div>
      </header>

      {sourceRows.length > 0 ? (
        <div className="flex flex-wrap gap-2" aria-label={t('courseCalendar.sourcesLabel')}>
          {sourceRows.map(({ source, count, color }) => {
            const off = hiddenSources.includes(source);
            const empty = count === 0;
            const muted = off || empty;
            return (
              <button
                key={source}
                type="button"
                onClick={() => toggleSource(source)}
                // Nothing to switch off, so the zero chip is inert — but it
                // stays legible, because "this source ran and found nothing"
                // is the fact the row exists to show.
                disabled={empty}
                aria-pressed={!muted}
                className={`flex items-center gap-2 rounded-full border px-3 py-1 text-xs ${
                  muted
                    ? 'border-neutral-200 bg-white text-neutral-400'
                    : 'border-neutral-300 bg-white text-neutral-800'
                }`}
              >
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: muted ? '#cbd5e1' : color }}
                />
                {sourceLabels[source] ?? source}
                <span className="tabular-nums text-[11px]">{count}</span>
              </button>
            );
          })}
        </div>
      ) : null}

      {degraded.length > 0 ? (
        <div
          role="status"
          className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900"
        >
          <p className="font-medium">{t('courseCalendar.degradedTitle')}</p>
          <ul className="mt-1 list-inside list-disc text-xs">
            {degraded.map(([source, reason]) => (
              <li key={source}>
                <strong>{sourceLabels[source] ?? source}</strong>: {reason}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {payload?.feed_url ? (
        <details className="rounded border border-neutral-200 bg-white p-3 text-xs text-neutral-600">
          <summary className="cursor-pointer text-sm font-medium text-neutral-800">
            {t('courseCalendar.subscribe')}
          </summary>
          <p className="mt-2 text-neutral-500">{t('courseCalendar.subscribeHint')}</p>
          <div className="mt-2 flex gap-2">
            <input
              readOnly
              value={payload.feed_url}
              onFocus={(event) => event.currentTarget.select()}
              aria-label={t('courseCalendar.subscribe')}
              className="w-full rounded border border-neutral-300 px-2 py-1 text-xs"
            />
            <button
              type="button"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(payload.feed_url);
                  toast(t('courseCalendar.copied'), 'success');
                } catch {
                  // Clipboard access is the browser's call, not a failure worth
                  // a toast: the field is selected above so it can be copied by
                  // hand.
                }
              }}
              className="shrink-0 rounded border border-neutral-300 bg-white px-2 py-1 font-medium text-neutral-700 hover:bg-neutral-100"
            >
              {t('courseCalendar.copyLink')}
            </button>
          </div>
        </details>
      ) : null}

      {calendarQuery.isLoading ? (
        <p className="text-sm text-neutral-500">{t('courseCalendar.loading')}</p>
      ) : calendarQuery.isError ? (
        <p className="text-sm text-danger-700">{t('common.error')}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left">
            <caption className="sr-only">{t('courseCalendar.monthCaption')}</caption>
            <thead>
              <tr>
                {weekdayNames.map((name) => (
                  <th
                    key={name}
                    scope="col"
                    className="border border-neutral-200 bg-neutral-50 px-2 py-1 text-xs font-medium text-neutral-600"
                  >
                    {name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Array.from({ length: 6 }, (_, week) => (
                <tr key={week}>
                  {cells.slice(week * 7, week * 7 + 7).map((cell) => {
                    const isToday = cell.key === todayKey;
                    return (
                      <td
                        key={cell.key}
                        className={`h-24 w-[14%] border border-neutral-200 align-top ${
                          cell.inMonth ? 'bg-white' : 'bg-neutral-50'
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => update({ day: cell.key })}
                          className="flex h-full w-full flex-col gap-1 p-1 text-left hover:bg-primary-50"
                          aria-current={isToday ? 'date' : undefined}
                        >
                          <span
                            className={`text-xs ${
                              isToday
                                ? 'inline-flex h-5 w-5 items-center justify-center rounded-full bg-primary-700 font-semibold text-white'
                                : cell.inMonth
                                  ? 'text-neutral-700'
                                  : 'text-neutral-400'
                            }`}
                          >
                            {cell.date.getDate()}
                          </span>
                          {cell.events.slice(0, 2).map((event) => (
                            <span
                              key={event.uid}
                              className="block truncate rounded px-1 text-[11px] text-white"
                              style={{ backgroundColor: event.color || '#64748b' }}
                              title={`${event.title} · ${sourceLabels[event.source] ?? event.source}`}
                            >
                              {event.all_day ? '' : `${timeFormatter.format(new Date(event.start))} `}
                              {event.title}
                            </span>
                          ))}
                          {cell.events.length > 2 ? (
                            <span className="text-[11px] text-neutral-500">
                              {t('courseCalendar.moreEvents', { count: cell.events.length - 2 })}
                            </span>
                          ) : null}
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <section className="rounded border border-neutral-200 bg-white p-3">
        <h4 className="text-sm font-semibold text-neutral-800">
          {selectedDay
            ? dateFormatter.format(new Date(campusInstant(selectedDay, 12)))
            : t('courseCalendar.pickADay')}
        </h4>
        {!selectedDay ? (
          <p className="mt-1 text-xs text-neutral-500">{t('courseCalendar.pickADayHint')}</p>
        ) : selectedEvents.length === 0 ? (
          <p className="mt-1 text-xs text-neutral-500">{t('courseCalendar.nothingOnDay')}</p>
        ) : (
          <ul className="mt-2 divide-y divide-neutral-100">
            {selectedEvents.map((event) => (
              <li key={event.uid} className="flex items-start gap-3 py-2">
                <span
                  className="mt-1 h-3 w-3 shrink-0 rounded-full"
                  style={{ backgroundColor: event.color || '#64748b' }}
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-neutral-900">{event.title}</p>
                  <p className="text-xs text-neutral-500">
                    {event.all_day
                      ? t('courseCalendar.allDay')
                      : `${timeFormatter.format(new Date(event.start))} – ${timeFormatter.format(new Date(event.end))}`}
                    {` · ${sourceLabels[event.source] ?? event.source}`}
                    {event.location ? ` · ${event.location}` : ''}
                    {event.status === 'cancelled' ? ` · ${t('statuses.cancelled')}` : ''}
                  </p>
                  {event.description ? (
                    <p className="mt-1 text-xs text-neutral-600">{event.description}</p>
                  ) : null}
                </div>
                {event.url ? (
                  <a
                    href={event.url}
                    target="_blank"
                    rel="noreferrer"
                    className="shrink-0 text-xs font-medium text-primary-700 hover:underline"
                  >
                    {t('courseCalendar.join')}
                  </a>
                ) : null}
                {canEdit && event.editable && event.id ? (
                  <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
                    {deletingEvent?.id === event.id ? (
                      <>
                        <span className="text-xs text-neutral-600">
                          {t('courseCalendar.deleteConfirm')}
                        </span>
                        <button
                          type="button"
                          onClick={() => event.id && deleteEvent.mutate(event.id)}
                          disabled={deleteEvent.isPending}
                          className="rounded bg-danger-600 px-2 py-1 text-xs font-medium text-white hover:bg-danger-700 disabled:opacity-50"
                        >
                          {t('courseCalendar.delete')}
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeletingEvent(null)}
                          className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs text-neutral-700 hover:bg-neutral-100"
                        >
                          {t('common.cancel')}
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setDeletingEvent(null);
                            setEditingEvent(event);
                          }}
                          className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs font-medium text-neutral-700 hover:bg-neutral-100"
                        >
                          {t('courseCalendar.edit')}
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeletingEvent(event)}
                          className="rounded border border-neutral-300 bg-white px-2 py-1 text-xs font-medium text-danger-700 hover:bg-danger-50"
                        >
                          {t('courseCalendar.delete')}
                        </button>
                      </>
                    )}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      {showAdd && canEdit ? (
        <EventForm
          heading={t('courseCalendar.addEvent')}
          defaultDate={selectedDay ?? isoDay(new Date())}
          pending={addEvent.isPending}
          onCancel={() => setShowAdd(false)}
          onSubmit={(values) => addEvent.mutate(values)}
        />
      ) : null}

      {editingEvent && editingEvent.id ? (
        <EventForm
          key={editingEvent.id}
          heading={t('courseCalendar.editEvent')}
          defaultDate={selectedDay ?? isoDay(new Date())}
          initial={{
            title: editingEvent.title,
            date: campusParts(editingEvent.start).day,
            start: clockTime(editingEvent.start),
            end: wallEnd(editingEvent),
            event_type: editingEvent.kind || 'other',
            description: editingEvent.description,
          }}
          pending={updateEvent.isPending}
          onCancel={() => setEditingEvent(null)}
          onSubmit={(values) => updateEvent.mutate({ id: editingEvent.id!, values })}
        />
      ) : null}
    </section>
  );
}

function EventForm({
  heading,
  defaultDate,
  initial,
  pending,
  onCancel,
  onSubmit,
}: {
  heading: string;
  defaultDate: string;
  initial?: EventFormValues;
  pending: boolean;
  onCancel: () => void;
  onSubmit: (values: EventFormValues) => void;
}) {
  const { t } = useTranslation();
  const [title, setTitle] = useState(initial?.title ?? '');
  const [date, setDate] = useState(initial?.date || defaultDate);
  const [start, setStart] = useState(initial?.start || '09:00');
  const [end, setEnd] = useState(initial?.end || '10:00');
  const [eventType, setEventType] = useState<string>(initial?.event_type || 'class_session');
  const [description, setDescription] = useState(initial?.description ?? '');

  const typeLabels: Record<string, string> = {
    exam: t('courseCalendar.typeExam'),
    deadline: t('courseCalendar.typeDeadline'),
    class_session: t('courseCalendar.typeClass'),
    registration: t('courseCalendar.typeRegistration'),
    holiday: t('courseCalendar.typeHoliday'),
    announcement: t('courseCalendar.typeAnnouncement'),
    other: t('courseCalendar.typeOther'),
  };

  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!title.trim() || end <= start) return;
        onSubmit({ title: title.trim(), date, start, end, event_type: eventType, description });
      }}
    >
      <h4 className="text-sm font-semibold text-neutral-800">{heading}</h4>
      <div className="grid gap-2 sm:grid-cols-4">
        <label className="sm:col-span-2 text-xs text-neutral-600">
          {t('courseCalendar.formTitle')}
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            required
            maxLength={200}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600">
          {t('courseCalendar.formDate')}
          <input
            type="date"
            value={date}
            onChange={(event) => setDate(event.target.value)}
            required
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600">
          {t('courseCalendar.formType')}
          <select
            value={eventType}
            onChange={(event) => setEventType(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          >
            {EVENT_TYPE_CHOICES.map((choice) => (
              <option key={choice} value={choice}>
                {typeLabels[choice] ?? choice}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-neutral-600">
          {t('courseCalendar.formStart')}
          <input
            type="time"
            value={start}
            onChange={(event) => setStart(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="text-xs text-neutral-600">
          {t('courseCalendar.formEnd')}
          <input
            type="time"
            value={end}
            onChange={(event) => setEnd(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
        <label className="sm:col-span-2 text-xs text-neutral-600">
          {t('courseCalendar.formDescription')}
          <input
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
          />
        </label>
      </div>
      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={pending || !title.trim() || end <= start}
          className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50"
        >
          {pending ? t('common.saving') : t('common.save')}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100"
        >
          {t('common.cancel')}
        </button>
      </div>
    </form>
  );
}
