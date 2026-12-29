import { useAuth } from '@/hooks/useAuth';

/**
 * Role + permission predicates that respect the Union Rule.
 *
 * docs/role_extract_for_reference.txt Part I §1.1: a user with several
 * system roles holds the union of their privileges. The API reports
 * that set as `user.all_roles` (primary role first, retired slugs
 * resolved server-side by core_platform.rbac.effective_system_roles)
 * and the effective permission strings as `user.permissions`
 * (role union + explicit CustomRole grants, rbac.effective_permissions).
 *
 * 28 Dec 2026 ruling: menus and routes are role-based, admin tools are
 * institution-admin + superadmin only, and Hospitality / Inventory /
 * AI configuration additionally open to users an admin explicitly
 * granted the permission (CustomRole). Role slugs alone cannot express
 * an explicit grant, which is why permissions travel with the user.
 *
 * Falling back to `[user.role]` / `[]` when the fields are absent keeps
 * every call site working against an older API response or a cached
 * user object — fail-closed for permission-gated surfaces.
 */
export function useRoles() {
  const { user } = useAuth();
  const roles = user?.all_roles?.length ? user.all_roles : user?.role ? [user.role] : [];
  const permissions = user?.permissions ?? [];

  return {
    /** Every system role the current user holds, in priority order from the API. */
    roles,
    /** Every effective permission string the current user holds. */
    permissions,
    /** True if the user holds `role` (any of them, under the Union Rule). */
    hasRole: (role: string) => roles.includes(role),
    /** True if the user holds at least one of `roles`. */
    hasAnyRole: (any: readonly string[]) => any.some((r) => roles.includes(r)),
    /**
     * True if the user holds every one of `all`. Rarely what you want —
     * the union rule means one holder is usually enough.
     */
    hasAllRoles: (all: readonly string[]) => all.every((r) => roles.includes(r)),
    /** True if the user effectively holds `permission` (role or explicit grant). */
    hasPermission: (permission: string) => permissions.includes(permission),
    /** True if the user holds at least one of `any`. */
    hasAnyPermission: (any: readonly string[]) =>
      any.some((p) => permissions.includes(p)),
  };
}

/**
 * Roles that get the Admin console (§1.4 of the admin spec): the
 * institutional-administration roles in the Part VII hierarchy.
 * Instructors were removed 28 Dec 2026 — teaching is not administering,
 * and the console entry exposed admin tools to every instructor.
 * Course-level roles are deliberately absent — they are per-offering,
 * and their Control Panel lives inside the course.
 *
 * Shared by Sidebar (whether to render the entry) and router.tsx (whether
 * the route redirects), so the two cannot disagree about who is an admin.
 * The backend stays the source of truth: it 403s anything not granted.
 */
export const ADMIN_ROLES: readonly string[] = [
  'platform_admin', 'institution_admin', 'course_admin', 'user_admin',
  'compliance_officer', 'ai_administrator', 'transcript_officer',
  'training_coordinator',
];

/**
 * Which roles may open each privileged path.
 *
 * Deliberately one source: Sidebar filters its tool links through this and
 * router.tsx feeds it to RoleGuard. Written separately the two drift, and
 * the visible failure is a sidebar link that bounces you to the dashboard.
 *
 * Each entry mirrors the backend's permission gate on that surface, so
 * this is presentation only — the API stays the authority and 403s
 * anything not granted. Paths absent here (dashboard, courses,
 * announcements, gradebook, learning…) are open to any signed-in user;
 * announcements stay readable by all, with create/edit staff-gated on
 * the page and in the API.
 */
