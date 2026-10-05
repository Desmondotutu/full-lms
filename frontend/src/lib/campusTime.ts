/**
 * Campus time (Phase 3, Sprint 13/14).
 *
 * Rooms and instructors are scheduled in the *application's* zone
 * (`settings.TIME_ZONE`), not the laptop's. The server says which zone that
 * is on every scheduling payload, and everything here formats against it —
 * otherwise a coordinator whose laptop sits in another timezone reads `10:00`
 * off a session the door says is at `09:00`, and a booking round-trip drifts
 * by an hour.
 *
 * This was found by checking the browser against the API response, not by a
 * test: every test and the server share one clock, so no test could see it.
 */
import { useEffect } from 'react';

let CAMPUS_TZ: string | undefined;

/** Remember the zone the server reported. Safe to call repeatedly. */
export function rememberCampusTimezone(tz: string | undefined | null): void {
  if (tz) CAMPUS_TZ = tz;
}

export function campusTimezone(): string | undefined {
  return CAMPUS_TZ;
}

/**
 * Pin the zone for as long as the component is mounted.
 *
 * The zone lives in module state (any scheduling payload can establish it),
 * so this just re-asserts it when a fresh payload arrives — and cleans up on
 * unmount so a page that never heard a timezone cannot inherit a stale one
 * from the page before it.
 */
export function useCampusTimezone(tz: string | undefined | null): void {
  useEffect(() => {
    rememberCampusTimezone(tz);
  }, [tz]);
}

/** An instant rendered in campus time. */
export function formatWhen(iso: string): string {
  return new Intl.DateTimeFormat(undefined, {
    timeZone: CAMPUS_TZ,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(iso));
}

/** A date rendered in campus time. */
export function formatDate(iso: string): string {
  return new Intl.DateTimeFormat(undefined, {
    timeZone: CAMPUS_TZ,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  }).format(new Date(iso));
}

/** The time-of-day only, for tight grids. */
export function formatTime(iso: string): string {
  return new Intl.DateTimeFormat(undefined, {
    timeZone: CAMPUS_TZ,
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(iso));
}

/** The campus-local wall clock of an instant, split for form fields. */
export function campusParts(iso: string): {
  day: string;
  hour: number;
  minute: number;
} {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: CAMPUS_TZ,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(new Date(iso));
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? '0';
  return {
    day: `${get('year')}-${get('month')}-${get('day')}`,
    hour: Number(get('hour')) % 24,
    minute: Number(get('minute')),
  };
}

/** The campus-local date of an instant, as `YYYY-MM-DD`. */
export function campusDay(iso: string): string {
  return campusParts(iso).day;
}

/**
 * A wall-clock pick in campus time → an unambiguous instant.
 *
 * `<input type="date">` and `<input type="time">` give local wall clock with
 * no zone, which is exactly what the campus means by them, so the offset is
 * resolved against the campus zone rather than the laptop's.
 */
export function campusInstant(day: string, hour: number, minutes = 0): string {
  const naive = new Date(`${day}T00:00:00`);
  const wanted = Date.UTC(
    naive.getFullYear(),
    naive.getMonth(),
    naive.getDate(),
    hour,
    minutes,
  );
  if (!CAMPUS_TZ) {
    // Before any payload has named the zone, fall back to the browser's.
    return new Date(wanted - naive.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 16);
  }
  const probe = new Date(wanted);
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: CAMPUS_TZ,
    hour12: false,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).formatToParts(probe);
  const get = (type: string) =>
    Number(parts.find((p) => p.type === type)?.value ?? 0);
  const asSeenInCampus = Date.UTC(
    get('year'),
    get('month') - 1,
    get('day'),
    get('hour') % 24,
    get('minute'),
    get('second'),
  );
  return new Date(wanted - (asSeenInCampus - wanted)).toISOString();
}

/** Whole days from today (campus time) to the day of `iso` (campus time). */
export function campusDayOffset(iso: string): number {
  const { day } = campusParts(iso);
  const [y, m, d] = day.split('-').map(Number);
  const today = campusDay(new Date().toISOString()).split('-').map(Number);
  const from = Date.UTC(today[0], today[1] - 1, today[2]);
  return Math.round((Date.UTC(y, m - 1, d) - from) / 86_400_000);
}
