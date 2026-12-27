import { useMemo, useRef, useState } from 'react';
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core';
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { studentPreviewApi } from '@/api/preview';
import {
  batchEditApi,
  coursesApi,
  modulesApi,
  contentItemsApi,
  offeringsApi,
  type BatchEditPayload,
} from '@/api/courses';
import { announcementsApi } from '@/api/announcements';
import { enrollmentsApi } from '@/api/enrollments';
import { CourseForm } from '@/components/CourseForm';
import { Modal, useModalBehavior } from '@/components/Modal';
import { LtiLaunchButtons } from '@/components/LtiLaunch';
import { CourseChat } from '@/components/CourseChat';
import { TeachingStaff } from '@/components/TeachingStaff';
import { ProgressReport } from '@/components/ProgressReport';
import { Attendance } from '@/components/Attendance';
import { Groups } from '@/components/Groups';
import { ActivityReport } from '@/components/ActivityReport';
import { AvailabilityRulesEditor } from '@/components/AvailabilityRulesEditor';
import { AccessibilityChecker } from '@/components/AccessibilityChecker';
import { ExceptionsPanel } from '@/components/ExceptionsPanel';
import { ScormManager } from '@/components/ScormManager';
import { DisplaySettingsPanel } from '@/components/DisplaySettingsPanel';
import { CopyContentPanel } from '@/components/CopyContentPanel';
import { QuestionBanksPanel } from '@/components/QuestionBanksPanel';
import { AiGenerateDrawer } from '@/components/ai/AiGenerateDrawer';
import { DocumentEditor } from '@/components/DocumentEditor';
import { CloudStoragePicker } from '@/components/CloudStoragePicker';
import { MashupPicker } from '@/components/MashupPicker';
import {
  AiConversationChat,
  AiConversationCreateForm,
  AiConversationReviewPanel,
} from '@/components/AiConversationItem';
import { ContentItemViewer } from '@/components/ContentItemViewer';
import { contentProgressApi } from '@/api/contentDelivery';
import {
  ContentCollectionBrowser,
  LearningObjectBrowser,
} from '@/components/RepositoryBrowsers';
import { contentItemMoveApi } from '@/api/documents';
import { CourseGoalsTab } from '@/components/CourseGoalsTab';
import { CourseCalendarTab } from '@/components/CourseCalendarTab';
import { CourseDiscussionsTab } from '@/components/CourseDiscussionsTab';
import { ChoiceTab } from '@/components/ChoiceTab';
import { FeedbackTab } from '@/components/FeedbackTab';
import { AssignmentsTab } from '@/components/AssignmentsTab';
import { TestsTab } from '@/components/tests/TestsTab';
import { CourseAnalyticsTab } from '@/components/CourseAnalyticsTab';
import { CourseAchievementsTab } from '@/components/CourseAchievementsTab';
import { Gradebook } from '@/pages/Gradebook';
import { Avatar } from '@/components/Avatar';
import { useAuth } from '@/hooks/useAuth';
import apiClient from '@/api/client';
import { unpackList } from '@/api/pagination';
import { DetailSkeleton } from '@/components/Skeletons';
import { teachingApi } from '@/api/teaching';
import type { CourseOffering, TeachingAssignment } from '@/types/models';
import { useTerms } from '@/hooks/useTerms';
import { usePluginEnabled } from '@/hooks/usePlugins';

/**
 * Course Detail View — implements docs/COURSE-DETAIL-VIEW-SPEC.md.
 *
 * §1  Opens as a full-screen overlay that overshadows the previous screen
 *     (dimmed + inert behind). ✕ (top-left), Esc and browser-back close it;
 *     focus is trapped and restored. Deep-linkable at /courses/{id}?tab=.
 * §3  Role-aware tabs (learner set vs instructor set); the active tab
 *     lives in the URL (?tab=...).
 * §4  Content tab: search + expandable module cards + empty/error states.
 * §5  Right sidebar: Course Faculty + Details & Actions — each action row
 *     opens its detail dialog INSIDE this overlay (never navigates away).
 * §8  Calendar and discussions are real tabs (CourseCalendarTab /
 *     CourseDiscussionsTab), rendered like every other tab panel.
 */

type CourseTab =
  | 'content'
  | 'calendar'
  | 'announcements'
  | 'discussions'
  | 'choices'
  | 'feedback'
  | 'assignments'
  | 'tests'
  | 'gradebook'
  | 'messages'
  | 'analytics'
  | 'groups'
  | 'achievements'
  | 'goals';

/**
 * INSTRUCTOR-COURSE-VIEW-SPEC §1.3 — instructor tab order:
 * Content · Calendar · Announcements · Discussions · Gradebook · Messages ·
 * Analytics · Groups · Achievements (+ Student Preview inline-end).
 * Learners get the base-spec tabs without Analytics/Achievements (§1.3 rule:
 * instructor-only, verified by role).
 */
const BASE_TABS: CourseTab[] = [
  'content',
  'calendar',
  'announcements',
  'discussions',
  'choices',
  'feedback',
  'assignments',
  'tests',
  'gradebook',
  'messages',
  'groups',
];

const INSTRUCTOR_TABS: CourseTab[] = [
  'content',
  'calendar',
  'announcements',
  'discussions',
  'choices',
  'feedback',
  'assignments',
  'tests',
  'gradebook',
  'messages',
  'analytics',
  'groups',
  'achievements',
  'goals',
];

/**
 * A tab's label is `courseDetail.tabs.<key>` in every locale — the set is a
 * list of keys, not of English words, so the tab bar translates with the rest
 * of the screen instead of sitting in English above translated panels.
 */
function tabLabelKey(tab: CourseTab): string {
  return `courseDetail.tabs.${tab}`;
}

/**
 * What the opened course says the viewer may do, straight from
 * `CourseSerializer.viewer` — which is computed by the same
 * `academic.services.course_access.course_access()` the API permissions use.
 *
 * Deriving this from `user.role` was the bug: `role` is the *primary system
 * role*, institution-wide, so a Student enrolled in CS101 was treated as
 * having no course standing at all, and an instructor was treated as staff
 * of every course including ones they never teach. Course capability is per
 * course, and only the course can answer it.
 */
interface CourseViewer {
  is_member?: boolean;
  is_staff?: boolean;
  is_learner?: boolean;
  course_roles?: string[];
  system_roles?: string[];
  permissions?: string[];
  /**
   * Catalogue authority, separate from `is_staff`. A Student who is this
   * course's instructor is staff — they can add modules and mark work — but
   * cannot delete the course, because that destroys every other section's
   * content, enrollments and grades.
   */
  can_delete_course?: boolean;
  can_create_courses?: boolean;
}

