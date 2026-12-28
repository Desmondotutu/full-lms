import { BrowserRouter, Link, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { AppLayout } from '@/components/layout/AppLayout';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { Dashboard } from '@/pages/Dashboard';
import { Courses } from '@/pages/Courses';
import { CourseDetail } from '@/pages/CourseDetail';
import { Enrollments } from '@/pages/Enrollments';
import { Gradebook } from '@/pages/Gradebook';
import { Announcements } from '@/pages/Announcements';
import { Login } from '@/pages/Login';
import { ForgotPassword } from '@/pages/ForgotPassword';
import { ResetPassword } from '@/pages/ResetPassword';
import { AcceptInvite } from '@/pages/AcceptInvite';
import { SsoCallback } from '@/pages/SsoCallback';
import { StudentLearning } from '@/pages/StudentLearning';
import { ReferenceData } from '@/pages/ReferenceData';
import TrainingPrograms from '@/pages/TrainingPrograms';
import CompetencyDashboard from '@/pages/CompetencyDashboard';
import Scheduling from '@/pages/Scheduling';
import Compliance from '@/pages/Compliance';
import Classrooms from '@/pages/Classrooms';
import Hospitality from '@/pages/Hospitality';
import Inventory from '@/pages/Inventory';
import Instructors from '@/pages/Instructors';
import Simulators from '@/pages/Simulators';
import LiveClasses from '@/pages/LiveClasses';
import AiOperations from '@/pages/AiOperations';
import FlightDocuments from '@/pages/FlightDocuments';
import FlightReviewDesk from '@/pages/FlightReviewDesk';
import UnifiedCalendar from '@/pages/UnifiedCalendar';
import Conversations from '@/pages/Conversations';
import StandardsPlayer from '@/pages/StandardsPlayer';
import ToolConnectors from '@/pages/ToolConnectors';
import Certificates from '@/pages/Certificates';
import { BulkImport } from '@/pages/BulkImport';
import { Profile } from '@/pages/Profile';
import { Catalog } from '@/pages/Catalog';
import { ActivityStream } from '@/pages/ActivityStream';
import { PrivacyPolicyPage, TermsPage, AccessibilityPage } from '@/pages/StaticPages';
import { MessagesPage } from '@/pages/MessagesPage';
import { SRSPractice } from '@/pages/SRSPractice';
import { Diagnostics } from '@/pages/Diagnostics';
import { Analytics } from '@/pages/Analytics';
import { AIInfrastructure } from '@/pages/AIInfrastructure';
import { SuperAdminPage } from '@/pages/admin/SuperAdminPage';
import { InstitutionAdminPage } from '@/pages/admin/InstitutionAdminPage';
import { AdminEntryPage } from '@/pages/admin/AdminEntryPage';
import { SystemSettings } from '@/pages/admin/SystemSettings';
import { useAuth } from '@/hooks/useAuth';
import { RoleGuard } from '@/components/RoleGuard';
import { ADMIN_ROLES, ROUTE_PERMISSIONS, ROUTE_ROLES } from '@/hooks/useRoles';
import { hasBackgroundLocation } from '@/lib/courseNav';

/** Wraps protected routes — redirects to /login if not authenticated. */
function AuthGuard() {
  const { isAuthenticated, isLoading } = useAuth();

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-neutral-500 text-lg animate-pulse">Loading...</div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }

  return <Outlet />;
}

/**
 * Public catalogue shell (P3 A9): /catalog works signed out. Signed-in
 * users keep the full app layout (sidebar/header); guests get a minimal
 * public shell with a sign-in link — the page itself decides which
 * catalogue (member vs guest) to render from auth state.
 */
function CatalogLayout() {
  const { isAuthenticated, isLoading } = useAuth();
  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-neutral-500 text-lg animate-pulse">Loading...</div>
      </div>
    );
  }
  if (isAuthenticated) {
    return <AppLayout />;
  }
  return (
    <div className="min-h-screen flex flex-col bg-neutral-50">
      <header className="bg-white border-b border-neutral-200">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-3">
          <span className="font-semibold text-neutral-900">AviatoLMS</span>
          <Link
            to="/login"
            state={{ from: '/catalog' }}
            className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors font-medium"
          >
            Sign in
          </Link>
        </div>
      </header>
      <main className="flex-1 w-full max-w-6xl mx-auto px-4 sm:px-6 py-6">
        <Outlet />
      </main>
    </div>
  );
}

/** Friendly 404 page for unknown routes. */
function NotFound() {
  const { t } = useTranslation();
  return (
    <div className="min-h-[50vh] flex items-center justify-center">
      <div className="text-center max-w-md mx-auto">
        <div className="text-5xl mb-4">{t('notFound.code')}</div>
        <h2 className="text-lg font-semibold text-neutral-900 mb-2">{t('notFound.title')}</h2>
        <p className="text-sm text-neutral-500 mb-6">{t('notFound.body')}</p>
        <a href="/" className="btn-primary inline-flex">
          {t('notFound.goDashboard')}
        </a>
      </div>
    </div>
  );
}