export const ROUTE_ROLES: Record<string, readonly string[]> = {
  // Reference data (terms, institutions, programs) — the catalogue desk:
  // administrators + course admin only (28 Dec 2026).
  '/reference': ['institution_admin', 'platform_admin', 'course_admin'],
  // Training programs (syllabi/stages/type certificates). Instructors
  // and the chiefs read; authoring is re-gated inside
  // (course.create / schedule.manage).
  '/training-programs': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training'],
  '/competencies': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'assessor', 'student'],
  // Scheduling — instructors read their own slots and duty ledger;
  // SCHEDULE_MANAGE (coordinators/admins) authors bookings.
  '/scheduling': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examination_manager'],
  // QMS audits, corrective actions, safety risks, currency and the
  // Part-IS map — the compliance/quality/accountable/auditor desk.
  '/compliance': ['institution_admin', 'platform_admin', 'compliance_officer',
    'quality_manager', 'accountable_manager', 'auditor'],
  // Classrooms & sessions — anyone enrolled may read the estate (a
  // student needs to find their room); booking needs SCHEDULE_MANAGE.
  '/classrooms': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examination_manager',
    'assessor', 'invigilator', 'examiner', 'compliance_officer',
    'quality_manager', 'accountable_manager', 'auditor', 'student'],
  // Hospitality / Inventory desks: superadmin only by default (29 Dec
  // 2026 — not part of training delivery), plus an explicit
  // hospitality.manage / inventory.manage grant (ROUTE_PERMISSIONS
  // below). Institution admin included in "anyone else".
  '/hospitality': ['platform_admin'],
  '/inventory': ['platform_admin'],
  // Enrolment desk: administrators and the enrolment-managing roles
  // (enrollment.manage holders); learners see their own enrolments in
  // their course surfaces, not this desk.
  '/enrollments': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'transcript_officer', 'head_of_training',
    'chief_instructor'],
  // Diagnostics (learner skill profiles / learning paths, institution-
  // wide): the audit/compliance desk only.
  '/diagnostics': ['institution_admin', 'platform_admin', 'compliance_officer',
    'quality_manager', 'accountable_manager', 'auditor'],
  // Institution analytics (tenant.view_analytics holders; the
  // compliance officer holds it — compliance + analytics + diagnostics
  // is that desk).
  '/analytics': ['institution_admin', 'platform_admin', 'accountable_manager',
    'head_of_training', 'quality_manager', 'compliance_officer'],
  // The unified calendar and the communications suite are for everyone
  // — a student's own schedule and their course conversations are not
  // staff-only surfaces. Access inside them is decided server-side.
  '/schedule': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examination_manager',
    'assessor', 'invigilator', 'examiner', 'compliance_officer',
    'quality_manager', 'accountable_manager', 'auditor',
    'transcript_officer', 'user_admin', 'ai_administrator', 'student'],
  '/conversations': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examination_manager',
    'assessor', 'examiner', 'compliance_officer', 'quality_manager',
    'accountable_manager', 'auditor', 'transcript_officer', 'student'],
  // The standards player is for everyone — a learner launches their own
  // e-learning. The connector desk is not: browsing a vendor's document
  // library is an administrator action (28 Dec 2026).
  '/standards': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examination_manager',
    'assessor', 'invigilator', 'examiner', 'compliance_officer',
    'quality_manager', 'accountable_manager', 'auditor', 'student'],
  '/tool-connectors': ['platform_admin'],
  // Instructor availability. Instructors declare and read their own;
  // the full board and on-behalf edits need SCHEDULE_MANAGE.
  '/instructors': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'chief_flight_instructor', 'chief_instructor',
    'head_of_training', 'instructor'],
  // Simulator fleet. A student reads the board and their own hours;
  // booking a unit, logging a session and scheduling maintenance need
  // schedule.manage (enforced by the API, not just this guard).
  '/simulators': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examiner', 'assessor',
    'student'],
  // Live classes. A student sees the classes on their own courses and
  // joins them; scheduling needs course.live_session.manage, a course
  // role granted by a TeachingAssignment — the API re-checks per
  // offering, this guard only keeps the page off irrelevant desks.
  '/live-classes': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examination_manager',
    'assessor', 'invigilator', 'examiner', 'live_session_host', 'student'],
  // AI operations: administrators + AI administrator only (plus an
  // ai.audit.view / ai.providers.manage grant). Students keep the tutor
  // inside their courses; instructors keep the generate → approve
  // drawer inside course creation. Neither gets this desk.
  '/ai-operations': ['institution_admin', 'platform_admin', 'ai_administrator'],
  // Flight briefings/debriefs. The pilot-facing list is private by
  // construction — the API scopes rows to the requesting pilot.
  '/flight-documents': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'assessor', 'examiner',
    'student'],
  // The review desk is the staff counterpart: submit, approve, publish,
  // reject — chiefs and the Head of Training, plus administrators.
  '/flight-review-desk': ['institution_admin', 'platform_admin',
    'chief_flight_instructor', 'chief_instructor', 'head_of_training'],
  // Certificate lifecycle. A student reads only their own ("My
  // certificates"); the desk is certificate.view and every transition
  // is re-checked by the API.
  '/certificates': ['institution_admin', 'platform_admin', 'course_admin',
    'training_coordinator', 'instructor', 'chief_flight_instructor',
    'chief_instructor', 'head_of_training', 'examination_manager',
    'assessor', 'examiner', 'transcript_officer', 'compliance_officer',
    'quality_manager', 'accountable_manager', 'auditor', 'student'],
  // Bulk import posts users and enrollments: needs the institution-level
  // user-manage permission.
  '/bulk-import': ['institution_admin', 'platform_admin', 'user_admin'],
  // AI provider registry: needs ai.providers.manage.
  '/ai': ['institution_admin', 'platform_admin', 'ai_administrator'],
  '/admin': ADMIN_ROLES,
  '/super-admin': ['platform_admin'],
};

/**
 * Explicit-grant alternative to ROUTE_ROLES: holding any one of these
 * permissions opens the path even when no held role is listed (an
 * admin granted it via a CustomRole). Access is role OR permission —
 * the listed roles hold the permission by default anyway, so this only
 * ever *adds* the explicitly granted user the ruling allows.
 */
export const ROUTE_PERMISSIONS: Record<string, readonly string[]> = {
  '/hospitality': ['hospitality.manage'],
  '/inventory': ['inventory.manage'],
  '/tool-connectors': ['connectors.manage'],
  '/ai-operations': ['ai.audit.view', 'ai.providers.manage'],
  '/ai': ['ai.providers.manage'],
  '/enrollments': ['enrollment.manage'],
  '/analytics': ['tenant.view_analytics'],
};

/**
 * True if `path` is open to at least one of `roles`, or to an explicit
 * permission grant in `permissions` (unguarded path ⇒ true).
 */
export function canReach(
  path: string,
  roles: readonly string[],
  permissions: readonly string[] = [],
): boolean {
  // /admin/<entry> deep links are gated by /admin itself; the entry's own
  // privilege filter runs inside the shell (adminModules.buildModules).
  const key = path.startsWith('/admin/') ? '/admin' : path;
  const allowedRoles = ROUTE_ROLES[key];
  if (!allowedRoles) return true;
  if (allowedRoles.some((r) => roles.includes(r))) return true;
  const allowedPermissions = ROUTE_PERMISSIONS[key];
  return !!allowedPermissions?.some((p) => permissions.includes(p));
}

/**
 * Non-hook variants for pure functions and component props that already
 * have the user in hand.
 */
export function rolesOf(user: { role?: string; all_roles?: string[] } | null | undefined): string[] {
  if (!user) return [];
  if (user.all_roles?.length) return user.all_roles;
  return user.role ? [user.role] : [];
}

export function permissionsOf(
  user: { permissions?: string[] } | null | undefined,
): string[] {
  return user?.permissions ?? [];
}