export function CourseDetail() {
  const { id } = useParams<{ id: string }>();
  const courseId = Number(id);
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  // A disabled add-on removes its tab (ADR-004).
  const analyticsEnabled = usePluginEnabled('analytics');

  const [showEditForm, setShowEditForm] = useState(false);
  const [showModuleForm, setShowModuleForm] = useState(false);
  const [showOfferingForm, setShowOfferingForm] = useState(false);
  const [showDisplaySettings, setShowDisplaySettings] = useState(false);
  const [dmTarget, setDmTarget] = useState<{
    userId: number;
    name: string;
    offeringId: number;
  } | null>(null);

  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useRef(`course-detail-title-${courseId}`).current;

  // §1.4 — the active tab is reflected in the URL (?tab=...). The tab set
  // itself depends on the viewer's course role, resolved below once the
  // course query has answered; rawTab is all that is needed here.
  const rawTab = searchParams.get('tab');
  // Only `tab` changes here. The Calendar tab keeps its own month/day/section/
  // hidden-source params in the URL, and rebuilding the query from scratch
  // dropped them every time someone looked at another tab and came back.
  const setTab = (next: CourseTab) => {
    setSearchParams(
      (prev) => {
        const params = new URLSearchParams(prev);
        if (next === 'content') params.delete('tab');
        else params.set('tab', next);
        return params;
      },
      { replace: true },
    );
  };

  // §1.3 — close via ✕ / Esc / browser back.
  const close = () => {
    const historyState = window.history.state as { idx?: number } | null;
    if (historyState && typeof historyState.idx === 'number' && historyState.idx > 0) {
      navigate(-1);
    } else {
      navigate('/courses', { replace: true });
    }
  };

  useModalBehavior(true, close, panelRef);

  const previewMutation = useMutation({
    mutationFn: () => studentPreviewApi.enter(courseId),
    onSuccess: () => {
      queryClient.setQueryData(['student-preview-state'], {
        active: true,
        course_id: courseId,
        course_code: course?.code ?? '',
        course_title: course?.title ?? '',
      });
      navigate('/learning');
    },
    meta: { toast: { success: 'Student preview started.' } },
  });

  const {
    data: courseData,
    isLoading: courseLoading,
    isError: courseError,
    refetch: refetchCourse,
  } = useQuery({
    queryKey: ['course', courseId],
    queryFn: async () => {
      const res = await coursesApi.get(courseId);
      return res.data;
    },
    enabled: !!courseId,
  });
  // `viewer` is a detail-only field the shared Course type does not carry.
  const course = courseData as typeof courseData & {
    viewer?: CourseViewer;
    progress_tracking_enabled?: boolean;
  } | undefined;

  // Capability comes from the course, not from user.role — see CourseViewer.
  // Undefined until the course query resolves, so the tabs fall back to the
  // learner set rather than flashing authoring controls at a non-author.
  const viewer = course?.viewer;
  const canEdit = viewer?.is_staff === true;
  const isMember = viewer?.is_member === true;
  const tabDefs = useMemo(
    () =>
      (canEdit ? INSTRUCTOR_TABS : BASE_TABS)
        .filter((key) => key !== 'analytics' || analyticsEnabled)
        .map((key) => ({
          key,
          label:
            key === 'assignments'
              ? t(tabLabelKey(key), { defaultValue: 'Assignments' })
              : t(tabLabelKey(key)),
        })),
    [analyticsEnabled, canEdit, t],
  );
  // A tab from the URL that the viewer's tab set does not contain (a
  // student hitting ?tab=analytics) falls back to Content instead of
  // rendering an empty panel.
  const tab: CourseTab = tabDefs.some((d) => d.key === rawTab)
    ? (rawTab as CourseTab)
    : 'content';

  const {
    data: modulesResp,
    isLoading: modulesLoading,
    isError: modulesError,
    refetch: refetchModules,
  } = useQuery({
    queryKey: ['modules', courseId],
    queryFn: async () => {
      const res = await modulesApi.list({ course_id: String(courseId) });
      return res.data;
    },
    // Wait for the course's viewer field: a non-member gets a 403 from the
    // content endpoints, and the page already renders the no-access panel.
    enabled: !!courseId && isMember,
  });
  const modules = unpackList(modulesResp);
  /** The one order the page shows: drag indices, the menu and the API agree on it. */
  const sortedModules = useMemo(
    () => [...modules].sort((a, b) => a.order - b.order),
    [modules],
  );

  const {
    data: offeringsResp,
    isLoading: offeringsLoading,
  } = useQuery({
    queryKey: ['offerings', courseId],
    queryFn: async () => {
      const res = await offeringsApi.list({ course_id: String(courseId) });
      return res.data;
    },
    enabled: !!courseId && isMember,
  });
  const offerings = unpackList(offeringsResp);

  const deleteModule = useMutation({
    mutationFn: (moduleId: number) => modulesApi.delete(moduleId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['modules', courseId] }),
    meta: { toast: { success: 'Module deleted.' } },
  });

  /**
   * §2.2 — every move (drag, menu, Alt+Arrow) renumbers the list 1..n and
   * PATCHes only the rows whose `order` changed. Two swapped rows could not
   * express a drag across several rows. The cache shows the new order at once
   * and rolls back to the snapshot if a save fails.
   */
  const reorderMutation = useMutation({
    mutationFn: ({ updates }: { ordered: any[]; updates: { id: number; order: number }[] }) =>
      Promise.all(updates.map((u) => modulesApi.update(u.id, { order: u.order }))),
    onMutate: async ({ ordered }: { ordered: any[]; updates: { id: number; order: number }[] }) => {
      await queryClient.cancelQueries({ queryKey: ['modules', courseId] });
      const previous = queryClient.getQueryData(['modules', courseId]);
      queryClient.setQueryData(['modules', courseId], (old: any) => {
        if (!old) return old;
        const byId = new Map(ordered.map((m) => [m.id, m]));
        const results = (old.results ?? old).map((m: any) => byId.get(m.id) ?? m);
        return Array.isArray(old) ? results : { ...old, results };
      });
      return { previous };
    },
    onError: (_err, _vars, context) => {
      if (context?.previous !== undefined) {
        queryClient.setQueryData(['modules', courseId], context.previous);
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['modules', courseId] }),
    meta: { toast: { error: 'Reorder failed — modules restored.' } },
  });

  /** Put module `moduleId` into slot `targetIndex` of the shown order. */
  const rootModules = useMemo(
    () => sortedModules.filter((m) => !m.parent),
    [sortedModules],
  );
  const moveModule = (moduleId: number, targetIndex: number) => {
    const from = rootModules.findIndex((m) => m.id === moduleId);
    if (from < 0 || targetIndex < 0 || targetIndex >= rootModules.length || from === targetIndex) return;
    const ordered = arrayMove(rootModules, from, targetIndex).map((m, i) => ({ ...m, order: i + 1 }));
    const before = new Map(rootModules.map((m) => [m.id, m.order]));
    const updates = ordered
      .filter((m) => before.get(m.id) !== m.order)
      .map((m) => ({ id: m.id, order: m.order }));
    if (updates.length > 0) reorderMutation.mutate({ ordered, updates });
  };

  /** `-1` is up, `1` is down: both the menu items and Alt+Arrow call this. */
  const stepModule = (moduleId: number, direction: -1 | 1) => {
    const idx = rootModules.findIndex((m) => m.id === moduleId);
    if (idx >= 0) moveModule(moduleId, idx + direction);
  };

  // §3.3 — announcements and the tab count badge. Scoped to *this course*
  // by its own offerings rather than to one query param the caller could
  // point at another course: `course_id` is resolved server-side to the
  // offering's course, and the queryset is membership-filtered there.
  const primaryOffering = offerings[0];
  const offeringIds = useMemo(
    () => (offerings ?? []).map((o) => o.id).sort((a, b) => a - b),
    [offerings],
  );
  const { data: announcementsResp } = useQuery({
    queryKey: ['course-announcements', courseId, offeringIds],
    queryFn: async () => {
      const res = await announcementsApi.list({ course_id: String(courseId) });
      return res.data;
    },
    enabled: !!courseId && isMember && offeringIds.length > 0,
    staleTime: 30_000,
  });
  // Belt to the server's braces: drop anything not from this course, so a
  // stale or over-broad response can never render another course's post.
  const announcements = unpackList(announcementsResp).filter(
    (a: any) =>
      a.course_offering == null || offeringIds.includes(Number(a.course_offering)),
  );
  // Announcement pop-up (F1): learners see the newest published
  // announcement once, until dismissed (per user+course, localStorage).
  const [dismissedAnnouncementId, setDismissedAnnouncementId] = useState<
    number | null
  >(null);
  const latestAnnouncement = [...announcements]
    .filter((a: any) => a.is_published !== false)
    .sort((x: any, y: any) => y.id - x.id)[0];
  const announcementSeenKey =
    user && courseId ? `announcement-seen:${user.id}:${courseId}` : null;
  const seenAnnouncementId = announcementSeenKey
    ? Number(localStorage.getItem(announcementSeenKey) || 0)
    : 0;
  const showAnnouncementPopup =
    !canEdit &&
    !!latestAnnouncement &&
    latestAnnouncement.id > seenAnnouncementId &&
    latestAnnouncement.id !== dismissedAnnouncementId;

  if (courseLoading) {
    return (
      <div className="fixed inset-0 z-50 bg-black/50">
        <div className="absolute inset-x-0 sm:inset-x-4 lg:inset-x-10 top-3 sm:top-6 bottom-0 bg-white rounded-t-2xl overflow-hidden">
          <DetailSkeleton />
        </div>
      </div>
    );
  }
  // Membership gate on the client too. The API already 403s the content
  // endpoints, so this is not the security boundary — it is the difference
  // between an honest "you are not enrolled in this course" and a course
  // page that renders an empty shell full of tabs whose panels error out.
  if (course && viewer && !isMember) {
    return (
      <LoadError
        title={t('courseDetail.errors.noAccessTitle')}
        message={t('courseDetail.errors.noAccessMessage', { code: course.code })}
        onClose={close}
      />
    );
  }
  if (!course) {
    return (
      <LoadError
        title={t('courseDetail.errors.notFoundTitle')}
        message={
          courseError
            ? t('courseDetail.errors.loadFailed')
            : t('courseDetail.errors.notFoundMessage')
        }
        onRetry={courseError ? () => refetchCourse() : undefined}
        onClose={close}
      />
    );
  }

  const bannerImage = primaryOffering?.banner_image || null;
  const themeColor =
    primaryOffering?.theme_color &&
    /^#[0-9A-Fa-f]{6}$/.test(primaryOffering.theme_color)
      ? primaryOffering.theme_color
      : null;
  const bannerStyle = primaryOffering?.banner_style ?? 'gradient';
  const headerBackground =
    bannerImage && bannerStyle !== 'solid'
      ? {
          backgroundImage: `linear-gradient(to right, rgba(0,0,0,0.35), rgba(0,0,0,0.1)), url(${bannerImage})`,
          backgroundSize: 'cover',
          backgroundPosition: 'center',
        }
      : themeColor
        ? {
            backgroundImage:
              bannerStyle === 'solid'
                ? undefined
                : `linear-gradient(135deg, ${themeColor}, ${themeColor}B3)`,
            backgroundColor: themeColor,
          }
        : undefined;
  const statusLabel = course.is_active
    ? t('courseDetail.statusOpen')
    : t('courseDetail.statusClosed');

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className="fixed inset-0 z-50 bg-black/50"
      onMouseDown={(e) => {
        // §1.1 — clicking the dimmed backdrop dismisses the overlay.
        if (e.target === e.currentTarget) close();
      }}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        className="absolute inset-x-0 sm:inset-x-4 lg:inset-x-10 top-3 sm:top-6 bottom-0 bg-white rounded-t-2xl shadow-2xl overflow-hidden flex flex-col focus:outline-none"
      >
        {/* ── Close button — TOP-LEFT (system-wide detail-view standard) ── */}
        <button
          type="button"
          onClick={close}
          aria-label={t('courseDetail.closeView')}
          className="absolute top-4 left-4 z-30 inline-flex items-center justify-center w-9 h-9 rounded-full bg-white/95 text-neutral-700 shadow-md hover:bg-white hover:text-neutral-900 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-600"
        >
          <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>

        <div className="flex-1 overflow-y-auto">
          {/* ── §2 Header — banner, title, status badge ── */}
          <div className="relative w-full">
            <div
              className="relative w-full aspect-[16/5] min-h-[9rem] max-h-56 bg-gradient-to-br from-primary-800 via-primary-600 to-indigo-500"
              style={headerBackground}
            >
              {/* §1.4 — banner pencil opens Display Settings (instructor) */}
              {canEdit && (
                <button
                  onClick={() => setShowDisplaySettings(true)}
                  aria-label={t('courseDetail.editDisplaySettings')}
                  title={t('courseDetail.editDisplaySettings')}
                  className="absolute top-4 right-14 inline-flex items-center justify-center w-8 h-8 rounded-full bg-white/95 text-neutral-700 shadow-md hover:bg-white hover:text-neutral-900 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-600"
                >
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L10.582 16.07a4.5 4.5 0 01-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 011.13-1.897l8.932-8.931zm0 0L19.5 7.125" />
                  </svg>
                </button>
              )}
              <span
                className={`absolute top-4 right-4 inline-flex items-center px-2.5 py-1 rounded-full text-xs font-semibold tracking-wide ${
                  course.is_active
                    ? 'bg-green-100/95 text-green-800'
                    : 'bg-neutral-200/95 text-neutral-700'
                }`}
              >
                {statusLabel}
              </span>
              <div className="absolute bottom-0 inset-x-0 px-6 pb-4 pt-10 bg-gradient-to-t from-black/60 to-transparent">
                <h1 id={titleId} className="text-xl sm:text-2xl font-bold text-white drop-shadow-sm truncate">
                  {course.code} — {course.title}
                </h1>
                <p className="text-xs sm:text-sm text-white/85 mt-0.5">
                  {t('courseDetail.metaCredits', { count: course.credits })} · {course.level}
                  {primaryOffering
                    ? ` · ${t('courseDetail.metaSection', { section: primaryOffering.section })}`
                    : ''}
                </p>
              </div>
            </div>

            {canEdit && (
              <div className="absolute top-14 right-4 flex items-center gap-2">
                <button
                  onClick={() => previewMutation.mutate()}
                  disabled={previewMutation.isPending}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-amber-900 bg-amber-50/95 border border-amber-300 rounded-md hover:bg-amber-100 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-500"
                  title={t('preview.buttonHint')}
                >
                  {previewMutation.isPending ? t('preview.starting') : t('preview.enterButton')}
                </button>
                <button
                  onClick={() => setShowEditForm(true)}
                  className="inline-flex items-center px-3 py-1.5 text-xs font-medium text-neutral-800 bg-white/95 border border-neutral-300 rounded-md hover:bg-white transition-colors"
                >
                  {t('courseDetail.editCourse')}
                </button>
              </div>
            )}
          </div>

          {/* ── §3 Top navbar — per-course tabs (instructor order per
              INSTRUCTOR-COURSE-VIEW-SPEC §1.3) ── */}
          <TabBar active={tab} onChange={setTab} tabDefs={tabDefs} counts={{ announcements: announcements.length, content: modules.length }} />
          {showAnnouncementPopup && latestAnnouncement && (
            <Modal
              open
              title={latestAnnouncement.title}
              onClose={() => {
                if (announcementSeenKey) {
                  localStorage.setItem(
                    announcementSeenKey,
                    String(latestAnnouncement.id),
                  );
                }
                setDismissedAnnouncementId(latestAnnouncement.id);
              }}
            >
              <p className="text-sm text-neutral-700 whitespace-pre-line">
                {latestAnnouncement.body}
              </p>
              <p className="text-xs text-neutral-400 mt-3">
                {latestAnnouncement.author_name}
              </p>
              <div className="mt-4 flex justify-end gap-2">
                <button
                  className="btn-secondary"
                  onClick={() => {
                    if (announcementSeenKey) {
                      localStorage.setItem(
                        announcementSeenKey,
                        String(latestAnnouncement.id),
                      );
                    }
                    setDismissedAnnouncementId(latestAnnouncement.id);
                    setTab('announcements');
                  }}
                >
                  View announcements
                </button>
              </div>
            </Modal>
          )}

          {/* ── Body: main panel + right sidebar (§5, §6) ── */}
          <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_300px] gap-6 px-4 sm:px-6 py-6">
            <div role="tabpanel" id={`course-tabpanel-${tab}`} aria-labelledby={`course-tab-${tab}`} className="min-w-0">
              {tab === 'content' && (
                <ContentTab
                  courseId={courseId}
                  courseProgressEnabled={course.progress_tracking_enabled !== false}
                  modules={sortedModules}
                  isLoading={modulesLoading}
                  isError={modulesError}
                  onRetry={() => refetchModules()}
                  canEdit={canEdit}
                  offerings={offerings}
                  offeringsLoading={offeringsLoading}
                  onAddModule={() => setShowModuleForm(true)}
                  onAddOffering={() => setShowOfferingForm(true)}
                  onDeleteModule={(mid) => deleteModule.mutate(mid)}
                  onReorder={stepModule}
                  onMove={moveModule}
                />
              )}
              {tab === 'calendar' && (
                <CourseCalendarTab
                  offeringId={primaryOffering?.id ?? 0}
                  offerings={offerings}
                />
              )}
              {tab === 'announcements' && (
                <AnnouncementsTab
                  announcements={announcements}
                  isLoading={!announcementsResp}
                  canEdit={canEdit}
                  courseId={courseId}
                  offeringId={primaryOffering?.id ?? 0}
                />
              )}
              {tab === 'discussions' && (
                <CourseDiscussionsTab
                  offeringIds={(offerings ?? []).map((o) => o.id)}
                  offerings={offerings}
                  canPost={!!user}
                  canModerate={canEdit}
                />
              )}
              {tab === 'choices' && (
                <ChoiceTab
                  courseId={courseId}
                  offeringIds={(offerings ?? []).map((o) => o.id)}
                  offerings={offerings}
                  canManage={canEdit}
                />
              )}
              {tab === 'feedback' && (
                <FeedbackTab
                  courseId={courseId}
                  offeringIds={(offerings ?? []).map((o) => o.id)}
                  offerings={offerings}
                  canManage={canEdit}
                />
              )}
              {tab === 'assignments' && (
                <AssignmentsTab
                  offeringId={primaryOffering?.id ?? 0}
                  courseId={courseId}
                  isStaff={canEdit}
                />
              )}
              {tab === 'tests' && (
                <TestsTab
                  offeringId={primaryOffering?.id ?? 0}
                  courseId={courseId}
                  isStaff={canEdit}
                />
              )}
              {tab === 'gradebook' && (
                <GradebookTab offerings={offerings} canGrade={canEdit} />
              )}
              {tab === 'messages' && (
                <CourseChat
                  offeringIds={(offerings ?? []).map((o) => o.id)}
                  isStaff={canEdit}
                  currentUserId={user?.id ?? 0}
                  dmTarget={dmTarget}
                />
              )}
              {tab === 'groups' && <GroupsTab offerings={offerings} isStaff={canEdit} />}
              {/* §1.3 — instructor-only tabs (COURSE-DETAIL-VIEW-SPEC §8). */}
              {tab === 'analytics' && (
                <CourseAnalyticsTab
                  offeringId={primaryOffering?.id ?? 0}
                  offerings={offerings}
                  canView={canEdit}
                />
              )}
              {tab === 'achievements' && (
                <CourseAchievementsTab
                  offeringId={primaryOffering?.id ?? 0}
                  offerings={offerings}
                  canManage={canEdit}
                />
              )}
              {tab === 'goals' && (
                <CourseGoalsTab
                  courseId={courseId}
                  offeringId={primaryOffering?.id ?? 0}
                  canEdit={canEdit}
                  modules={modules}
                />
              )}
            </div>

            <RightSidebar
              course={course}
              offerings={offerings}
              onMessage={(userId, name, offeringId) => {
                setDmTarget({ userId, name, offeringId });
                setTab('messages');
              }}
              canEdit={canEdit}
              onEditCourse={() => setShowEditForm(true)}
              onOpenDisplaySettings={() => setShowDisplaySettings(true)}
              onAddOffering={() => setShowOfferingForm(true)}
            />
          </div>
        </div>
      </div>

      {/* ── §7 Display Settings slide-in (instructor) ── */}
      {primaryOffering && (
        <DisplaySettingsPanel
          open={showDisplaySettings}
          onClose={() => setShowDisplaySettings(false)}
          offering={primaryOffering}
        />
      )}

      {/* ── Forms / editors (all open as modals with the ✕ at top-left) ── */}
      <CourseForm open={showEditForm} onClose={() => setShowEditForm(false)} course={course} />
      <ModuleForm open={showModuleForm} onClose={() => setShowModuleForm(false)} courseId={courseId} />
      <OfferingForm open={showOfferingForm} onClose={() => setShowOfferingForm(false)} courseId={courseId} />
    </div>
  );
}

// ── §3 Tab bar — keyboard-navigable tablist ─────────────────────────

