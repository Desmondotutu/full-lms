/**
 * Collaboration API (Phase 4, Sprint 19).
 *
 * Two things the UI has to distinguish and therefore the types carry:
 *
 * - **403 `{code: "feature_disabled", feature}`** — the capability is switched
 *   off for this institution. That is not an error to retry or a permissions
 *   problem to report; the page should not exist. Handled by the pages.
 * - **409** on a locked conversation, versus **400** on a malformed body. A
 *   locked thread means "this one is closed"; a 400 means "fix the form".
 */
import apiClient from './client';

export type ConversationKind = 'discussion' | 'journal' | 'blog' | 'wiki';
export type NotificationChannel = 'in_app' | 'email' | 'push' | 'sms';

export interface UnifiedEvent {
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

export interface CalendarDay {
  date: string;
  events: UnifiedEvent[];
}

export interface UnifiedCalendar {
  events: UnifiedEvent[];
  by_day: CalendarDay[];
  window: { start: string; end: string };
  /** The zone `start`/`end` are read in — the campus wall clock, not the
   *  browser's. */
  timezone: string;
  sources_queried: string[];
  sources_degraded: Record<string, string>;
  subscriptions: Record<string, string>;
  complete: boolean;
}

export interface CalendarSource {
  key: string;
  label: string;
  default_color: string;
  enabled: boolean;
  color: string;
}

/** One student's grade in a graded discussion/journal (P1). A student
 *  only ever receives their own row — group-journal members included. */
export interface ConversationGrade {
  id: number;
  student: number;
  /** Decimal string; null = feedback only / grade cleared. */
  score: string | null;
  feedback: string;
  graded_by: number | null;
  graded_by_name: string | null;
  graded_at: string | null;
  score_entry: number | null;
}

/** One row of the instructor grading list (staff payload only). */
export interface GradingParticipant {
  student_id: number;
  student_name: string;
  post_count: number;
  last_post_at: string | null;
  grade: ConversationGrade | null;
}

export interface ConversationGrades {
  conversation: number;
  kind: string;
  points_possible: string | null;
  grade_weight: string | null;
  grade_component: number | null;
  group: number | null;
  group_name: string | null;
  is_graded: boolean;
  can_grade: boolean;
  /** Staff only. */
  participants?: GradingParticipant[];
  /** Student only: their own grade, never a classmate's. */
  my_grade?: ConversationGrade | null;
}

export interface Conversation {
  id: number;
  kind: ConversationKind;
  title: string;
  description: string;
  course_offering: number | null;
  /** Graded discussions/journals (P1): null points = ungraded. */
  points_possible?: string | null;
  grade_weight?: string | null;
  grade_component?: number | null;
  /** Group journal: the course group it is assigned to. */
  group?: number | null;
  group_name?: string | null;
  is_graded?: boolean;
  /** Teaching staff of the offering: may set points and grade. */
  can_grade?: boolean;
  /** The caller's own grade only. */
  my_grade?: ConversationGrade | null;
  /** Class-conversation anchors (P0c): exactly one is set on a
   *  class conversation, all null on ordinary threads. */
  content_item?: number | null;
  assignment?: number | null;
  assessment?: number | null;
  tenant_wide: boolean;
  visibility: 'course' | 'participants';
  author_id: number | null;
  author_name: string | null;
  course_code: string | null;
  is_pinned: boolean;
  is_locked: boolean;
  is_archived: boolean;
  current_revision: number | null;
  post_count?: number;
  unread_hint: string;
  can_post: boolean;
  can_moderate: boolean;
  last_activity_at: string;
}

/** The one discussion thread anchored to an assignment or a test (P0c).
 *  Kept out of ConversationKind: the Discussions tab's kind filter is the
 *  four course-wide kinds, and a class conversation is reached from its
 *  assignment/test, not from that list. */
export interface ClassConversation extends Omit<Conversation, 'kind'> {
  kind: 'class_conversation';
  content_item: number | null;
  assignment: number | null;
  assessment: number | null;
}

export interface Mention {
  id: number;
  token: string;
  user: number;
  display_name: string;
}

export interface Post {
  id: number;
  conversation: number;
  author_id: number;
  author_name: string;
  parent: number | null;
  body: string;
  is_deleted: boolean;
  created_at: string;
  edited_at: string | null;
  mentions: Mention[];
  can_delete: boolean;
}

export interface WikiRevision {
  id: number;
  number: number;
  title: string;
  body: string;
  summary: string;
  author: number | null;
  author_name: string | null;
  created_at: string;
  is_current: boolean;
}

export interface PreferenceCell {
  enabled: boolean;
  default: boolean;
  quiet_start: string | null;
  quiet_end: string | null;
}

export interface NotificationPreferences {
  matrix: Record<string, Record<NotificationChannel, PreferenceCell>>;
  categories: { value: string; label: string }[];
  channels: NotificationChannel[];
}

export interface PushDevice {
  id: number;
  token: string;
  platform: 'ios' | 'android' | 'web';
  app_version: string;
  is_active: boolean;
  last_seen_at: string;
}

export interface AgentTool {
  name: string;
  title: string;
  description: string;
  input_schema: { type: string; properties: Record<string, unknown> };
  mutates: boolean;
  spends: boolean;
}

export interface CalendarQuery {
  from?: string;
  to?: string;
  sources?: string;
  include_cancelled?: string;
}

export const collaborationApi = {
  // ── unified calendar ──────────────────────────────────────────────────────
  getUnifiedCalendar(params?: CalendarQuery) {
    return apiClient.get<UnifiedCalendar>('/collaboration/calendar/unified/', { params });
  },
  getCalendarSources() {
    return apiClient.get<{ sources: CalendarSource[] }>('/collaboration/calendar/sources/');
  },
  listSubscriptions() {
    return apiClient.get('/collaboration/calendar/subscriptions/');
  },
  createSubscription(data: { source: string; is_enabled?: boolean; color_override?: string }) {
    return apiClient.post('/collaboration/calendar/subscriptions/', data);
  },
  updateSubscription(id: number, data: Partial<{ is_enabled: boolean; color_override: string }>) {
    return apiClient.patch(`/collaboration/calendar/subscriptions/${id}/`, data);
  },
  deleteSubscription(id: number) {
    return apiClient.delete(`/collaboration/calendar/subscriptions/${id}/`);
  },
  /** The iCal feed URL, for handing to an external calendar client. */
  icsFeedUrl() {
    return '/api/collaboration/calendar/unified.ics';
  },

  // ── conversations ─────────────────────────────────────────────────────────
  listConversations(params?: Record<string, string>) {
    return apiClient.get('/collaboration/conversations/', { params });
  },
  getConversation(id: number) {
    return apiClient.get<Conversation>(`/collaboration/conversations/${id}/`);
  },
  createConversation(data: {
    kind: ConversationKind;
    title: string;
    description?: string;
    course_offering?: number | null;
    tenant_wide?: boolean;
    visibility?: 'course' | 'participants';
    participant_ids?: number[];
    /** Graded discussion/journal (staff only); null/absent = ungraded.
     *  Weight defaults server-side to the points when omitted. */
    points_possible?: string | null;
    grade_weight?: string | null;
    /** Group journal: assign the journal to this course group. */
    group_id?: number | null;
    /** Staff opening a graded journal for one student. */
    journal_owner_id?: number | null;
  }) {
    return apiClient.post<Conversation>('/collaboration/conversations/', data);
  },
  /** Grading state: staff get participants + all grades; a student
   *  gets only their own grade. */
  getConversationGrades(conversationId: number) {
    return apiClient.get<ConversationGrades>(
      `/collaboration/conversations/${conversationId}/grades/`,
    );
  },
  /** Grade one participant; score null clears the mark + gradebook entry. */
  gradeParticipant(
    conversationId: number,
    data: { student_id: number; score: string | null; feedback?: string },
  ) {
    return apiClient.post<GradingParticipant & { grade_component: number | null }>(
      `/collaboration/conversations/${conversationId}/grade/`,
      data,
    );
  },
  /** Set/change/clear points possible (null = ungraded again). */
  configureGrading(
    conversationId: number,
    data: { points_possible: string | null; grade_weight?: string | null },
  ) {
    return apiClient.post<Conversation>(
      `/collaboration/conversations/${conversationId}/grading/`,
      data,
    );
  },
  /** Get-or-create the assignment's class conversation. 201 when this call
   *  opened it, 200 when it already existed; 403 when the instructor has
   *  not enabled class conversations (or blind marking is on) or the
   *  caller is not enrolled/staff for the offering. */
  classConversationForAssignment(assignmentId: number) {
    return apiClient.post<ClassConversation>(
      '/collaboration/conversations/for_assignment/',
      { assignment_id: assignmentId },
    );
  },
  /** Get-or-create the test's class conversation; same contract as above
   *  (anonymous grading excludes it). */
  classConversationForAssessment(assessmentId: number) {
    return apiClient.post<ClassConversation>(
      '/collaboration/conversations/for_assessment/',
      { assessment_id: assessmentId },
    );
  },
  listPosts(conversationId: number) {
    return apiClient.get<Post[]>(`/collaboration/conversations/${conversationId}/posts/`);
  },
  createPost(conversationId: number, data: { body: string; parent?: number | null }) {
    return apiClient.post<Post>(`/collaboration/conversations/${conversationId}/posts/`, data);
  },
  deletePost(postId: number) {
    return apiClient.post<Post>(`/collaboration/posts/${postId}/delete/`);
  },
  lockConversation(id: number, locked = true) {
    return apiClient.post<Conversation>(
      `/collaboration/conversations/${id}/${locked ? 'lock' : 'unlock'}/`,
    );
  },
  archiveConversation(id: number, archived = true) {
    return apiClient.post<Conversation>(
      `/collaboration/conversations/${id}/${archived ? 'archive' : 'unarchive'}/`,
    );
  },
  listRevisions(conversationId: number) {
    return apiClient.get<WikiRevision[]>(
      `/collaboration/conversations/${conversationId}/revisions/`,
    );
  },
  saveRevision(conversationId: number, data: { title?: string; body: string; summary?: string }) {
    return apiClient.post<WikiRevision>(
      `/collaboration/conversations/${conversationId}/save-revision/`,
      data,
    );
  },
  restoreRevision(conversationId: number, number: number) {
    return apiClient.post<WikiRevision>(
      `/collaboration/conversations/${conversationId}/restore-revision/`,
      { number },
    );
  },

  // ── notification preferences ──────────────────────────────────────────────
  getNotificationPreferences() {
    return apiClient.get<NotificationPreferences>('/collaboration/notification-preferences/');
  },
  saveNotificationPreferences(preferences: {
    category: string;
    channel: NotificationChannel;
    is_enabled: boolean;
    quiet_start?: string | null;
    quiet_end?: string | null;
  }[]) {
    return apiClient.put('/collaboration/notification-preferences/', { preferences });
  },

  // ── push devices ──────────────────────────────────────────────────────────
  listPushDevices() {
    return apiClient.get<PushDevice[]>('/collaboration/push/devices/');
  },
  registerPushDevice(data: { token: string; platform: string; app_version?: string }) {
    return apiClient.post<PushDevice>('/collaboration/push/devices/', data);
  },
  removePushDevice(id: number) {
    return apiClient.delete(`/collaboration/push/devices/${id}/`);
  },

  // ── agent tools ───────────────────────────────────────────────────────────
  listAgentTools() {
    return apiClient.get<{ tools: AgentTool[] }>('/collaboration/agent-tools/');
  },
  callAgentTool(name: string, args: Record<string, unknown>) {
    return apiClient.post<{ name: string; result: Record<string, unknown> }>(
      '/collaboration/agent-tools/',
      { name, arguments: args },
    );
  },
};

/** True when the API refused because the capability is switched off. */
export function isFeatureDisabled(error: unknown): boolean {
  const response = (error as { response?: { data?: { code?: string } } })?.response;
  return response?.data?.code === 'feature_disabled';
}