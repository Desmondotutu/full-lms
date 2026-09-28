/**
 * Calendar Events API client.
 * Backend: CalendarEventViewSet at /api/calendar-events/
 */
import client from './client';
import { unpackList } from './pagination';

export interface CalendarEvent {
  id: number;
  title: string;
  description: string;
  event_type: 'holiday' | 'exam' | 'deadline' | 'meeting' | 'workshop' | 'other';
  color: string;
  start_datetime: string;
  end_datetime: string;
  all_day: boolean;
  is_recurring: boolean;
  recurrence_rule: string;
  tenant_wide: boolean;
  course_offering_id: number | null;
  course_offering_label: string | null;
  target_role: string;
  created_by: number | null;
  created_at: string;
}

export const calendarApi = {
  list(params?: Record<string, string>) {
    return client.get<CalendarEvent[]>('/calendar-events/', { params }).then(res => unpackList(res.data));
  },

  get(id: number) {
    return client.get<CalendarEvent>(`/calendar-events/${id}/`);
  },

  create(data: Partial<CalendarEvent>) {
    return client.post<CalendarEvent>('/calendar-events/', data);
  },

  update(id: number, data: Partial<CalendarEvent>) {
    return client.put<CalendarEvent>(`/calendar-events/${id}/`, data);
  },

  delete(id: number) {
    return client.delete(`/calendar-events/${id}/`);
  },

  icalFeed(params?: Record<string, string>) {
    return client.get<string>('/calendar-events/ical_feed/', { params });
  },

  icalExport(eventId: number) {
    return client.get(`/calendar-events/${eventId}/ical/`);
  },
};