function TabBar({
  active,
  onChange,
  tabDefs,
  counts,
}: {
  active: CourseTab;
  onChange: (tab: CourseTab) => void;
  tabDefs: Array<{ key: CourseTab; label: string }>;
  counts: { announcements: number; content: number };
}) {
  const { t } = useTranslation();
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    const idx = tabDefs.findIndex((d) => d.key === active);
    let nextIdx = idx;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % tabDefs.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + tabDefs.length) % tabDefs.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = tabDefs.length - 1;
    else return;
    e.preventDefault();
    const next = tabDefs[nextIdx];
    onChange(next.key);
    tabRefs.current[nextIdx]?.focus();
  };

  const countFor = (key: CourseTab): number | null => {
    if (key === 'announcements' && counts.announcements > 0) return counts.announcements;
    if (key === 'content' && counts.content > 0) return counts.content;
    return null;
  };

  return (
    <div
      role="tablist"
      aria-label={t('courseDetail.tabList')}
      onKeyDown={onKeyDown}
      className="flex gap-0 border-b border-neutral-200 overflow-x-auto sticky top-0 bg-white z-10"
    >
      {tabDefs.map((d, idx) => {
        const selected = active === d.key;
        const count = countFor(d.key);
        return (
          <button
            key={d.key}
            ref={(el) => {
              tabRefs.current[idx] = el;
            }}
            id={`course-tab-${d.key}`}
            role="tab"
            aria-selected={selected}
            aria-controls={`course-tabpanel-${d.key}`}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(d.key)}
            className={`px-4 py-3 text-sm font-medium border-b-2 transition-colors whitespace-nowrap focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ${
              selected
                ? 'border-primary-600 text-primary-700'
                : 'border-transparent text-neutral-500 hover:text-neutral-700'
            }`}
          >
            {d.label}
            {count !== null && (
              <span className="ml-1.5 inline-flex items-center justify-center min-w-[1.25rem] px-1 py-0.5 text-[10px] font-semibold rounded-full bg-primary-100 text-primary-700 tabular-nums">
                {count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

// ── §4 Content tab — search + expandable module cards ───────────────

function ContentTab({
  courseId,
  courseProgressEnabled,
  modules,
  isLoading,
  isError,
  onRetry,
  canEdit,
  offerings,
  offeringsLoading,
  onAddModule,
  onAddOffering,
  onDeleteModule,
  onReorder,
  onMove,
}: {
  courseId: number;
  courseProgressEnabled: boolean;
  modules: any[];
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  canEdit: boolean;
  offerings: CourseOffering[];
  offeringsLoading: boolean;
  onAddModule: () => void;
  onAddOffering: () => void;
  onDeleteModule: (moduleId: number) => void;
  onReorder: (moduleId: number, direction: -1 | 1) => void;
  onMove: (moduleId: number, targetIndex: number) => void;
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const [showAiGenerate, setShowAiGenerate] = useState(false);
  const [showOfferings, setShowOfferings] = useState(false);
  const [browser, setBrowser] = useState<'lor' | 'collection' | null>(null);
  // Copy Content (P3 B2): null = closed; moduleId pre-ticks that module
  // of this course (module "…" menu), undefined opens blank (add menu).
  const [copyPanel, setCopyPanel] = useState<{ moduleId?: number } | null>(null);
  const queryClient = useQueryClient();
  // B12 — course-level progress-tracking switch (course settings).
  const toggleCourseProgress = useMutation({
    mutationFn: (enabled: boolean) =>
      coursesApi.update(courseId, { progress_tracking_enabled: enabled } as any),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ['course', courseId] }),
    meta: { toast: { success: 'Course progress tracking updated.' } },
  });
  const [exportScope, setExportScope] = useState<'content' | 'archive'>('content');
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  /**
   * T-BB-12 — the server streams JSON or a ZIP, so the download is driven from
   * an object URL bought with the session cookie rather than a bare <a href>
   * (the API is not a public static route).
   */
  const downloadExport = async (format: 'json' | 'zip') => {
    setExporting(true);
    setExportError(null);
    try {
      const { data } = await coursesApi.exportCourse(courseId, exportScope, format);
      const url = URL.createObjectURL(data);
      const a = document.createElement('a');
      a.href = url;
      a.download = `course_${courseId}_${exportScope}.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch {
      setExportError('The export could not be produced.');
    } finally {
      setExporting(false);
    }
  };

  const childrenByParent = useMemo(() => {
    const map = new Map<number, any[]>();
    for (const m of modules) {
      if (m.parent) {
        const list = map.get(m.parent) ?? [];
        list.push(m);
        map.set(m.parent, list);
      }
    }
    for (const list of map.values()) list.sort((a, b) => a.order - b.order);
    return map;
  }, [modules]);
  const rootModules = useMemo(() => modules.filter((m) => !m.parent), [modules]);
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rootModules;
    const matches = (m: any): boolean =>
      (m.title ?? '').toLowerCase().includes(q) ||
      (m.description ?? '').toLowerCase().includes(q) ||
      (childrenByParent.get(m.id) ?? []).some(matches);
    return rootModules.filter(matches);
  }, [rootModules, childrenByParent, search]);

  /**
   * Drag reorders the whole list, so it is off while a search narrows that
   * list: dropping inside a filtered view would rewrite the order of modules
   * the instructor cannot see. The menu and Alt+Arrow still work there.
   */
  const canDrag = canEdit && filtered.length > 1 && search.trim() === '';
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const target = filtered.findIndex((m) => m.id === Number(over.id));
    if (target >= 0) onMove(Number(active.id), target);
  };

  if (isLoading) {
    return (
      <div className="space-y-3" aria-busy="true">
        <ModuleCardSkeleton />
        <ModuleCardSkeleton />
        <ModuleCardSkeleton />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
        <p className="text-sm text-neutral-700 mb-3">Course content could not be loaded.</p>
        <button
          onClick={onRetry}
          className="text-sm font-medium px-4 py-2 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
        >
          Retry
        </button>
      </div>
    );
  }

  return (
    <div>
      {/* §4.1 — heading + inline-end search with live-region count */}
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <h2 className="text-lg font-semibold text-neutral-900">Course Content</h2>
        <div className="flex items-center gap-2">
          <label htmlFor="course-content-search" className="sr-only">
            Search course content
          </label>
          <input
            id="course-content-search"
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search content…"
            className="input h-9 w-56"
          />
          {canEdit && (
            <>
              <label className="flex items-center gap-1.5 text-xs text-neutral-600">
                <input
                  type="checkbox"
                  checked={courseProgressEnabled}
                  disabled={toggleCourseProgress.isPending}
                  onChange={(e) => toggleCourseProgress.mutate(e.target.checked)}
                />
                Progress tracking
              </label>
              <button
                onClick={() => setBrowser('collection')}
                className="text-sm px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors"
              >
                Content Collection
              </button>
              <button
                onClick={() => setBrowser('lor')}
                className="text-sm px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 transition-colors"
              >
                Learning Objects
              </button>
              <button
                onClick={() => setShowAiGenerate(true)}
                className="text-sm px-3 py-1.5 border border-indigo-300 text-indigo-700 rounded-md hover:bg-indigo-50 transition-colors"
              >
                {t('aiGenerate.button')}
              </button>
              <button
                onClick={onAddModule}
                className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
              >
                + Add Module
              </button>
            </>
          )}
        </div>
      </div>
      <p aria-live="polite" className="sr-only">
        {filtered.length} of {modules.length} modules match the search.
      </p>

      {modules.length === 0 ? (
        // §4.3 — empty state, role-aware
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
          {canEdit ? (
            <>
              <p className="text-sm text-neutral-600 mb-3">
                No modules yet. Add your first module to structure the course content.
              </p>
              <div className="flex flex-wrap items-center justify-center gap-2">
                <button
                  onClick={onAddModule}
                  className="text-sm font-medium px-4 py-2 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
                >
                  Add your first module
                </button>
                <button
                  onClick={() => setShowAiGenerate(true)}
                  className="text-sm font-medium px-4 py-2 border border-indigo-300 text-indigo-700 rounded-md hover:bg-indigo-50 transition-colors"
                >
                  {t('aiGenerate.button')}
                </button>
              </div>
            </>
          ) : (
            <p className="text-sm text-neutral-500">
              The instructor hasn&apos;t published any content for this course yet.
            </p>
          )}
        </div>
      ) : filtered.length === 0 ? (
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">
            No modules match “{search}”. Try a different search term.
          </p>
        </div>
      ) : (
        <div>
          {/* §2.1 — "+" add-divider above the first module and between every
              module; opens the Create menu (instructor only). */}
          {canEdit && (
            <AddDivider
              onOpen={onAddModule}
              onOpenBrowser={setBrowser}
              onCopyContent={() => setCopyPanel({})}
            />
          )}
          <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
            <SortableContext
              items={filtered.map((m) => m.id)}
              strategy={verticalListSortingStrategy}
            >
              <div className="space-y-2">
                {filtered.map((mod) => (
                  <SortableModule
                    key={mod.id}
                    mod={mod}
                    allModules={modules}
                    childrenByParent={childrenByParent}
                    canEdit={canEdit}
                    offeringId={offerings[0]?.id ?? 0}
                    sortable={canDrag}
                    onDelete={onDeleteModule}
                    onReorder={onReorder}
                    onAddModule={onAddModule}
                    onOpenBrowser={setBrowser}
                    onCopyContent={() => setCopyPanel({})}
                    onCopyModule={(mid) => setCopyPanel({ moduleId: mid })}
                  />
                        ))}
    </div>

</SortableContext>
          </DndContext>
        </div>
      )}

      {canEdit && browser === 'lor' && (
        <LearningObjectBrowser
          open
          onClose={() => setBrowser(null)}
          modules={modules}
        />
      )}
      {canEdit && copyPanel && (
        <CopyContentPanel
          open
          onClose={() => setCopyPanel(null)}
          targetCourseId={courseId}
          initialSourceCourseId={copyPanel.moduleId ? courseId : undefined}
          initialModuleId={copyPanel.moduleId}
        />
      )}
      {canEdit && browser === 'collection' && (
        <ContentCollectionBrowser
          open
          onClose={() => setBrowser(null)}
          courseId={courseId}
          modules={modules}
        />
      )}

      {canEdit && showAiGenerate && (
        <AiGenerateDrawer
          open
          mode="course"
          courseId={courseId}
          courseOfferings={offerings.map((off) => ({
            id: off.id,
            label:
              [off.course_code, off.course_title].filter(Boolean).join(' · ') +
              (off.section ? ` — ${t('aiOps.picker.section', { section: off.section })}` : '') +
              (off.term_name ? ` (${off.term_name})` : ''),
          }))}
          initialOfferingId={offerings[0]?.id ?? null}
          onClose={() => setShowAiGenerate(false)}
        />
      )}

      {/* Staff-only: offerings & course tools (authoring surfaces). The
          learner view stays the clean §4 content list. */}
      {canEdit && (
        <div className="mt-8 border-t border-neutral-200 pt-4">
          <button
            onClick={() => setShowOfferings(!showOfferings)}
            aria-expanded={showOfferings}
            className="flex items-center gap-2 text-sm font-semibold text-neutral-700 hover:text-neutral-900 transition-colors"
          >
            <svg
              className={`w-4 h-4 transition-transform ${showOfferings ? 'rotate-90' : ''}`}
              fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
            </svg>
            Offerings &amp; course tools ({offerings.length})
          </button>

          {showOfferings && (
            <div className="mt-4 space-y-3">
              <div>
                <button
                  onClick={onAddOffering}
                  className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
                >
                  + Add Offering
                </button>
              </div>
              {offeringsLoading ? (
                <p className="text-sm text-neutral-500">Loading offerings…</p>
              ) : offerings.length === 0 ? (
                <p className="p-6 text-center text-sm text-neutral-500 bg-white rounded-lg border border-neutral-200">
                  No offerings yet. Create an offering to run this course in a term.
                </p>
              ) : (
                offerings.map((off) => (
                  <OfferingStaffCard key={off.id} offering={off} canEdit={canEdit} />
                ))
              )}
            </div>
          )}

          {/* T-BB-12 — export/archive beside the other course tools. */}
          <div className="mt-6 border-t border-neutral-200 pt-4">
            <h3 className="text-sm font-semibold text-neutral-700 mb-2">Export course</h3>
            <div className="flex flex-wrap items-center gap-2">
              <label htmlFor="course-export-scope" className="sr-only">
                Export scope
              </label>
              <select
                id="course-export-scope"
                value={exportScope}
                onChange={(e) => setExportScope(e.target.value as 'content' | 'archive')}
                disabled={exporting}
                className="input h-9 w-44"
              >
                <option value="content">Content only</option>
                <option value="archive">Content + archive</option>
              </select>
              <button
                onClick={() => downloadExport('json')}
                disabled={exporting}
                className="text-sm px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 disabled:opacity-60 transition-colors"
              >
                Download JSON
              </button>
              <button
                onClick={() => downloadExport('zip')}
                disabled={exporting}
                className="text-sm px-3 py-1.5 border border-neutral-300 rounded-md hover:bg-neutral-50 disabled:opacity-60 transition-colors"
              >
                Download ZIP
              </button>
            </div>
            <p className="text-xs text-neutral-500 mt-1.5">
              A machine-readable copy of this course. The archive scope adds the
              course&apos;s archived history.
            </p>
            {exportError && (
              <p role="alert" className="text-xs text-red-600 mt-1.5">
                {exportError}
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * One draggable module row. `useSortable` supplies the transform that follows
 * the pointer; only the grip is the drag handle, so the card body still
 * expands and its own buttons still take clicks.
 */
function SortableModule({
  mod,
  allModules,
  childrenByParent,
  canEdit,
  offeringId,
  sortable,
  onDelete,
  onReorder,
  onAddModule,
  onOpenBrowser,
  onCopyContent,
  onCopyModule,
}: {
  mod: any;
  allModules: any[];
  childrenByParent: Map<number, any[]>;
  canEdit: boolean;
  offeringId: number;
  sortable: boolean;
  onDelete: (id: number) => void;
  onReorder: (id: number, direction: -1 | 1) => void;
  onAddModule: () => void;
  onOpenBrowser: (browser: 'lor' | 'collection') => void;
  onCopyContent?: () => void;
  onCopyModule?: (moduleId: number) => void;
}) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } =
    useSortable({ id: mod.id, disabled: !sortable });
  return (
    <div
      ref={setNodeRef}
      style={{
        transform: transform ? `translate3d(${transform.x}px, ${transform.y}px, 0)` : undefined,
        transition,
      }}
      className={isDragging ? 'relative z-10 opacity-90' : undefined}
    >
      <ModuleCard
        mod={mod}
        allModules={allModules}
        childrenByParent={childrenByParent}
        canEdit={canEdit}
        offeringId={offeringId}
        onDelete={onDelete}
        onReorder={onReorder}
        onCopyModule={onCopyModule}
        dragHandle={sortable ? { ref: setActivatorNodeRef, attributes, listeners } : undefined}
      />
      {canEdit && (
        <AddDivider onOpen={onAddModule} onOpenBrowser={onOpenBrowser} onCopyContent={onCopyContent} />
      )}
    </div>
  );
}

function ModuleCard({
  mod,
  allModules,
  childrenByParent,
  canEdit,
  offeringId,
  onDelete,
  onReorder,
  onCopyModule,
  dragHandle,
}: {
  mod: any;
  allModules: any[];
  childrenByParent: Map<number, any[]>;
  canEdit: boolean;
  offeringId: number;
  onDelete: (id: number) => void;
  onReorder?: (id: number, direction: -1 | 1) => void;
  onCopyModule?: (moduleId: number) => void;
  dragHandle?: { ref: (node: HTMLElement | null) => void; attributes: any; listeners?: any };
}) {
  const [expanded, setExpanded] = useState(false);
  const [showContentForm, setShowContentForm] = useState(false);
  const [showDocumentEditor, setShowDocumentEditor] = useState(false);
  const [showFolderForm, setShowFolderForm] = useState(false);
  const [showAiConversationForm, setShowAiConversationForm] = useState(false);
  const [showModuleOptions, setShowModuleOptions] = useState(false);
  const childModules = childrenByParent.get(mod.id) ?? [];
  const depth = mod.depth ?? 0;
  const isFolder = mod.container_type === 'folder';
  const [rulesItemId, setRulesItemId] = useState<number | null>(null);
  const [a11yItemId, setA11yItemId] = useState<number | null>(null);
  // A disabled add-on removes its button and dialog (ADR-004).
  const accessibilityEnabled = usePluginEnabled('accessibility');
    const [menuOpen, setMenuOpen] = useState(false);
  const queryClient = useQueryClient();

  const { data: contentItemsResp } = useQuery({
    queryKey: ['content-items', mod.id],
    queryFn: async () => {
      const res = await contentItemsApi.list({ module_id: String(mod.id) });
      return res.data;
    },
    enabled: expanded,
  });
  const contentItems = unpackList(contentItemsResp);

  // §2.2.3 — visibility dropdown persists via PATCH is_published.
  // 2.2 — optimistic: the eye flips immediately, rollback on error.
  const setVisibility = useMutation({
    mutationFn: (visible: boolean) => modulesApi.update(mod.id, { is_published: visible }),
    onMutate: async (visible: boolean) => {
      const key = ['modules', mod.course];
      await queryClient.cancelQueries({ queryKey: key });
      const previous = queryClient.getQueryData(key);
      queryClient.setQueryData(key, (old: any) => {
        if (!old) return old;
        const results = (old.results ?? old).map((m: any) =>
          m.id === mod.id ? { ...m, is_published: visible } : m,
        );
        return Array.isArray(old) ? results : { ...old, results };
      });
      return { previous };
    },
    onError: (_err, _visible, context) => {
      if (context?.previous !== undefined) {
        queryClient.setQueryData(['modules', mod.course], context.previous);
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['modules'] }),
    meta: { toast: { success: 'Module visibility updated.' } },
  });

  const hidden = canEdit && !mod.is_published;

  return (
    <div
      className={`bg-white border rounded-lg ${hidden ? 'border-dashed border-neutral-300' : 'border-neutral-200'}`}
      onKeyDown={(e) => {
        // §2.2.1 — alt+Arrow moves the focused card; order persists.
        if (canEdit && e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown') && onReorder) {
          e.preventDefault();
          onReorder(mod.id, e.key === 'ArrowUp' ? -1 : 1);
        }
      }}
    >
      <div className="w-full flex items-center justify-between px-4 py-3 text-left">
        <div className="flex items-center gap-2 min-w-0">
          {/* §2.2.1 — drag handle: grab and move the row, or focus it and
              press Space then the arrow keys; Alt+Arrow works on the card.
              Without a drag (search active) it is decoration, not a control. */}
          {canEdit && (dragHandle ? (
            <span
              {...dragHandle.attributes}
              ref={dragHandle.ref}
              {...dragHandle.listeners}
              aria-label={`Reorder module ${mod.title}`}
              title="Drag to reorder, or press Alt+Arrow Up/Down"
              className="cursor-grab active:cursor-grabbing touch-none text-neutral-300 hover:text-neutral-500 select-none rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
            >
              ⋮⋮
            </span>
          ) : (
            <span
              aria-hidden="true"
              className="text-neutral-300 select-none"
            >
              ⋮⋮
            </span>
          ))}
          <div
            role="button"
            tabIndex={0}
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                setExpanded(!expanded);
              }
            }}
            className="min-w-0 flex-1 cursor-pointer rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
          >
            <span className="text-sm font-medium text-neutral-900">
              {isFolder ? '📁 ' : `Module ${mod.order}: `}
              {mod.title}
              {isFolder && (
                <span className="ml-2 text-[11px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-500">
                  Folder
                </span>
              )}
              {!isFolder && mod.forced_sequence && (
                <span className="ml-2 text-[11px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-700">
                  Forced sequence
                </span>
              )}
              {!isFolder && mod.progress_tracking_enabled && (
                <span className="ml-2 text-[11px] px-1.5 py-0.5 rounded bg-primary-50 text-primary-700">
                  Progress tracked
                </span>
              )}
            </span>
            {mod.description && (
              <p className="text-xs text-neutral-500 mt-0.5 truncate">{mod.description}</p>
            )}
            {/* §2.2.3 — visibility state under the title; hidden modules stay
                visible to instructors with the "Hidden from students" label. */}
            {canEdit && (
              <span
                className={`inline-flex items-center gap-1 mt-1 text-[11px] px-1.5 py-0.5 rounded ${
                  mod.is_published ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-500'
                }`}
              >
                <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  {mod.is_published ? (
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178z" />
                  ) : (
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M3.98 8.223A10.477 10.477 0 001.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.45 10.45 0 0112 4.5c4.756 0 8.773 3.162 10.065 7.498a10.523 10.523 0 01-4.293 5.774M6.228 6.228L3 3m3.228 3.228l3.65 3.65m7.894 7.894L21 21m-3.228-3.228l-3.65-3.65m0 0a3 3 0 10-4.243-4.243" />
                  )}
                </svg>
                {mod.is_published ? 'Visible to students' : 'Hidden from students'}
              </span>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0 ml-3">
          <span className="text-xs text-neutral-500">{mod.content_count ?? 0} items</span>
          {canEdit && (
            <>
              {/* §2.2.3 — eye/eye-off visibility dropdown */}
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setVisibility.mutate(!mod.is_published);
                }}
                disabled={setVisibility.isPending}
                aria-label={mod.is_published ? `Hide module ${mod.title} from students` : `Show module ${mod.title} to students`}
                title={mod.is_published ? 'Visible to students — click to hide' : 'Hidden from students — click to show'}
                className="p-1.5 rounded text-neutral-500 hover:bg-neutral-100 transition-colors"
              >
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  {mod.is_published ? (
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178zM15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                  ) : (
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M3.98 8.223A10.477 10.477 0 001.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.45 10.45 0 0112 4.5c4.756 0 8.773 3.162 10.065 7.498a10.523 10.523 0 01-4.293 5.774M6.228 6.228L3 3m3.228 3.228l3.65 3.65m7.894 7.894L21 21m-3.228-3.228l-3.65-3.65m0 0a3 3 0 10-4.243-4.243" />
                  )}
                </svg>
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setShowContentForm(true);
                }}
                className="text-xs px-2 py-1 text-primary-600 hover:bg-primary-50 rounded transition-colors"
              >
                + Content
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setShowDocumentEditor(true);
                }}
                className="text-xs px-2 py-1 text-primary-600 hover:bg-primary-50 rounded transition-colors"
              >
                + Document
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setShowFolderForm(true);
                }}
                disabled={depth >= 4}
                title={
                  depth >= 4
                    ? 'Maximum folder nesting depth reached'
                    : 'Create a folder inside this module'
                }
                className="text-xs px-2 py-1 text-primary-600 hover:bg-primary-50 rounded transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
              >
                + Folder
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  setShowAiConversationForm((v) => !v);
                }}
                className="text-xs px-2 py-1 text-primary-600 hover:bg-primary-50 rounded transition-colors"
              >
                + AI Conversation
              </button>
              {/* §2.2.2 — "..." menu: Edit · Copy · Move · Delete */}
              <div className="relative">
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    setMenuOpen((v) => !v);
                  }}
                  aria-label={`Module actions for ${mod.title}`}
                  aria-expanded={menuOpen}
                  className="px-2 py-1 rounded text-neutral-500 hover:bg-neutral-100 transition-colors"
                >
                  ⋯
                </button>
                {menuOpen && (
                  <div className="absolute end-0 top-full mt-1 w-44 bg-white border border-neutral-200 rounded-lg shadow-lg py-1 z-10" role="menu">
                    <button
                      onClick={(e) => { e.stopPropagation(); setMenuOpen(false); setShowModuleOptions(true); }}
                      className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
                      role="menuitem"
                    >
                      Edit / module options
                    </button>
                    <button
                      onClick={(e) => { e.stopPropagation(); setMenuOpen(false); onCopyModule?.(mod.id); }}
                      className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
                      role="menuitem"
                      title="Copy this module into this or another course"
                    >
                      Copy…
                    </button>
                    <div className="border-t border-neutral-100">
                      <button
                        onClick={(e) => { e.stopPropagation(); setMenuOpen(false); onReorder?.(mod.id, -1); }}
                        className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
                        role="menuitem"
                      >
                        Move up
                      </button>
                      <button
                        onClick={(e) => { e.stopPropagation(); setMenuOpen(false); onReorder?.(mod.id, 1); }}
                        className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
                        role="menuitem"
                      >
                        Move down
                      </button>
                    </div>
                    <button
                      onClick={(e) => { e.stopPropagation(); setMenuOpen(false); onDelete(mod.id); }}
                      className="w-full text-start px-3 py-2 text-sm text-red-600 hover:bg-red-50"
                      role="menuitem"
                    >
                      Delete
                    </button>
                  </div>
                )}
              </div>
            </>
          )}
          <svg
            className={`w-4 h-4 text-neutral-500 transition-transform ${expanded ? 'rotate-180' : ''}`}
            fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true"
          >
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
          </svg>
        </div>
      </div>

      {expanded && (
        <div className="border-t border-neutral-100 px-4 py-3 space-y-2">
          {childModules.map((child) => (
            <div key={child.id} className="ml-4">
              <ModuleCard
                mod={child}
                allModules={allModules}
                childrenByParent={childrenByParent}
                canEdit={canEdit}
                offeringId={offeringId}
                onDelete={onDelete}
                onCopyModule={onCopyModule}
              />
            </div>
          ))}
          <ContentItemList
            courseId={mod.course}
            moduleId={mod.id}
            allModules={allModules}
            items={contentItems ?? []}
            canEdit={canEdit}
            offeringId={offeringId}
            onEditRules={(itemId) => setRulesItemId(itemId)}
            onCheckAccessibility={
              accessibilityEnabled ? (itemId: number) => setA11yItemId(itemId) : undefined
            }
          />
          {canEdit && showAiConversationForm && (
            <AiConversationCreateForm
              moduleId={mod.id}
              onCreated={() => {
                setShowAiConversationForm(false);
                queryClient.invalidateQueries({ queryKey: ['content-items'] });
                queryClient.invalidateQueries({ queryKey: ['modules'] });
              }}
              onCancel={() => setShowAiConversationForm(false)}
            />
          )}
          {canEdit && (
            <>
              <CloudStoragePicker
                moduleId={mod.id}
                onAttached={() => {
                  queryClient.invalidateQueries({ queryKey: ['content-items'] });
                  queryClient.invalidateQueries({ queryKey: ['modules'] });
                }}
              />
              <MashupPicker
                moduleId={mod.id}
                onCreated={() => {
                  queryClient.invalidateQueries({ queryKey: ['content-items'] });
                  queryClient.invalidateQueries({ queryKey: ['modules'] });
                }}
              />
            </>
          )}
        </div>
      )}
      {showDocumentEditor && (
        <DocumentEditor
          open
          onClose={() => setShowDocumentEditor(false)}
          courseId={mod.course}
          moduleId={mod.id}
        />
      )}
      <ModuleForm
        open={showFolderForm}
        onClose={() => setShowFolderForm(false)}
        courseId={mod.course}
        parentId={mod.id}
        containerType="folder"
      />
      <ModuleForm
        open={showModuleOptions}
        onClose={() => setShowModuleOptions(false)}
        courseId={mod.course}
        editing={mod}
      />

      <ContentItemForm
        open={showContentForm}
        onClose={() => setShowContentForm(false)}
        moduleId={mod.id}
      />
      {rulesItemId !== null && (
        <AvailabilityRulesEditor
          open
          itemId={rulesItemId}
          itemTitle={
            (contentItems ?? []).find((i) => i.id === rulesItemId)?.title ?? `Item #${rulesItemId}`
          }
          onClose={() => setRulesItemId(null)}
        />
      )}
      {accessibilityEnabled && a11yItemId !== null && (
        <AccessibilityChecker
          open
          itemId={a11yItemId}
          itemTitle={
            (contentItems ?? []).find((i) => i.id === a11yItemId)?.title ?? `Item #${a11yItemId}`
          }
          onClose={() => setA11yItemId(null)}
                    canRunCheck={canEdit}
        />
      )}
    </div>
  );
}

/**
 * §2.1 — the "+" add-divider. Clicking opens the Create menu with entries
 * reconciled to real capabilities: Create module, Copy Content, Content
 * Collection and the Learning Object Repository. Cloud-storage attach
 * lives inside an expanded module (CloudStoragePicker, which needs a
 * target module) and AI course design lives in AI Operations, so neither
 * is repeated here. Content Market has no backing provider in this
 * deployment and renders disabled — omitted state, never faked.
 */
function AddDivider({
  onOpen,
  onOpenBrowser,
  onCopyContent,
}: {
  onOpen: () => void;
  onOpenBrowser?: (browser: 'lor' | 'collection') => void;
  onCopyContent?: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  return (
    <div className="relative my-1 flex items-center gap-2 group">
      <div className="flex-1 border-t border-dashed border-neutral-200 group-hover:border-primary-300 transition-colors" />
      <button
        onClick={() => setMenuOpen((v) => !v)}
        aria-expanded={menuOpen}
        aria-haspopup="menu"
        aria-label="Add content between modules"
        className="w-6 h-6 rounded-full border border-neutral-300 text-neutral-500 text-sm leading-none flex items-center justify-center hover:bg-primary-50 hover:text-primary-700 hover:border-primary-300 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
      >
        +
      </button>
      <div className="flex-1 border-t border-dashed border-neutral-200 group-hover:border-primary-300 transition-colors" />
      {menuOpen && (
        <div className="absolute left-1/2 -translate-x-1/2 top-full mt-1 w-60 bg-white border border-neutral-200 rounded-lg shadow-lg py-1 z-20" role="menu">
          <button
            onClick={() => { setMenuOpen(false); onOpen(); }}
            className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
            role="menuitem"
          >
            Create module
          </button>
          <button
            onClick={() => { setMenuOpen(false); onCopyContent?.(); }}
            className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
            role="menuitem"
            title="Copy modules or items from another course"
          >
            Copy Content
          </button>
          <button
            disabled
            className="w-full text-start px-3 py-2 text-sm text-neutral-400 cursor-not-allowed"
            role="menuitem"
            title="No content-market provider is configured for this deployment"
          >
            Content Market (not available)
          </button>
          <button
            onClick={() => { setMenuOpen(false); onOpenBrowser?.('collection'); }}
            className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
            role="menuitem"
          >
            Content Collection
          </button>
          <button
            onClick={() => { setMenuOpen(false); onOpenBrowser?.('lor'); }}
            className="w-full text-start px-3 py-2 text-sm hover:bg-neutral-50"
            role="menuitem"
          >
            Learning Object Repository
          </button>
        </div>
      )}
    </div>
  );
}

function ContentItemList({
  courseId,
  moduleId,
  allModules,
  items,
  canEdit,
  offeringId,
  onEditRules,
  onCheckAccessibility,
}: {
  courseId: number;
  moduleId: number;
  allModules: any[];
  items: any[];
  canEdit: boolean;
  offeringId: number;
  onEditRules: (itemId: number) => void;
  onCheckAccessibility?: (itemId: number) => void;
}) {
  const [editingDocument, setEditingDocument] = useState<any | null>(null);
  const [viewingItem, setViewingItem] = useState<any | null>(null);
  const [moveTargets, setMoveTargets] = useState<Record<number, number>>({});
  const moveItem = useMutation({
    mutationFn: ({ itemId, targetId }: { itemId: number; targetId: number }) =>
      contentItemMoveApi.move(itemId, targetId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['content-items'] });
      queryClient.invalidateQueries({ queryKey: ['modules'] });
    },
    meta: { toast: { success: 'Item moved.' } },
  });
  const queryClient = useQueryClient();
  // Student progress (completion marking) — staff don't track their own.
  const progressQuery = useQuery({
    queryKey: ['content-progress-course', courseId],
    queryFn: async () => (await contentProgressApi.courseSummary(courseId)).data,
    enabled: !canEdit,
  });
  const progressByItem = new Map(
    (progressQuery.data?.items ?? []).map((row) => [
      row.content_item_id,
      row.status,
    ]),
  );
  const markCompleted = useMutation({
    mutationFn: (itemId: number) => contentProgressApi.markCompleted(itemId),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ['content-progress-course', courseId],
      }),
  });
  const publishOne = useMutation({
    mutationFn: ({ itemId, published }: { itemId: number; published: boolean }) =>
      batchEditApi.apply({
        course_id: courseId,
        item_ids: [itemId],
        action: 'update',
        changes: { is_published: published },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['content-items'] });
      queryClient.invalidateQueries({ queryKey: ['modules'] });
    },
  });

  const [selected, setSelected] = useState<number[]>([]);
  const [shiftDays, setShiftDays] = useState('7');
  // One inline confirm dialog serves both the row Delete and the batch Delete.
  // The confirm calls batchEdit, so there is a single delete path.
  const [deleteTargets, setDeleteTargets] = useState<number[] | null>(null);
  const openItemDeleteDialog = (itemId: number) => {
    if (!canEdit) return;
    setDeleteTargets([itemId]);
  };
  const openBatchDeleteDialog = () => {
    if (selected.length === 0) return;
    setDeleteTargets(selected);
  };
  const cancelItemDelete = () => {
    setDeleteTargets(null);
  };
  // T-BB-01 — one call over many items. The server applies the whole batch in
  // a single transaction, so a refusal leaves every item untouched.
  const batchEdit = useMutation({
    mutationFn: (payload: BatchEditPayload) => batchEditApi.apply(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['content-items'] });
      queryClient.invalidateQueries({ queryKey: ['modules'] });
      setSelected([]);
    },
    meta: {
      toast: {
        success: 'Batch edit applied to the selected items.',
        error: 'The batch edit was refused — nothing was changed.',
      },
    },
  });

  if (items.length === 0) {
    return <p className="text-xs text-neutral-500 py-2">No content items yet.</p>;
  }

  const allSelected = selected.length === items.length;
  const toggleOne = (itemId: number) =>
    setSelected((ids) =>
      ids.includes(itemId) ? ids.filter((id) => id !== itemId) : [...ids, itemId],
    );
  const applyUpdate = (changes: BatchEditPayload['changes']) =>
    batchEdit.mutate({ course_id: courseId, item_ids: selected, action: 'update', changes });
  const applyShift = () => {
    const days = Number(shiftDays);
    if (!Number.isFinite(days) || days === 0) return;
    batchEdit.mutate({
      course_id: courseId,
      item_ids: selected,
      action: 'update',
      shift_days: days,
    });
  };

  return (
    <div className="space-y-1">
      {canEdit && (
        <div className="flex flex-wrap items-center gap-2 pb-2 border-b border-neutral-100">
          <label className="flex items-center gap-1.5 text-xs text-neutral-600">
            <input
              type="checkbox"
              checked={allSelected}
              onChange={(e) => setSelected(e.target.checked ? items.map((i) => i.id) : [])}
              aria-label="Select every content item in this module"
            />
            All
          </label>
          {selected.length > 0 && (
            <>
              <span className="text-xs text-neutral-600" aria-live="polite">
                {selected.length} selected
              </span>
              <button
                onClick={() => applyUpdate({ is_published: true })}
                disabled={batchEdit.isPending}
                className="text-xs px-2 py-1 border border-neutral-300 rounded hover:bg-neutral-50 disabled:opacity-60 transition-colors"
              >
                Publish
              </button>
              <button
                onClick={() => applyUpdate({ is_published: false })}
                disabled={batchEdit.isPending}
                className="text-xs px-2 py-1 border border-neutral-300 rounded hover:bg-neutral-50 disabled:opacity-60 transition-colors"
              >
                Hide
              </button>
              <label className="flex items-center gap-1 text-xs text-neutral-600">
                Shift by
                <input
                  type="number"
                  value={shiftDays}
                  onChange={(e) => setShiftDays(e.target.value)}
                  aria-label="Days to shift release and hide dates"
                  className="input h-7 w-16 text-xs"
                />
                days
              </label>
              <button
                onClick={applyShift}
                disabled={batchEdit.isPending}
                className="text-xs px-2 py-1 border border-neutral-300 rounded hover:bg-neutral-50 disabled:opacity-60 transition-colors"
              >
                Shift dates
              </button>
              <button
                onClick={openBatchDeleteDialog}
                disabled={batchEdit.isPending}
                className="text-xs px-2 py-1 rounded text-red-600 hover:bg-red-50 disabled:opacity-60 transition-colors"
              >
                Delete
              </button>
              <button
                onClick={() => setSelected([])}
                className="text-xs text-neutral-500 hover:text-neutral-700 transition-colors"
              >
                Clear
              </button>
            </>
          )}
        </div>
      )}
      {items.map((item) => (
        <div key={item.id}>
        <div className="flex items-center justify-between py-1.5">
          <div className="flex items-center gap-2 min-w-0">
            {canEdit && (
              <input
                type="checkbox"
                checked={selected.includes(item.id)}
                onChange={() => toggleOne(item.id)}
                aria-label={`Select ${item.title}`}
              />
            )}
            <span className="text-xs text-neutral-500 w-6 shrink-0">{item.order}.</span>
            <button
              type="button"
              onClick={() => setViewingItem(item)}
              className={`text-sm truncate text-left hover:text-primary-700 hover:underline ${
                progressByItem.get(item.id) === 'completed'
                  ? 'text-neutral-400 line-through'
                  : 'text-neutral-700'
              }`}
              aria-label={`Open ${item.title}`}
            >
              {item.title}
            </button>
            {canEdit && item.is_published === false && (
              <span className="text-xs px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 shrink-0">
                Draft — hidden from students
              </span>
            )}
            <span className="text-xs px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-500 shrink-0">
              {item.content_type}
            </span>
            {item.learning_object && (
              <span
                className="text-xs px-1.5 py-0.5 rounded bg-primary-50 text-primary-700 shrink-0"
                title={`Linked to learning object "${item.learning_object_title ?? ''}" v${item.learning_object_version ?? ''} — updates reflect here`}
              >
                LOR link
              </span>
            )}
            {item.knowledge_check_stats &&
              Object.values(item.knowledge_check_stats).map(
                (stats: any, i: number) => (
                  <span
                    key={i}
                    className="text-xs px-1.5 py-0.5 rounded bg-green-50 text-green-700 shrink-0"
                    title="Knowledge check completion"
                  >
                    KC: {stats.students_completed}/{stats.students_attempted}{' '}
                    completed ({stats.attempts} attempts)
                  </span>
                ),
              )}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {(
              <button
                onClick={() => setViewingItem(item)}
                className="text-xs text-primary-600 hover:text-primary-700 transition-colors"
                aria-label={`View ${item.title}`}
              >
                View
              </button>
            )}
            {!canEdit && progressByItem.get(item.id) !== 'completed' && (
              <button
                onClick={() => markCompleted.mutate(item.id)}
                disabled={markCompleted.isPending}
                className="text-xs text-primary-600 hover:text-primary-700 transition-colors disabled:opacity-50"
              >
                Mark complete
              </button>
            )}
            {!canEdit && progressByItem.get(item.id) === 'completed' && (
              <span className="text-xs text-success-700">Completed ✓</span>
            )}
            {canEdit && (
              <button
                onClick={() =>
                  publishOne.mutate({
                    itemId: item.id,
                    published: item.is_published === false,
                  })
                }
                disabled={publishOne.isPending}
                className="text-xs text-primary-600 hover:text-primary-700 transition-colors disabled:opacity-50"
              >
                {item.is_published === false ? 'Publish' : 'Hide'}
              </button>
            )}
            {canEdit && item.content_type === 'ultra_document' && !item.learning_object && (
              <button
                onClick={() => setEditingDocument(item)}
                className="text-xs text-primary-600 hover:text-primary-700 transition-colors"
                aria-label={`Edit document ${item.title}`}
              >
                Edit document
              </button>
            )}
            {canEdit && allModules.length > 1 && (
              <span className="flex items-center gap-1">
                <select
                  className="input h-7 w-32 text-xs py-0"
                  aria-label={`Move ${item.title} to`}
                  value={moveTargets[item.id] ?? ''}
                  onChange={(e) =>
                    setMoveTargets((t) => ({ ...t, [item.id]: Number(e.target.value) }))
                  }
                >
                  <option value="">Move to…</option>
                  {allModules
                    .filter((m) => m.id !== moduleId)
                    .map((m) => (
                      <option key={m.id} value={m.id}>
                        {'— '.repeat(m.depth ?? 0)}
                        {m.container_type === 'folder' ? '📁 ' : ''}
                        {m.title}
                      </option>
                    ))}
                </select>
                <button
                  onClick={() =>
                    moveTargets[item.id] &&
                    moveItem.mutate({ itemId: item.id, targetId: moveTargets[item.id] })
                  }
                  disabled={!moveTargets[item.id] || moveItem.isPending}
                  className="text-xs text-primary-600 hover:text-primary-700 disabled:opacity-40 transition-colors"
                >
                  Move
                </button>
              </span>
            )}
            {onCheckAccessibility && (
              <button
                onClick={() => onCheckAccessibility(item.id)}
                className="text-xs text-primary-600 hover:text-primary-700 transition-colors"
                aria-label={`Accessibility check for ${item.title}`}
              >
                Accessibility
              </button>
            )}
            {canEdit && (
              <>
                <button
                  onClick={() => onEditRules(item.id)}
                  className="text-xs text-primary-600 hover:text-primary-700 transition-colors"
                  aria-label={`Availability rules for ${item.title}`}
                >
                  Rules
                </button>
                <button
                  onClick={() => openItemDeleteDialog(item.id)}
                  className="text-xs text-red-500 hover:text-red-700 transition-colors"
                  aria-label={`Delete ${item.title}`}
                >
                  Delete
                </button>
              </>
            )}
          </div>
        </div>
        {item.content_type === 'ai_conversation' && offeringId > 0 && (
          <div className="ml-6 mb-2 space-y-2">
            <AiConversationChat offeringId={offeringId} itemId={item.id} title={item.title} />
            {canEdit && (
              <AiConversationReviewPanel offeringId={offeringId} itemId={item.id} />
            )}
          </div>
        )}
        </div>
      ))}
      <Modal
        open={deleteTargets !== null && canEdit}
        onClose={cancelItemDelete}
        title={
          deleteTargets && deleteTargets.length > 1 ? 'Delete content items' : 'Delete content item'
        }
      >
        <p className="text-sm text-neutral-700 mb-4">
          {deleteTargets && deleteTargets.length > 1
            ? `Delete ${deleteTargets.length} content items? This cannot be undone.`
            : 'Are you sure you want to delete this content item? This cannot be undone.'}
        </p>
        <div className="flex justify-end gap-2">
          <button
            onClick={cancelItemDelete}
            disabled={batchEdit.isPending}
            className="text-sm px-3 py-1.5 border border-neutral-300 rounded hover:bg-neutral-50 disabled:opacity-60 transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={() => {
              if (deleteTargets !== null) {
                batchEdit.mutate({
                  course_id: courseId,
                  item_ids: deleteTargets,
                  action: 'delete',
                  confirm_delete: true,
                });
                setDeleteTargets(null);
              }
            }}
            disabled={batchEdit.isPending || deleteTargets === null}
            className="text-sm px-3 py-1.5 bg-red-600 text-white rounded hover:bg-red-700 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
          >
            Delete item
          </button>
        </div>
      </Modal>
      {editingDocument && (
        <DocumentEditor
          open
          onClose={() => setEditingDocument(null)}
          courseId={courseId}
          moduleId={moduleId}
          item={editingDocument}
        />
      )}
      <ContentItemViewer
        open={!!viewingItem}
        onClose={() => setViewingItem(null)}
        itemId={viewingItem?.id ?? null}
        onNavigate={(itemId) => {
          const next = items.find((i) => i.id === itemId);
          if (next) setViewingItem(next);
        }}
      />
    </div>
  );
}