/**
 * COURSE-DETAIL-VIEW-SPEC §1 — modal entry pattern.
 *
 * When a route carries `state.backgroundLocation` (every course card/row click
 * passes it), the PREVIOUS page stays mounted and rendered underneath — dimmed
 * and inert — while the Course Detail View overlay renders on top at the
 * current location. Closing (✕ / Esc / browser-back) returns to the previous
 * URL, which unmounts the overlay and restores the background page.
 */
function AppRoutes() {
  const location = useLocation();
  const hasBackground = hasBackgroundLocation(location.state);

  return (
    <>
      {/* Previous screen — dimmed + inert while an overlay is open. */}
      <div
        inert={hasBackground ? true : undefined}
        className={hasBackground ? 'pointer-events-none select-none' : undefined}
      >
        <Routes
          location={hasBackground ? (location.state as { backgroundLocation: never }).backgroundLocation : location}
        >
          <Route path="/login" element={<Login />} />
          <Route path="/forgot-password" element={<ForgotPassword />} />
          <Route path="/reset-password" element={<ResetPassword />} />
          <Route path="/accept-invite" element={<AcceptInvite />} />
          <Route path="/sso/callback" element={<SsoCallback />} />
          {/* Public guest catalogue (P3 A9) — outside AuthGuard. */}
          <Route element={<CatalogLayout />}>
            <Route path="catalog" element={<Catalog />} />
            <Route path="public-catalog" element={<Catalog />} />
          </Route>
          <Route element={<AuthGuard />}>
            <Route element={<AppLayout />}>
              <Route index element={<Dashboard />} />
              <Route path="courses" element={<Courses />} />
              {/* Deep link / refresh: the Course Detail View is a
                  self-contained full-screen overlay, so it renders standalone
                  over the backdrop (no background screen behind it). */}
              <Route path="courses/:id" element={<CourseDetail />} />
              <Route path="enrollments" element={<RoleGuard roles={ROUTE_ROLES['/enrollments']} permissions={ROUTE_PERMISSIONS['/enrollments']}><Enrollments /></RoleGuard>} />
              <Route path="gradebook" element={<Gradebook />} />
              <Route path="announcements" element={<Announcements />} />
              <Route path="learning" element={<StudentLearning />} />
              <Route path="reference" element={<RoleGuard roles={ROUTE_ROLES['/reference']}><ReferenceData /></RoleGuard>} />
              {/* Phase 2 Sprint 7: training programs (TG-7.1). Backend gates
                  authoring on course.create/schedule.manage; the guard keeps
                  the page out of navigation for pure learners. */}
              <Route path="training-programs" element={<RoleGuard roles={ROUTE_ROLES['/training-programs']}><TrainingPrograms /></RoleGuard>} />
              <Route path="competencies" element={<RoleGuard roles={ROUTE_ROLES['/competencies']}><CompetencyDashboard /></RoleGuard>} />
              {/* Phase 2 Sprint 10: scheduling & duty time. Instructors read
                  their own slots and duty ledger; authoring needs
                  schedule.manage (coordinators/admins), enforced by the API. */}
              <Route path="scheduling" element={<RoleGuard roles={ROUTE_ROLES['/scheduling']}><Scheduling /></RoleGuard>} />
              {/* Phase 2 Sprint 11: QMS/SMS + licensing. Writes are gated
                  server-side on schedule.manage OR audit.export (compliance
                  officers), plus the chief flight instructor. */}
              <Route path="compliance" element={<RoleGuard roles={ROUTE_ROLES['/compliance']}><Compliance /></RoleGuard>} />
              {/* Phase 3 Sprint 13: classrooms & sessions. Reading the estate
                  is open to anyone enrolled; booking a room needs
                  schedule.manage, enforced by the API (409 with alternatives
                  when the room is already held). */}
              <Route path="classrooms" element={<RoleGuard roles={ROUTE_ROLES['/classrooms']}><Classrooms /></RoleGuard>} />
              <Route path="hospitality" element={<RoleGuard roles={ROUTE_ROLES['/hospitality']} permissions={ROUTE_PERMISSIONS['/hospitality']}><Hospitality /></RoleGuard>} />
              <Route path="inventory" element={<RoleGuard roles={ROUTE_ROLES['/inventory']} permissions={ROUTE_PERMISSIONS['/inventory']}><Inventory /></RoleGuard>} />
              {/* Phase 3 Sprint 14: instructor availability. An instructor
                  may declare their own hours and read their own board; the
                  full board and any on-behalf edit need schedule.manage. */}
              <Route path="instructors" element={<RoleGuard roles={ROUTE_ROLES['/instructors']}><Instructors /></RoleGuard>} />
              {/* Phase 3 Sprint 15: simulator fleet. Reading the board, the
                  bookings and the maintenance record is open (a student
                  checks what is free); reserving a unit, logging a session
                  and scheduling maintenance need schedule.manage, which the
                  API re-checks on every write. */}
              <Route path="simulators" element={<RoleGuard roles={ROUTE_ROLES['/simulators']}><Simulators /></RoleGuard>} />
              <Route path="live-classes" element={<RoleGuard roles={ROUTE_ROLES['/live-classes']}><LiveClasses /></RoleGuard>} />
              <Route path="ai-operations" element={<RoleGuard roles={ROUTE_ROLES['/ai-operations']} permissions={ROUTE_PERMISSIONS['/ai-operations']}><AiOperations /></RoleGuard>} />
              {/* Phase 5 Sprint 30: AI flight briefings/debriefs. The pilot's
                  list is scoped to their own record by the API (a staff
                  member passes a student id and the training-record
                  permission is re-checked there); the review desk is the
                  staff counterpart and the API refuses a self-approval. */}
              <Route path="flight-documents" element={<RoleGuard roles={ROUTE_ROLES['/flight-documents']}><FlightDocuments /></RoleGuard>} />
              <Route path="flight-review-desk" element={<RoleGuard roles={ROUTE_ROLES['/flight-review-desk']}><FlightReviewDesk /></RoleGuard>} />
              {/* Phase 4 Sprint 19 */}
              <Route path="schedule" element={<RoleGuard roles={ROUTE_ROLES['/schedule']}><UnifiedCalendar /></RoleGuard>} />
              <Route path="conversations" element={<RoleGuard roles={ROUTE_ROLES['/conversations']}><Conversations /></RoleGuard>} />
              {/* Phase 4 Sprint 20. The player runs SCORM/cmi5/AICC content, so
                  learners reach it; the connectors browse vendor libraries and
                  are staff-only — the API re-checks both, this is navigation
                  only. */}
              <Route path="standards" element={<RoleGuard roles={ROUTE_ROLES['/standards']}><StandardsPlayer /></RoleGuard>} />
              <Route path="tool-connectors" element={<RoleGuard roles={ROUTE_ROLES['/tool-connectors']}><ToolConnectors /></RoleGuard>} />
              {/* Phase 3 Sprint 16: the six-stage certificate lifecycle. A
                  student lands on "My certificates" only — the desk needs
                  certificate.view, and every transition is re-checked by the
                  API rather than by this guard. */}
              <Route path="certificates" element={<RoleGuard roles={ROUTE_ROLES['/certificates']}><Certificates /></RoleGuard>} />
              <Route path="bulk-import" element={<RoleGuard roles={ROUTE_ROLES['/bulk-import']}><BulkImport /></RoleGuard>} />
              <Route path="srs" element={<SRSPractice />} />
              {/* Diagnostics/analytics/enrolments were unguarded routes
                  (28 Dec 2026): any signed-in user could open them by
                  URL even where the sidebar hid the link. */}
              <Route path="diagnostics" element={<RoleGuard roles={ROUTE_ROLES['/diagnostics']}><Diagnostics /></RoleGuard>} />
              <Route path="analytics" element={<RoleGuard roles={ROUTE_ROLES['/analytics']} permissions={ROUTE_PERMISSIONS['/analytics']}><Analytics /></RoleGuard>} />
              {/* AI governance (Sprint 12): the data policy, the provider residency
                  matrix and the invocation log are an auditor's desk, so the
                  route reads ROUTE_ROLES rather than repeating a list — the
                  Sidebar already filters through it, and two sources drift. */}
              <Route path="ai" element={<RoleGuard roles={ROUTE_ROLES['/ai']} permissions={ROUTE_PERMISSIONS['/ai']}><AIInfrastructure /></RoleGuard>} />
              <Route path="admin" element={<RoleGuard roles={ADMIN_ROLES}><InstitutionAdminPage /></RoleGuard>} />
              {/* ADMIN-TAB-UI-SPEC §1.3 — direct URLs resolve to the same
                  shell; the entry's privilege gate applies inside. */}
              <Route path="admin/:entry" element={<RoleGuard roles={ADMIN_ROLES}><AdminEntryPage variant="institution" /></RoleGuard>} />
              <Route path="super-admin" element={<RoleGuard roles={['platform_admin']}><SuperAdminPage /></RoleGuard>} />
              <Route path="system-settings" element={<RoleGuard roles={['platform_admin', 'head_of_training']}><SystemSettings /></RoleGuard>} />
              <Route path="profile" element={<Profile />} />
              {/* GLOBAL-VIEWS-SPEC §1/§3 — global nav surfaces */}
              <Route path="activity" element={<ActivityStream />} />
              <Route path="messages" element={<MessagesPage />} />
              {/* §1.5 footer links resolve to real content (no dead ends) */}
              <Route path="privacy" element={<PrivacyPolicyPage />} />
              <Route path="terms" element={<TermsPage />} />
              <Route path="accessibility" element={<AccessibilityPage />} />
              <Route path="*" element={<NotFound />} />
            </Route>
          </Route>
        </Routes>
      </div>

      {/* Detail overlays render ABOVE the background screen, matched at the
          CURRENT location. Only mounted when a background screen exists —
          a refresh/deep-link renders the overlay via the standalone route. */}
      {hasBackground && (
        <Routes>
          <Route path="/courses/:id" element={<CourseDetail />} />
        </Routes>
      )}
    </>
  );
}

export function AppRouter() {
  return (
    <ErrorBoundary>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </ErrorBoundary>
  );
}
