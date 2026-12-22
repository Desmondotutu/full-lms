import { useAuth } from '@/hooks/useAuth';

/**
 * Role predicates that respect the Union Rule.
 *
 * docs/role_extract_for_reference.txt Part I §1.1: a user with several
 * system roles holds the union of their privileges. The API already
 * reports that set as `user.all_roles` (primary role first, retired slugs
 * resolved server-side by core_platform.rbac.effective_system_roles), so
 * anything that asks "may this person do X" should consult the set rather
 * than the single `user.role`.
 *
 * Falling back to `[user.role]` when `all_roles` is absent keeps every
 * call site working against an older API response or a cached user object.
 */
export function useRoles() {
  const { user } = useAuth();
  const roles = user?.all_roles?.length ? user.all_roles : user?.role ? [user.role] : [];

  return {
    /** Every system role the current user holds, in priority order from the API. */
    roles,
    /** True if the user holds `role` (any of them, under the Union Rule). */
    hasRole: (role: string) => roles.includes(role),
    /** True if the user holds at least one of `roles`. */
    hasAnyRole: (any: readonly string[]) => any.some((r) => roles.includes(r)),
    /**
     * True if the user holds every one of `all`. Rarely what you want —
     * the union rule means one holder is usually enough.
     */
    hasAllRoles: (all: readonly string[]) => all.every((r) => roles.includes(r)),
  };
}

/**
 * Roles that get the Admin console (§1.4 of the admin spec): every
 * institutional-administration role in the Part VII hierarchy, not only
 * institution_admin. Course-level roles are deliberately absent — they are
 * per-offering, and their Control Panel lives inside the course.
 *
 * Shared by Sidebar (whether to render the entry) and router.tsx (whether
 * the route redirects), so the two cannot disagree about who is an admin.
 * The backend stays the source of truth: it 403s anything not granted.
 */
export const ADMIN_ROLES: readonly string[] = [
  'platform_admin', 'institution_admin', 'course_admin', 'user_admin',
  'compliance_officer', 'ai_administrator', 'transcript_officer',
  'training_coordinator', 'instructor',
];

/**
 * Which roles may open each privileged path.
 *
 * Deliberately one source: Sidebar filters its tool links through this and
 * router.tsx feeds it to RoleGuard. Written separately the two drift, and
 * the visible failure is a sidebar link that bounces you to the dashboard.
 *
 * Each entry mirrors the backend's @require_perm on that surface, so this
 * is presentation only — the API stays the authority and 403s anything not
 * granted.
 */
export const ROUTE_ROLES: Record<string, readonly string[]> = {
  // Reference data (terms, institutions, programs) — the catalogue desk.
  '/reference': ['institution_admin', 'platform_admin', 'course_admin',
    'transcript_officer', 'training_coordinator'],
  // Phase 2 Sprint 7: training programs (syllabi/stages/type certificates).
  // Instructors and the chief flight instructor read; authoring is
  // re-gated inside (course.create / schedule.manage).
  '/training-programs': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor'],
  // Phase 2 Sprint 10: scheduling — instructors read their own slots and
  // duty ledger; SCHEDULE_MANAGE (coordinators/admins) authors bookings.
  '/scheduling': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor'],
  // Phase 2 Sprint 11: QMS audits, corrective actions, safety risks,
  // currency and the Part-IS map — the compliance officer's desk.
  '/compliance': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'compliance_officer', 'chief_flight_instructor'],
  // Phase 3 Sprint 13: classrooms & sessions — anyone enrolled may read the
  // estate (a student needs to find their room); booking needs SCHEDULE_MANAGE.
  '/classrooms': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor', 'student'],
  // Phase 6 hospitality desk: staff only (the API re-checks every write).
  '/hospitality': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor'],
  '/inventory': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor'],
  // Phase 4 Sprint 19: the unified calendar and the communications suite are
  // for everyone — a student's own schedule and their course conversations are
  // not staff-only surfaces. Access inside them is decided server-side per row.
  '/schedule': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor', 'student'],
  '/conversations': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor', 'student'],
  // Phase 4 Sprint 20: the player is for everyone — a learner launches their own
  // e-learning. The connector desk is not: browsing a vendor's document library
  // is an authoring action, and the API refuses learners and graders with a 404
  // regardless of this list.
  '/standards': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor', 'student'],
  '/tool-connectors': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor'],
  // Phase 3 Sprint 14: instructor availability. Instructors declare and read
  // their own; the full board and on-behalf edits need SCHEDULE_MANAGE.
  '/instructors': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'chief_flight_instructor', 'instructor'],
  // Phase 3 Sprint 15: simulator fleet. A student reads the board and their
  // own hours; booking a unit, logging a session and scheduling maintenance
  // need schedule.manage (enforced by the API, not just this guard).
  '/simulators': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor', 'student'],
  // Phase 3 Sprint 17: live classes. A student sees the classes on their own
  // courses and joins them; scheduling needs course.live_session.manage,
  // which is a *course* role granted by a TeachingAssignment — so the API
  // re-checks per offering, and this guard only keeps the page off the
  // studentless one's screen.
  '/live-classes': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'live_session_host', 'student'],
  // Phase 3 Sprint 18: AI operations. A student gets the tutor and whatever
  // has been approved and published for their courses; everything else on the
  // page — the approval desk, budgets, routing, incidents — is staff-only,
  // and the API re-checks each of them per offering rather than trusting the
  // route guard alone.
  '/ai-operations': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'admin', 'coordinator', 'registrar', 'auditor', 'student'],
  // Sprint 30: flight briefings/debriefs. The pilot-facing list is private
  // by construction — the API scopes rows to the requesting pilot's target
  // and re-checks a staff member's right to view a named student's record —
  // so the guard only keeps the surface off irrelevant desks.
  '/flight-documents': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'examiner', 'student'],
  // The review desk is the staff counterpart: submit, approve, publish,
  // reject. The desk itself only shows aviation kinds; the API refuses a
  // self-approval regardless of what this list admits.
  '/flight-review-desk': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor'],
  // Phase 3 Sprint 16: certificate lifecycle. A student reads only their own
  // ("My certificates"); the desk is certificate.view, opening a run is
  // certificate.request, recording a result is the examiner's, and approving,
  // generating, releasing and revoking need certificate.approve — which the API
  // re-checks, since presentation must never be the only gate.
  '/certificates': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'examiner', 'student'],
  // Bulk import posts users and enrollments: needs the institution-level
  // user-manage permission.
  '/bulk-import': ['institution_admin', 'platform_admin', 'user_admin'],
  // AI provider registry: needs AI_PROVIDERS_MANAGE.
  '/ai': ['institution_admin', 'platform_admin', 'ai_administrator'],
  '/admin': ADMIN_ROLES,
  '/super-admin': ['platform_admin'],
};

/** True if `path` is open to at least one of `roles` (unguarded ⇒ true). */
export function canReach(path: string, roles: readonly string[]): boolean {
  // /admin/<entry> deep links are gated by /admin itself; the entry's own
  // privilege filter runs inside the shell (adminModules.buildModules).
  const key = path.startsWith('/admin/') ? '/admin' : path;
  const allowed = ROUTE_ROLES[key];
  return !allowed || allowed.some((r) => roles.includes(r));
}

/**
 * Non-hook variant for pure functions and component props that already
 * have the user in hand.
 */
export function rolesOf(user: { role?: string; all_roles?: string[] } | null | undefined): string[] {
  if (!user) return [];
  if (user.all_roles?.length) return user.all_roles;
  return user.role ? [user.role] : [];
}