// ── §3 tab contents ─────────────────────────────────────────────────

function AnnouncementsTab({
  announcements,
  isLoading,
  canEdit,
  courseId,
  offeringId,
}: {
  announcements: any[];
  isLoading: boolean;
  canEdit: boolean;
  courseId: number;
  offeringId: number;
}) {
  const queryClient = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [isPinned, setIsPinned] = useState(false);
  const [publishNow, setPublishNow] = useState(true);

  const create = useMutation({
    mutationFn: () =>
      announcementsApi.create({
        title: title.trim(),
        body: body.trim(),
        tenant_wide: false,
        course_offering: offeringId,
        is_pinned: isPinned,
        is_published: publishNow,
        publish_at: null,
      } as any),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['course-announcements', courseId] });
      queryClient.invalidateQueries({ queryKey: ['announcements'] });
      setTitle('');
      setBody('');
      setIsPinned(false);
      setShowForm(false);
    },
    meta: { toast: { success: 'Announcement posted.' } },
  });

  const isNew = (iso: string | null) => {
    if (!iso) return false;
    return Date.now() - new Date(iso).getTime() < 7 * 24 * 3600 * 1000;
  };

  return (
    <div className="space-y-3">
      {canEdit && !showForm && (
        <div className="flex justify-end">
          <button
            onClick={() => setShowForm(true)}
            disabled={!offeringId}
            className="rounded bg-primary-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-primary-800 disabled:opacity-50"
          >
            + New announcement
          </button>
        </div>
      )}
      {canEdit && showForm && (
        <form
          className="space-y-3 rounded-lg border border-neutral-200 bg-white p-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (title.trim() && body.trim()) create.mutate();
          }}
        >
          <label className="block text-sm font-medium text-neutral-700">
            Title *
            <input
              className="input mt-1"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              required
            />
          </label>
          <label className="block text-sm font-medium text-neutral-700">
            Body *
            <textarea
              className="input mt-1"
              rows={4}
              value={body}
              onChange={(e) => setBody(e.target.value)}
              required
            />
          </label>
          <div className="flex flex-wrap gap-4 text-sm text-neutral-700">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={publishNow}
                onChange={(e) => setPublishNow(e.target.checked)}
              />
              Publish now (uncheck to save as draft)
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={isPinned}
                onChange={(e) => setIsPinned(e.target.checked)}
              />
              Pin
            </label>
          </div>
          {create.isError && (
            <p className="text-xs text-red-600">
              Could not post the announcement.
            </p>
          )}
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={create.isPending || !title.trim() || !body.trim()}
              className="rounded bg-primary-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-primary-800 disabled:opacity-50"
            >
              {publishNow ? 'Post announcement' : 'Save draft'}
            </button>
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="rounded border border-neutral-300 px-3 py-1.5 text-sm text-neutral-700 hover:bg-neutral-100"
            >
              Cancel
            </button>
          </div>
        </form>
      )}
      {isLoading ? (
        <p className="text-sm text-neutral-500">Loading announcements…</p>
      ) : announcements.length === 0 ? (
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">
            No announcements have been posted for this course yet.
          </p>
        </div>
      ) : (
        announcements.map((a) => (
          <article key={a.id} className="bg-white border border-neutral-200 rounded-lg p-4">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-sm font-semibold text-neutral-900">{a.title}</h3>
              {a.is_pinned && (
                <span className="text-xs px-1.5 py-0.5 rounded bg-amber-100 text-amber-800">Pinned</span>
              )}
              {a.is_published === false && (
                <span className="text-xs px-1.5 py-0.5 rounded bg-amber-100 text-amber-800">Draft</span>
              )}
              {isNew(a.published_at ?? a.created_at) && (
                <span className="text-xs px-1.5 py-0.5 rounded bg-primary-100 text-primary-700 font-semibold">
                  New
                </span>
              )}
            </div>
            <p className="text-sm text-neutral-600 mt-1.5 whitespace-pre-line">{a.body}</p>
            <p className="text-xs text-neutral-400 mt-2">
              {a.author_name} · {new Date(a.published_at ?? a.created_at).toLocaleDateString()}
            </p>
          </article>
        ))
      )}
    </div>
  );
}

