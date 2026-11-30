/**
 * The course view's tab APIs: calendar, analytics and achievements.
 *
 * One module because these three are read by one screen and share a scope — an
 * offering, not a course id and not a tenant. The endpoints behind them are
 * composite (each assembles several subsystems server-side), which is why the
 * tab components call one endpoint each rather than fanning out.
 */
import client from './client';

// ── Calendar ────────────────────────────────────────────────────────────────

export interface CourseCalendarEvent {
  /** The CalendarEvent row's id; null for events that come from other sources
   *  (timetable, live sessions, deadlines), which have nothing to edit here. */
  id: number | null;
  uid: string;
  source: string;
  kind: string;
  title: string;
  start: string;
  end: string;
  all_day: boolean;
  location: string;
  description: string;
  url: string;
  status: string;
  color: string;
  course_offering_id: number | null;
  course_code: string;
  editable: boolean;
  meta: Record<string, unknown>;
}

export interface CourseCalendarDay {
  date: string;
  events: CourseCalendarEvent[];
}

export interface CourseCalendarPayload {
  offering: {
    id: number;
    course_id: number;
    code: string;
    title: string;
    section: string;
    term_name: string;
  };
  window: { start: string; end: string };
  /** The zone `start`/`end` are read in — the campus wall clock, not the
   *  browser's. Formatting instants in the viewer's own zone is what made a
   *  10:00 class read as 11:00. */
  timezone: string;
  events: CourseCalendarEvent[];
  by_day: CourseCalendarDay[];
  sources_queried: string[];
  sources_degraded: Record<string, string>;
  complete: boolean;
  can_edit: boolean;
  /** Token-carrying `.ics` URL for an external calendar app — the same rows as
   *  `events`, so a subscriber cannot disagree with the tab. */
  feed_url: string;
}

/** The sources a course calendar can show, in the order the API returns them. */
export const COURSE_CALENDAR_SOURCES = [
  'attendance',
  'schedule',
  'classroom',
  'live',
  'deadline',
  'manual',
] as const;

export const courseCalendarApi = {
  get(offeringId: number, params: { from: string; to: string; sources?: string }) {
    return client.get<CourseCalendarPayload>(`/offerings/${offeringId}/calendar/`, { params });
  },
  /** Authoring goes through the calendar-events endpoint the event belongs to. */
  createEvent(data: CalendarEventInput) {
    return client.post('/calendar-events/', data);
  },
  updateEvent(id: number, data: Partial<CalendarEventInput>) {
    return client.patch(`/calendar-events/${id}/`, data);
  },
  deleteEvent(id: number) {
    return client.delete(`/calendar-events/${id}/`);
  },
};

export interface CalendarEventInput {
  course_offering: number;
  title: string;
  description?: string;
  event_type: string;
  start_datetime: string;
  end_datetime: string;
  all_day?: boolean;
}

// ── Analytics ───────────────────────────────────────────────────────────────

export interface ComponentAnalytics {
  id: number;
  name: string;
  weight: number;
  max_score: number;
  graded: number;
  missing: number;
  average_percent: number | null;
}

export interface CourseAnalyticsPayload {
  offering: {
    id: number;
    course_id: number;
    code: string;
    title: string;
    section: string;
    term_name: string;
  };
  generated_at: string;
  roster: {
    active: number;
    completed: number;
    withdrawn: number;
    other: number;
    total: number;
  };
  attendance: {
    meetings: number;
    has_sessions: boolean;
    average_rate: number | null;
    perfect: number;
    at_or_above: number;
    below: number;
    marks: { present: number; late: number; absent: number; excused: number; unmarked: number };
    marks_recorded: number;
  };
  grades: {
    components: number;
    weight_total: number;
    by_component: ComponentAnalytics[];
    records: number;
    published: number;
    average_percent: number | null;
    letter_distribution: { letter: string; count: number }[];
    graded_entries: number;
    missing_entries: number;
  };
  content: {
    modules: number;
    items: number;
    active_enrollments: number;
    completed_rows: number;
    started_rows: number;
    possible_rows: number;
    completion_rate: number | null;
    least_completed: { content_item_id: number; title: string; completion_rate: number | null }[];
  };
  activity: { weeks: { week: string; completions: number; submissions: number }[] };
}

export const courseAnalyticsApi = {
  get(offeringId: number) {
    return client.get<CourseAnalyticsPayload>(`/offerings/${offeringId}/analytics/`);
  },
};

// ── Achievements ────────────────────────────────────────────────────────────

export interface Achievement {
  id: number;
  offering: number;
  code: string;
  name: string;
  description: string;
  criterion: string;
  criterion_label: string;
  threshold: number | null;
  points: number;
  icon: string;
  is_active: boolean;
  award_count?: number;
  held?: boolean;
  awarded_at?: string | null;
  progress?: {
    value: number | boolean | null;
    target: number | boolean | null;
    met: boolean;
    figure: string;
  };
}

export interface AchievementAward {
  id: number;
  achievement: number;
  achievement_code: string;
  achievement_name: string;
  icon: string;
  points: number;
  student_id: number;
  student_name: string;
  awarded_at: string;
  awarded_by: number | null;
  awarded_by_name: string | null;
  is_automatic: boolean;
  evidence: Record<string, unknown>;
  revoked_at: string | null;
  revoked_reason: string;
}

export interface AchievementDraft {
  name: string;
  code?: string;
  description?: string;
  criterion: string;
  threshold?: number | null;
  points?: number;
  icon?: string;
  is_active?: boolean;
}

export const achievementsApi = {
  catalogue(offeringId: number, includeInactive = false) {
    return client.get<{ offering_id: number; can_manage: boolean; results: Achievement[] }>(
      '/achievements/',
      { params: { offering_id: String(offeringId), ...(includeInactive ? { include_inactive: '1' } : {}) } },
    );
  },
  create(offeringId: number, data: AchievementDraft) {
    return client.post<Achievement>('/achievements/', { offering_id: offeringId, ...data });
  },
  update(id: number, data: Partial<AchievementDraft>) {
    return client.patch<Achievement>(`/achievements/${id}/`, data);
  },
  remove(id: number) {
    return client.delete(`/achievements/${id}/`);
  },
  awards(offeringId: number, params?: { student_id?: string; include_revoked?: string }) {
    return client.get<{ offering_id: number; scope: string; results: AchievementAward[] }>(
      '/achievements/awards/',
      { params: { offering_id: String(offeringId), ...params } },
    );
  },
  mine(offeringId: number) {
    return client.get<{
      offering_id: number;
      enrolled: boolean;
      held: Achievement[];
      in_progress: Achievement[];
    }>('/achievements/mine/', { params: { offering_id: String(offeringId) } });
  },
  evaluate(offeringId: number) {
    return client.post<{
      offering_id: number;
      checked: number;
      learners: number;
      granted: number;
      revoked: number;
      restored: number;
    }>('/achievements/evaluate/', { offering_id: offeringId });
  },
};