function GradebookTab({
  offerings,
  canGrade,
}: {
  offerings: CourseOffering[];
  canGrade: boolean;
}) {
  // Scoped to the opened course: the offerings passed in are this course's,
  // and Gradebook is told not to fetch the tenant's full list. Students see
  // their own grades, course staff the full grid (COURSE-DETAIL-VIEW-SPEC
  // §3.4) — decided by the course's own `viewer.is_staff`, not by user.role.
  if (offerings.length === 0) {
    return (
      <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
        <p className="text-sm text-neutral-500">
          Grades appear once this course is running in an offering.
        </p>
      </div>
    );
  }
  return <Gradebook offerings={offerings} canGrade={canGrade} />;
}

function GroupsTab({ offerings, isStaff }: { offerings: CourseOffering[]; isStaff: boolean }) {
  if (offerings.length === 0) {
    return (
      <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
        <p className="text-sm text-neutral-500">Groups become available once the course has an offering.</p>
      </div>
    );
  }
  return (
    <div className="space-y-4">
      {offerings.map((off) => (
        <section key={off.id}>
          <h3 className="text-sm font-semibold text-neutral-700 mb-2">
            Section {off.section} · {off.term_name}
          </h3>
          <Groups offeringId={off.id} isStaff={isStaff} isStudent={!isStaff} />
        </section>
      ))}
    </div>
  );
}

// ── §5 Right sidebar ────────────────────────────────────────────────

function RightSidebar({
  course,
  offerings,
  onMessage,
  canEdit,
  onEditCourse,
  onOpenDisplaySettings,
  onAddOffering,
}: {
  course: any;
  offerings: CourseOffering[];
  onMessage: (userId: number, name: string, offeringId: number) => void;
  canEdit: boolean;
  onEditCourse: () => void;
  onOpenDisplaySettings: () => void;
  onAddOffering: () => void;
}) {
  const { t } = useTranslation();
  const [openDetail, setOpenDetail] = useState<
    null | 'roster' | 'description' | 'attendance' | 'tools' | 'questionBanks' | 'exceptions'
  >(null);
  const primaryOffering = offerings[0];

  const closeDetail = () => setOpenDetail(null);

  return (
    <aside className="space-y-6 min-w-0">
      {/* §5.1 Course Faculty */}
      <section className="bg-white border border-neutral-200 rounded-lg p-4" aria-labelledby="faculty-heading">
        <h2 id="faculty-heading" className="text-sm font-semibold text-neutral-900 mb-3">
          {t('courseDetail.faculty.title')}
        </h2>
        <FacultyList primaryOffering={primaryOffering} onMessage={onMessage} />
      </section>

      {/* §5.2 Details & Actions */}
      <section className="bg-white border border-neutral-200 rounded-lg p-4" aria-labelledby="details-heading">
        <h2 id="details-heading" className="text-sm font-semibold text-neutral-900 mb-3">
          {t('courseDetail.details.title')}
        </h2>
        <ul className="divide-y divide-neutral-100">
          <DetailActionRow
            icon={<UsersIcon />}
            title={t('courseDetail.details.rosterTitle')}
            actionText={t(
              canEdit
                ? 'courseDetail.details.rosterActionStaff'
                : 'courseDetail.details.rosterActionLearner',
            )}
            onClick={() => setOpenDetail('roster')}
          />
          <DetailActionRow
            icon={<BookIcon />}
            title={t('courseDetail.details.descriptionTitle')}
            actionText={t('courseDetail.details.descriptionAction')}
            onClick={() => setOpenDetail('description')}
          />
          {/* §3 — instructor-only entries */}
          {canEdit && (
            <DetailActionRow
              icon={<ImageIcon />}
              title={t('courseDetail.details.imageTitle')}
              actionText={t('courseDetail.details.imageAction')}
              onClick={onOpenDisplaySettings}
            />
          )}
          <DetailActionRow
            icon={<CheckIcon />}
            title={t('courseDetail.details.attendanceTitle')}
            actionText={t(
              canEdit
                ? 'courseDetail.details.attendanceActionStaff'
                : 'courseDetail.details.attendanceActionLearner',
            )}
            onClick={() => setOpenDetail('attendance')}
          />
          <DetailActionRow
            icon={<ToolsIcon />}
            title={t('courseDetail.details.toolsTitle')}
            actionText={t('courseDetail.details.toolsAction')}
            onClick={() => setOpenDetail('tools')}
          />
          {canEdit && (
            <DetailActionRow
              icon={<BankIcon />}
              title={t('courseDetail.details.banksTitle')}
              actionText={t('courseDetail.details.banksAction')}
              onClick={() => setOpenDetail('questionBanks')}
            />
          )}
          {canEdit && (
            <DetailActionRow
              icon={<ExceptionIcon />}
              title={t('courseDetail.details.exceptionsTitle')}
              actionText={t('courseDetail.details.exceptionsAction')}
              onClick={() => setOpenDetail('exceptions')}
            />
          )}
        </ul>
        {canEdit && (
          <SetupChecklist offerings={offerings} onAddSchedule={onAddOffering} />
        )}
        {canEdit && (
          <button
            onClick={onEditCourse}
            className="mt-3 text-xs font-medium text-primary-600 hover:text-primary-700 transition-colors"
          >
            {t('courseDetail.details.editSettings')}
          </button>
        )}
      </section>

      {/* §5.1/5.2 — nested detail dialogs INSIDE the course overlay */}
      <RosterDialog open={openDetail === 'roster'} onClose={closeDetail} offerings={offerings} canEdit={canEdit} />
      <DescriptionDialog open={openDetail === 'description'} onClose={closeDetail} course={course} />
      <AttendanceDialog
        open={openDetail === 'attendance'}
        onClose={closeDetail}
        offerings={offerings}
        canEdit={canEdit}
      />
      <ToolsDialog open={openDetail === 'tools'} onClose={closeDetail} offerings={offerings} canEdit={canEdit} />
      {canEdit && (
        <QuestionBanksDialog
          open={openDetail === 'questionBanks'}
          onClose={closeDetail}
          courseTitle={course.title}
          offeringId={primaryOffering?.id ?? null}
        />
      )}
      {canEdit && (
        <ExceptionsDialog
          open={openDetail === 'exceptions'}
          onClose={closeDetail}
          offerings={offerings}
        />
      )}
    </aside>
  );
}

function FacultyList({ primaryOffering, onMessage }: { primaryOffering?: CourseOffering; onMessage: (userId: number, name: string, offeringId: number) => void }) {
  const { t } = useTranslation();
  const { data: assignmentsResp, isLoading } = useQuery({
    queryKey: ['teaching-assignments', primaryOffering?.id, 'sidebar'],
    queryFn: async () => {
      const res = await teachingApi.listAssignments({ offering: String(primaryOffering!.id) });
      return res.data;
    },
    enabled: !!primaryOffering,
  });
  const assignments = unpackList<TeachingAssignment>(assignmentsResp);

  const instructorName = primaryOffering?.instructor_name;

  if (!primaryOffering) {
    return (
      <p className="text-xs text-neutral-400">
        {t('courseDetail.faculty.emptyOffering')}
      </p>
    );
  }

  return (
    <ul className="space-y-2">
      {instructorName && (
        <li className="flex items-center gap-2.5">
          <Avatar src={null} firstName={instructorName.split(' ')[0] ?? ''} lastName={instructorName.split(' ').slice(1).join(' ')} userId={primaryOffering.instructor ?? 0} size="sm" />
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-neutral-900 truncate">{instructorName}</p>
            <span className="inline-flex items-center px-1.5 py-0.5 mt-0.5 rounded text-[10px] font-semibold tracking-wide bg-primary-50 text-primary-700">
              {t('courseDetail.faculty.instructor')}
            </span>
          </div>
          <button
            onClick={() =>
              primaryOffering.instructor &&
              onMessage(primaryOffering.instructor, instructorName, primaryOffering.id)
            }
            disabled={!primaryOffering.instructor}
            className="p-1.5 rounded-md text-neutral-500 hover:text-primary-700 hover:bg-primary-50 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 disabled:opacity-40"
            aria-label={t('courseDetail.faculty.message', { name: instructorName })}
            title={t('courseDetail.faculty.message', { name: instructorName })}
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M8 10h8m-8 4h5m3 5l4 3v-4.5a2.5 2.5 0 002-2.5v-7A2.5 2.5 0 0019.5 5h-15A2.5 2.5 0 002 7.5v7A2.5 2.5 0 004.5 17H7l1 3z"
              />
            </svg>
          </button>
        </li>
      )}
      {isLoading && (
        <li className="text-xs text-neutral-400">{t('courseDetail.faculty.loading')}</li>
      )}
      {assignments
        .filter((a) => a.user_name !== instructorName)
        .map((a) => (
          <li key={a.id} className="flex items-center gap-2.5">
            <Avatar src={a.avatar_url} firstName={a.user_name.split(' ')[0] ?? ''} lastName={a.user_name.split(' ').slice(1).join(' ')} userId={a.user} size="sm" />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-neutral-900 truncate">{a.user_name}</p>
              <span className="inline-flex items-center px-1.5 py-0.5 mt-0.5 rounded text-[10px] font-semibold tracking-wide uppercase bg-neutral-100 text-neutral-600">
                {a.role_display}
              </span>
            </div>
            <button
              onClick={() => onMessage(a.user, a.user_name, primaryOffering.id)}
              className="p-1.5 rounded-md text-neutral-500 hover:text-primary-700 hover:bg-primary-50 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
              aria-label={t('courseDetail.faculty.message', { name: a.user_name })}
              title={t('courseDetail.faculty.message', { name: a.user_name })}
            >
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M8 10h8m-8 4h5m3 5l4 3v-4.5a2.5 2.5 0 002-2.5v-7A2.5 2.5 0 0019.5 5h-15A2.5 2.5 0 002 7.5v7A2.5 2.5 0 004.5 17H7l1 3z"
                />
              </svg>
            </button>
          </li>
        ))}
      {!instructorName && assignments.length === 0 && !isLoading && (
        <li className="text-xs text-neutral-400">{t('courseDetail.faculty.empty')}</li>
      )}
    </ul>
  );
}

function DetailActionRow({
  icon,
  title,
  actionText,
  onClick,
}: {
  icon: React.ReactNode;
  title: string;
  actionText: string;
  onClick: () => void;
}) {
  return (
    <li className="flex items-center gap-3 py-2.5">
      <span className="text-neutral-400 shrink-0">{icon}</span>
      <div className="min-w-0">
        <p className="text-sm font-medium text-neutral-900">{title}</p>
        <button
          onClick={onClick}
          className="text-xs text-primary-600 hover:text-primary-700 hover:underline transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 rounded"
        >
          {actionText}
        </button>
      </div>
    </li>
  );
}

// ── Sidebar action icons ──────────────────────────────────────────

function UsersIcon() {
  return (
    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z" />
    </svg>
  );
}

function BookIcon() {
  return (
    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.247m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.247" />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" />
    </svg>
  );
}

function ToolsIcon() {
  return (
    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.247m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.247" />
    </svg>
  );
}

function ImageIcon() {
  return (
    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M2.25 15.75l5.159-5.159a2.25 2.25 0 013.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 013.182 0l2.909 2.909M18 6h.008v.008H18V6zm2.25 12H3.75A1.5 1.5 0 012.25 16.5V7.5A1.5 1.5 0 013.75 6h16.5A1.5 1.5 0 0121.75 7.5v9a1.5 1.5 0 01-1.5 1.5z" />
    </svg>
  );
}

function BankIcon() {
  return (
    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M9 12h3.75M9 15h3.75M9 18h3.75m3 .75H18a2.25 2.25 0 002.25-2.25V6.108c0-1.135-.845-2.098-1.976-2.192a48.424 48.424 0 00-1.123-.08m-5.801 0c-.065.21-.1.433-.1.664 0 .414.336.75.75.75h4.5a.75.75 0 00.75-.75 2.25 2.25 0 00-.1-.664m-5.8 0A2.251 2.251 0 0113.5 2.25H15c1.012 0 1.867.668 2.15 1.586m-5.8 0c-.376.023-.75.05-1.124.08C9.095 4.01 8.25 4.973 8.25 6.108V8.25m0 0H4.875c-.621 0-1.125.504-1.125 1.125v11.25c0 .621.504 1.125 1.125 1.125h9.75c.621 0 1.125-.504 1.125-1.125V9.375c0-.621-.504-1.125-1.125-1.125H8.25z" />
    </svg>
  );
}

function ExceptionIcon() {
  return (
    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M12 9v3.75m-9.303 3.376C8.149 20.45 10.945 21.368 12 21.368c1.055 0 3.851-.917 9.303-5.242C21.782 15.743 22 15.093 22 14.38v-2.137c0-1.145-.784-2.138-1.915-2.416A48.228 48.228 0 0012 8.25c-2.86 0-5.653.533-8.085 1.277C2.784 9.805 2 10.798 2 11.943v2.137c0 .713.218 1.363.697 1.746z" />
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M12 15h.008v.008H12V15zm0-2.25h.008v.008H12v-.008zM3.75 6a9 9 0 0116.5 0" />
    </svg>
  );
}

function CalendarPlusIcon() {
  return (
    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 012.25-2.25h13.5A2.25 2.25 0 0121 7.5v11.25m-18 0A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75m-18 0v-7.5A2.25 2.25 0 015.25 9h13.5A2.25 2.25 0 0021 11.25v7.5M12 11.625v5.25m-2.625-2.625h5.25" />
    </svg>
  );
}

// §3 setup checklist — Add course schedule + Skip (instructor only).
function SetupChecklist({
  offerings,
  onAddSchedule,
}: {
  offerings: CourseOffering[];
  onAddSchedule: () => void;
}) {
  const { t } = useTranslation();
  const primaryOffering = offerings[0];
  const hasSchedule = !!primaryOffering?.schedule_days;
  const [dismissed, setDismissed] = useState(() => {
    try {
      return sessionStorage.getItem('setup-checklist-skip') === '1';
    } catch {
      return false;
    }
  });

  // §3 rule 2 — disappears once a schedule exists or the instructor skips.
  if (!primaryOffering || hasSchedule || dismissed) return null;

  const skip = () => {
    try {
      sessionStorage.setItem('setup-checklist-skip', '1');
    } catch {
      // storage unavailable — dismissal is per-render then
    }
    setDismissed(true);
  };

  return (
    <div className="mt-3 border border-primary-200 bg-primary-50/60 rounded-lg p-3">
      <p className="text-xs font-semibold text-neutral-900 mb-1">
        {t('courseDetail.setup.title')}
      </p>
      <p className="text-xs text-neutral-600 mb-2">{t('courseDetail.setup.body')}</p>
      <div className="flex items-center gap-2">
        <button
          onClick={onAddSchedule}
          className="inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
        >
          <CalendarPlusIcon />
          {t('courseDetail.setup.addSchedule')}
        </button>
        <button
          onClick={skip}
          className="inline-flex items-center gap-1 text-xs text-neutral-500 hover:text-neutral-700 transition-colors"
        >
          {t('courseDetail.setup.skip')}
        </button>
      </div>
    </div>
  );
}

// ── §5.2 detail dialogs (nested inside the course overlay) ──────────

function RosterDialog({
  open,
  onClose,
  offerings,
  canEdit,
}: {
  open: boolean;
  onClose: () => void;
  offerings: CourseOffering[];
  canEdit: boolean;
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const offeringId = offerings[0]?.id;

  const { data: enrollmentsResp, isLoading } = useQuery({
    queryKey: ['roster', offeringId],
    queryFn: async () => {
      const res = await enrollmentsApi.list({ offering_id: String(offeringId!) });
      return res.data;
    },
    enabled: open && !!offeringId,
  });
  const enrollments = unpackList(enrollmentsResp);
  const q = search.trim().toLowerCase();
  const filtered = q
    ? enrollments.filter((e) => e.student_name.toLowerCase().includes(q))
    : enrollments;

  return (
    <Modal open={open} onClose={onClose} title={t('courseDetail.dialogs.roster.title')}>
      {offerings.length === 0 ? (
        <p className="text-sm text-neutral-500">{t('courseDetail.dialogs.roster.noOffering')}</p>
      ) : (
        <>
          {canEdit && offerings[0]?.roster_visible_to_students !== undefined && (
            <p className="text-xs text-neutral-500 mb-2">
              {t('courseDetail.dialogs.roster.visibilityLabel')}{' '}
              <span className="font-medium">
                {offerings[0].roster_visible_to_students
                  ? t('courseDetail.dialogs.roster.visibilityVisible')
                  : t('courseDetail.dialogs.roster.visibilityHidden')}
              </span>
              {t('courseDetail.dialogs.roster.visibilityHint')}
            </p>
          )}
          <label htmlFor="roster-search" className="sr-only">
            {t('courseDetail.dialogs.roster.searchLabel')}
          </label>
          <input
            id="roster-search"
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t('courseDetail.dialogs.roster.searchPlaceholder')}
            className="input mb-3"
          />
          {isLoading ? (
            <p className="text-sm text-neutral-500">{t('courseDetail.dialogs.roster.loading')}</p>
          ) : filtered.length === 0 ? (
            <p className="text-sm text-neutral-500">{t('courseDetail.dialogs.roster.empty')}</p>
          ) : (
            <ul className="divide-y divide-neutral-100 max-h-80 overflow-y-auto" aria-live="polite">
              {filtered.map((e) => (
                <li key={e.id} className="flex items-center gap-3 py-2">
                  <Avatar src={e.avatar_url} firstName={e.student_name.split(' ')[0] ?? ''} lastName={e.student_name.split(' ').slice(1).join(' ')} userId={e.student} size="xs" />
                  <span className="text-sm text-neutral-900 flex-1 truncate">{e.student_name}</span>
                  <span
                    className={`text-xs px-2 py-0.5 rounded-full ${
                      e.status === 'active'
                        ? 'bg-green-50 text-green-700'
                        : 'bg-neutral-100 text-neutral-600'
                    }`}
                  >
                    {e.status}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Modal>
  );
}

function DescriptionDialog({
  open,
  onClose,
  course,
}: {
  open: boolean;
  onClose: () => void;
  course: any;
}) {
  const { t } = useTranslation();
  return (
    <Modal open={open} onClose={onClose} title={t('courseDetail.dialogs.description.title')}>
      <dl className="space-y-4">
        <div>
          <dt className="text-xs font-medium text-neutral-500 uppercase tracking-wide">
            {t('courseDetail.dialogs.description.descriptionLabel')}
          </dt>
          <dd className="mt-1 text-sm text-neutral-900 whitespace-pre-line">{course.description || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-medium text-neutral-500 uppercase tracking-wide">
            {t('courseDetail.dialogs.description.objectivesLabel')}
          </dt>
          <dd className="mt-1 text-sm text-neutral-900 whitespace-pre-line">{course.learning_objectives || '—'}</dd>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div>
            <dt className="text-xs font-medium text-neutral-500 uppercase tracking-wide">
              {t('courseDetail.dialogs.description.creditsLabel')}
            </dt>
            <dd className="mt-1 text-sm text-neutral-900">{course.credits}</dd>
          </div>
          <div>
            <dt className="text-xs font-medium text-neutral-500 uppercase tracking-wide">
              {t('courseDetail.dialogs.description.levelLabel')}
            </dt>
            <dd className="mt-1 text-sm text-neutral-900">{course.level}</dd>
          </div>
        </div>
      </dl>
    </Modal>
  );
}

function AttendanceDialog({
  open,
  onClose,
  offerings,
  canEdit,
}: {
  open: boolean;
  onClose: () => void;
  offerings: CourseOffering[];
  canEdit: boolean;
}) {
  const { t } = useTranslation();
  return (
    <Modal open={open} onClose={onClose} title={t('courseDetail.dialogs.attendance.title')}>
      {offerings.length === 0 ? (
        <p className="text-sm text-neutral-500">
          {t('courseDetail.dialogs.attendance.noOffering')}
        </p>
      ) : canEdit ? (
        <div className="space-y-4">
          {offerings.map((off) => (
            <div key={off.id}>
              <p className="text-xs text-neutral-500 mb-1">
                {t('courseDetail.dialogs.sectionMeta', {
                  section: off.section,
                  term: off.term_name ?? '',
                })}
              </p>
              <Attendance offeringId={off.id} canManage />
            </div>
          ))}
        </div>
      ) : (
        <p className="text-sm text-neutral-500">
          {t('courseDetail.dialogs.attendance.learnerNote')}
        </p>
      )}
    </Modal>
  );
}

function ToolsDialog({
  open,
  onClose,
  offerings,
  canEdit,
}: {
  open: boolean;
  onClose: () => void;
  offerings: CourseOffering[];
  canEdit: boolean;
}) {
  const { t } = useTranslation();
  return (
    <Modal open={open} onClose={onClose} title={t('courseDetail.dialogs.tools.title')}>
      {offerings.length === 0 ? (
        <p className="text-sm text-neutral-500">{t('courseDetail.dialogs.tools.noOffering')}</p>
      ) : (
        <div className="space-y-4">
          {offerings.map((off) => (
            <div key={off.id}>
              <p className="text-xs text-neutral-500 mb-1.5">
                {t('courseDetail.dialogs.sectionMeta', {
                  section: off.section,
                  term: off.term_name ?? '',
                })}
              </p>
              <LtiLaunchButtons offeringId={off.id} canEdit={canEdit} />
            </div>
          ))}
          <p className="text-xs text-neutral-400 border-t border-neutral-100 pt-3">
            {t('courseDetail.dialogs.tools.institutionNote')}
          </p>
        </div>
      )}
    </Modal>
  );
}

// ── Staff: per-offering management card (Content tab, collapsed) ────

function OfferingStaffCard({ offering, canEdit }: { offering: CourseOffering; canEdit: boolean }) {
  return (
    <div className="bg-white border border-neutral-200 rounded-lg overflow-hidden">
      <div className="px-4 py-3 flex items-center justify-between">
        <div>
          <span className="text-sm font-medium text-neutral-900">Section {offering.section}</span>
          <span className="text-sm text-neutral-500 ml-3">{offering.term_name}</span>
          <span
            className={`text-xs ml-3 px-2 py-0.5 rounded-full ${
              offering.status === 'open'
                ? 'bg-green-50 text-green-700'
                : offering.status === 'draft'
                  ? 'bg-yellow-50 text-yellow-700'
                  : 'bg-neutral-100 text-neutral-600'
            }`}
          >
            {offering.status}
          </span>
        </div>
        <div className="flex items-center gap-4">
          <CapacityBar count={offering.enrollment_count} capacity={offering.capacity} />
          {canEdit && <CopyOfferingButton offering={offering} />}
        </div>
      </div>
      <div className="border-t border-neutral-100 px-4 py-2 bg-neutral-50/50 space-y-2">
        <LtiLaunchButtons offeringId={offering.id} canEdit={canEdit} />
        <TeachingStaff offeringId={offering.id} canManage={canEdit} />
        <ProgressReport offeringId={offering.id} canView={canEdit} />
        <Attendance offeringId={offering.id} canManage={canEdit} />
        <Groups offeringId={offering.id} isStaff={canEdit} isStudent={false} />
        <ActivityReport offeringId={offering.id} canView={canEdit} />
        <ScormManager courseId={offering.course} offeringId={offering.id} />
        <ExceptionsPanel offeringId={offering.id} />
      </div>
    </div>
  );
}

// ── Load/error shell ────────────────────────────────────────────────

function LoadError({
  title,
  message,
  onRetry,
  onClose,
}: {
  title: string;
  message: string;
  onRetry?: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-start justify-center pt-[10vh]" role="alertdialog" aria-modal="true" aria-label={title}>
      <div className="bg-white rounded-xl shadow-xl w-full max-w-md mx-4 p-6">
        <div className="flex items-center gap-3 mb-3">
          <button
            type="button"
            onClick={onClose}
            aria-label={t('courseDetail.closeView')}
            className="text-neutral-500 hover:text-neutral-700 transition-colors p-1 rounded-md hover:bg-neutral-100"
          >
            <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
          <h2 className="text-lg font-semibold text-neutral-900">{title}</h2>
        </div>
        <p className="text-sm text-neutral-600 mb-4">{message}</p>
        <div className="flex justify-end gap-2">
          {onRetry && (
            <button
              onClick={onRetry}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors"
            >
              {t('courseDetail.errors.retry')}
            </button>
          )}
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            {t('courseDetail.errors.goBack')}
          </button>
        </div>
      </div>
    </div>
  );
}

function ModuleCardSkeleton() {
  return (
    <div className="bg-white border border-neutral-200 rounded-lg px-4 py-3 animate-pulse" aria-hidden="true">
      <div className="flex items-center justify-between">
        <div className="h-4 bg-neutral-200 rounded w-1/3" />
        <div className="h-4 bg-neutral-100 rounded w-16" />
      </div>
      <div className="h-3 bg-neutral-100 rounded w-2/3 mt-2" />
    </div>
  );
}

// ── Forms (unchanged behavior; Modals now show ✕ top-left) ──────────

function ModuleForm({
  open,
  onClose,
  courseId,
  parentId,
  containerType: initialContainerType,
  editing,
}: {
  open: boolean;
  onClose: () => void;
  courseId: number;
  /** Create inside this module/folder (folder creation, B10). */
  parentId?: number;
  containerType?: 'folder' | 'learning_module';
  /** Existing module to edit, incl. module options (B9/B12). */
  editing?: any | null;
}) {
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [order, setOrder] = useState(1);
  const [containerType, setContainerType] = useState<'folder' | 'learning_module'>(
    initialContainerType ?? 'learning_module',
  );
  const [forcedSequence, setForcedSequence] = useState(false);
  const [progressTracking, setProgressTracking] = useState(false);
  const [isPublished, setIsPublished] = useState(false);
  const queryClient = useQueryClient();

  // Seed the form each time it opens (create vs edit vs folder).
  const [seededFor, setSeededFor] = useState<string>('');
  const seedKey = open ? `${editing?.id ?? 'new'}-${parentId ?? ''}` : '';
  if (open && seededFor !== seedKey) {
    setSeededFor(seedKey);
    setTitle(editing?.title ?? '');
    setDescription(editing?.description ?? '');
    setOrder(editing?.order ?? 1);
    setContainerType(
      editing?.container_type ?? initialContainerType ?? 'learning_module',
    );
    setForcedSequence(editing?.forced_sequence ?? false);
    setProgressTracking(editing?.progress_tracking_enabled ?? false);
    setIsPublished(editing?.is_published ?? false);
  }

  const payload = {
    title,
    description,
    order,
    container_type: containerType,
    // Folders carry no sequence/progress options (Blackboard behaviour).
    forced_sequence: containerType === 'learning_module' ? forcedSequence : false,
    progress_tracking_enabled:
      containerType === 'learning_module' ? progressTracking : false,
    is_published: isPublished,
  };
  const saveMutation = useMutation({
    mutationFn: () =>
      editing
        ? modulesApi.update(editing.id, payload as any)
        : modulesApi.create({
            course: courseId,
            parent: parentId ?? null,
            ...payload,
          } as any),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['modules', courseId] });
      queryClient.invalidateQueries({ queryKey: ['modules'] });
      onClose();
    },
    meta: {
      toast: {
        success: editing
          ? 'Module updated.'
          : containerType === 'folder'
            ? 'Folder created.'
            : 'Module created.',
      },
    },
  });

  const formTitle = editing
    ? 'Edit module / module options'
    : containerType === 'folder'
      ? 'Add Folder'
      : 'Add Module';

  return (
    <Modal open={open} onClose={onClose} title={formTitle}>
      <div className="space-y-4">
        <Field label="Title *">
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={containerType === 'folder' ? 'Folder title' : 'Module title'} />
        </Field>
        <Field label="Description">
          <textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <div className="grid grid-cols-2 gap-4">
          <Field label="Type">
            <select
              className="input"
              value={containerType}
              onChange={(e) => setContainerType(e.target.value as 'folder' | 'learning_module')}
            >
              <option value="learning_module">Learning Module</option>
              <option value="folder">Folder</option>
            </select>
          </Field>
          <Field label="Order">
            <input className="input" type="number" min={1} value={order} onChange={(e) => setOrder(Number(e.target.value))} />
          </Field>
        </div>
        {containerType === 'learning_module' && (
          <fieldset className="border border-neutral-200 rounded-lg p-3 space-y-2">
            <legend className="text-sm font-medium text-neutral-700 px-1">
              Module options
            </legend>
            <label className="flex items-start gap-2 text-sm text-neutral-700">
              <input
                type="checkbox"
                checked={forcedSequence}
                onChange={(e) => setForcedSequence(e.target.checked)}
                className="mt-0.5"
              />
              <span>
                Forced sequence
                <span className="block text-xs text-neutral-500">
                  Learners must complete items in order.
                </span>
              </span>
            </label>
            <label className="flex items-start gap-2 text-sm text-neutral-700">
              <input
                type="checkbox"
                checked={progressTracking}
                onChange={(e) => setProgressTracking(e.target.checked)}
                className="mt-0.5"
              />
              <span>
                Progress tracking
                <span className="block text-xs text-neutral-500">
                  Track per-item completion for learners in this module.
                </span>
              </span>
            </label>
          </fieldset>
        )}
        <label className="flex items-center gap-2 text-sm text-neutral-700">
          <input
            type="checkbox"
            checked={isPublished}
            onChange={(e) => setIsPublished(e.target.checked)}
          />
          Visible to students
        </label>
        {saveMutation.isError && (
          <ErrorBanner
            message={String(
              (saveMutation.error as any)?.response?.data?.detail ??
                (saveMutation.error as any)?.response?.data?.parent?.[0] ??
                'Failed to save module.',
            )}
          />
        )}
        <Actions
          onCancel={onClose}
          onSave={() => saveMutation.mutate()}
          disabled={!title}
          pending={saveMutation.isPending}
          saveLabel={editing ? 'Save' : 'Create'}
        />
      </div>
    </Modal>
  );
}

function ContentItemForm({ open, onClose, moduleId }: { open: boolean; onClose: () => void; moduleId: number }) {
  const [title, setTitle] = useState('');
  const [contentType, setContentType] = useState('rich_text');
  const [body, setBody] = useState('');
  const [videoUrl, setVideoUrl] = useState('');
  const [externalUrl, setExternalUrl] = useState('');
  const [order, setOrder] = useState(1);
  const [documentFile, setDocumentFile] = useState<File | null>(null);
  const [visibleToStudents, setVisibleToStudents] = useState(true);
  const queryClient = useQueryClient();

  const createMutation = useMutation({
    mutationFn: () => {
      if (contentType === 'document' && documentFile) {
        const formData = new FormData();
        formData.append('module', String(moduleId));
        formData.append('title', title);
        formData.append('content_type', contentType);
        formData.append('body', body);
        formData.append('order', String(order));
        formData.append('document', documentFile);
        formData.append('is_published', String(visibleToStudents));
        return apiClient.post('/content-items/', formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
        });
      }
      return contentItemsApi.create({
        module: moduleId,
        title,
        content_type: contentType,
        content_text: body,
        content_url: contentType === 'video_embed' || contentType === 'video_link' ? videoUrl : externalUrl || '',
        order,
        is_published: visibleToStudents,
      } as any);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['content-items'] });
      queryClient.invalidateQueries({ queryKey: ['modules'] });
      onClose();
      setTitle(''); setContentType('rich_text'); setBody(''); setVideoUrl('');
      setExternalUrl(''); setOrder(1); setDocumentFile(null);
    },
    meta: { toast: { success: 'Content item added.' } },
  });

  return (
    <Modal open={open} onClose={onClose} title="Add Content Item">
      <div className="space-y-4">
        <Field label="Title *">
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Introduction Video" />
        </Field>
        <Field label="Type">
          <select className="input" value={contentType} onChange={(e) => setContentType(e.target.value)}>
            <option value="rich_text">Rich Text</option>
            <option value="video_embed">Video Embed</option>
            <option value="video_link">Video Link</option>
            <option value="document">Document</option>
            <option value="link">External Link</option>
            <option value="activity">Embedded Activity</option>
          </select>
        </Field>
        {(contentType === 'rich_text' || contentType === 'document' || contentType === 'activity') && (
          <Field label={contentType === 'document' ? 'Description / Notes' : 'Body / Description'}>
            <textarea className="input" rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
          </Field>
        )}
        {contentType === 'document' && (
          <Field label="Document File">
            <input
              type="file"
              className="mt-1 text-sm text-neutral-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-md file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100"
              onChange={(e) => setDocumentFile(e.target.files?.[0] ?? null)}
              accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.zip"
            />
            {documentFile && (
              <p className="text-xs text-neutral-500 mt-1">
                {documentFile.name} ({(documentFile.size / 1024).toFixed(1)} KB)
              </p>
            )}
          </Field>
        )}
        {(contentType === 'video_embed' || contentType === 'video_link') && (
          <Field label="Video URL">
            <input className="input" value={videoUrl} onChange={(e) => setVideoUrl(e.target.value)} placeholder="https://..." />
          </Field>
        )}
        {contentType === 'link' && (
          <Field label="External URL">
            <input className="input" value={externalUrl} onChange={(e) => setExternalUrl(e.target.value)} placeholder="https://..." />
          </Field>
        )}
        <Field label="Order">
          <input className="input" type="number" min={1} value={order} onChange={(e) => setOrder(Number(e.target.value))} />
        </Field>
        <label className="flex items-center gap-2 text-sm text-neutral-700">
          <input
            type="checkbox"
            checked={visibleToStudents}
            onChange={(e) => setVisibleToStudents(e.target.checked)}
          />
          Visible to students (uncheck to save as a hidden draft)
        </label>
        {createMutation.isError && <ErrorBanner message="Failed to create content item." />}
        <Actions
          onCancel={onClose}
          onSave={() => createMutation.mutate()}
          disabled={!title || (contentType === 'document' && !documentFile)}
          pending={createMutation.isPending}
        />
      </div>
    </Modal>
  );
}

function OfferingForm({ open, onClose, courseId }: { open: boolean; onClose: () => void; courseId: number }) {
  const [termId, setTermId] = useState('');
  const [section, setSection] = useState('01');
  const [capacity, setCapacity] = useState(30);
  const [instructorSearch, setInstructorSearch] = useState('');
  const [selectedInstructor, setSelectedInstructor] = useState<{ id: number; first_name: string; last_name: string } | null>(null);
  const [scheduleDays, setScheduleDays] = useState('');
  const [startTime, setStartTime] = useState('');
  const [endTime, setEndTime] = useState('');
  const [location_, setLocation_] = useState('');
  const queryClient = useQueryClient();

  const { terms } = useTerms();

  const { data: instructorResults } = useQuery({
    queryKey: ['instructor-search', instructorSearch],
    queryFn: async () => {
      const res = await apiClient.get<Array<{ id: number; first_name: string; last_name: string; email: string }>>(
        '/users/search/', { params: { q: instructorSearch, role: 'instructor' } }
      );
      return res.data;
    },
    enabled: instructorSearch.length >= 2,
  });

  const createMutation = useMutation({
    mutationFn: () =>
      offeringsApi.create({
        course: courseId,
        term: Number(termId),
        section,
        capacity,
        instructor: selectedInstructor?.id ?? undefined,
        schedule_days: scheduleDays || undefined,
        schedule_start_time: startTime || undefined,
        schedule_end_time: endTime || undefined,
        location: location_ || undefined,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['offerings', courseId] });
      onClose();
      setTermId(''); setSection('01'); setCapacity(30); setInstructorSearch('');
      setSelectedInstructor(null); setScheduleDays(''); setStartTime(''); setEndTime(''); setLocation_('');
    },
    meta: { toast: { success: 'Offering created.' } },
  });

  return (
    <Modal open={open} onClose={onClose} title="Add Offering">
      <div className="space-y-4">
        <Field label="Term *">
          <select className="input" value={termId} onChange={(e) => setTermId(e.target.value)}>
            <option value="">— Select term —</option>
            {terms.map((t) => (
              <option key={t.id} value={t.id}>{t.name} ({t.code})</option>
            ))}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-4">
          <Field label="Section">
            <input className="input" value={section} onChange={(e) => setSection(e.target.value)} />
          </Field>
          <Field label="Capacity">
            <input className="input" type="number" min={1} value={capacity} onChange={(e) => setCapacity(Number(e.target.value))} />
          </Field>
        </div>
        <Field label="Instructor">
          {selectedInstructor ? (
            <div className="mt-1 flex items-center gap-2 p-2 border border-neutral-200 rounded-md">
              <span className="text-sm font-medium text-neutral-900">
                {selectedInstructor.first_name} {selectedInstructor.last_name}
              </span>
              <button
                onClick={() => setSelectedInstructor(null)}
                className="ml-auto text-xs text-neutral-500 hover:text-red-600"
              >
                ✕
              </button>
            </div>
          ) : (
            <div className="relative">
              <input
                className="input"
                value={instructorSearch}
                onChange={(e) => setInstructorSearch(e.target.value)}
                placeholder="Search instructor by name..."
              />
              {instructorSearch.length >= 2 && instructorResults && instructorResults.length > 0 && (
                <div className="absolute top-full left-0 right-0 mt-1 bg-white border border-neutral-200 rounded-md shadow-lg z-10 max-h-36 overflow-y-auto">
                  {instructorResults.map((inst) => (
                    <button
                      key={inst.id}
                      onClick={() => { setSelectedInstructor(inst); setInstructorSearch(''); }}
                      className="w-full text-left px-3 py-2 text-sm hover:bg-neutral-50 transition-colors border-b border-neutral-100 last:border-0"
                    >
                      <span className="font-medium text-neutral-900">{inst.first_name} {inst.last_name}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Days">
            <input className="input" value={scheduleDays} onChange={(e) => setScheduleDays(e.target.value)} placeholder="MWF" />
          </Field>
          <Field label="Start">
            <input className="input" type="time" value={startTime} onChange={(e) => setStartTime(e.target.value)} />
          </Field>
          <Field label="End">
            <input className="input" type="time" value={endTime} onChange={(e) => setEndTime(e.target.value)} />
          </Field>
        </div>
        <Field label="Location">
          <input className="input" value={location_} onChange={(e) => setLocation_(e.target.value)} placeholder="Room 101" />
        </Field>
        {createMutation.isError && <ErrorBanner message="Failed to create offering." />}
        <Actions onCancel={onClose} onSave={() => createMutation.mutate()} disabled={!termId} pending={createMutation.isPending} />
      </div>
    </Modal>
  );
}

// ── Shared helpers ──────────────────────────────────────────────────

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">{message}</div>
  );
}

function Actions({
  onCancel,
  onSave,
  disabled,
  pending,
  saveLabel = 'Create',
}: {
  onCancel: () => void;
  onSave: () => void;
  disabled?: boolean;
  pending?: boolean;
  saveLabel?: string;
}) {
  return (
    <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
      <button onClick={onCancel} className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors">
        Cancel
      </button>
      <button
        onClick={onSave}
        disabled={disabled || pending}
        className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {pending ? 'Saving...' : saveLabel}
      </button>
    </div>
  );
}

function CapacityBar({ count, capacity }: { count: number; capacity: number }) {
  const pct = capacity > 0 ? count / capacity : 0;
  const color = pct >= 0.9 ? 'bg-red-500' : pct >= 0.7 ? 'bg-yellow-500' : 'bg-green-500';

  return (
    <div className="flex items-center gap-2 min-w-[120px]">
      <div className="flex-1 h-2 bg-neutral-100 rounded-full overflow-hidden">
        <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${Math.min(pct * 100, 100)}%` }} />
      </div>
      <span className="text-xs text-neutral-500 tabular-nums">
        {count}/{capacity}
      </span>
    </div>
  );
}

// ── Copy Offering ───────────────────────────────────────────────────

/**
 * §6 Question Banks — contained dialog wrapping QuestionBanksPanel
 * (bank list over QuestionCategory + bank detail with real question-type
 * filters, per the platform's 8-type model).
 */
function QuestionBanksDialog({
  open,
  onClose,
  courseTitle,
  offeringId,
}: {
  open: boolean;
  onClose: () => void;
  courseTitle: string;
  offeringId?: number | null;
}) {
  const { t } = useTranslation();
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('courseDetail.dialogs.banks.title', { course: courseTitle })}
      wide
    >
      <QuestionBanksPanel onClose={onClose} offeringId={offeringId} />
    </Modal>
  );
}

/** §3 Conversion Exceptions — review all course exceptions in one place. */
function ExceptionsDialog({
  open,
  onClose,
  offerings,
}: {
  open: boolean;
  onClose: () => void;
  offerings: CourseOffering[];
}) {
  const { t } = useTranslation();
  return (
    <Modal open={open} onClose={onClose} title={t('courseDetail.dialogs.exceptions.title')}>
      {offerings.length === 0 ? (
        <p className="text-sm text-neutral-500">
          {t('courseDetail.dialogs.exceptions.noOffering')}
        </p>
      ) : (
        <div className="space-y-4 max-h-[60vh] overflow-y-auto">
          {offerings.map((off) => (
            <div key={off.id}>
              <p className="text-xs text-neutral-500 mb-1">
                {t('courseDetail.dialogs.sectionMeta', {
                  section: off.section,
                  term: off.term_name ?? '',
                })}
              </p>
              <ExceptionsPanel offeringId={off.id} />
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

function CopyOfferingButton({ offering }: { offering: CourseOffering }) {
  const [open, setOpen] = useState(false);
  const [section, setSection] = useState('');
  const [termId, setTermId] = useState<number | ''>('');
  const queryClient = useQueryClient();

  const { terms } = useTerms();

  const copyMutation = useMutation({
    mutationFn: () =>
      teachingApi.copyCourse({
        source_offering: offering.id,
        target_term: Number(termId),
        section: section.trim() || undefined,
      }),
    onSuccess: () => {
      setOpen(false);
      setSection('');
      queryClient.invalidateQueries({ queryKey: ['offerings', offering.course] });
    },
    meta: { toast: { success: 'Offering copied.' } },
  });

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="text-xs text-neutral-500 hover:text-primary-700 font-medium"
        aria-label={`Copy offering ${offering.id} to a new term`}
      >
        Copy →
      </button>
      {open && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-[60]" role="dialog" aria-modal="true" aria-label="Copy offering">
          <div className="bg-white rounded-lg p-4 w-80" role="document">
            <h3 className="text-sm font-semibold mb-3">Copy Section {offering.section} to a new term</h3>
            <label className="block text-xs text-neutral-600 mb-1" htmlFor="copy-term">Target term</label>
            <select
              id="copy-term"
              value={termId}
              onChange={(e) => setTermId(e.target.value ? Number(e.target.value) : '')}
              className="w-full border border-neutral-300 rounded px-2 py-1.5 text-sm mb-3"
            >
              <option value="">Select term…</option>
              {terms.map((t) => (
                <option key={t.id} value={t.id}>{t.name}</option>
              ))}
            </select>
            <label className="block text-xs text-neutral-600 mb-1" htmlFor="copy-section">Section code (optional)</label>
            <input
              id="copy-section"
              value={section}
              onChange={(e) => setSection(e.target.value)}
              placeholder={offering.section}
              className="w-full border border-neutral-300 rounded px-2 py-1.5 text-sm mb-4"
              maxLength={10}
            />
            {copyMutation.error && (
              <p className="text-xs text-red-600 mb-2" role="alert">
                {String(
                  (copyMutation.error as { response?: { data?: { detail?: string } } })
                    ?.response?.data?.detail ?? 'Copy failed.',
                )}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button onClick={() => setOpen(false)} className="text-sm px-3 py-1.5 text-neutral-600 hover:text-neutral-800">
                Cancel
              </button>
              <button
                onClick={() => termId && copyMutation.mutate()}
                disabled={!termId || copyMutation.isPending}
                className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 disabled:opacity-50"
              >
                Copy
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
