"""
RBAC Policy Framework for AviatoLMS.

Deny-by-default enforcement with role-based, scope-based, and object-level
authorization. All API endpoints and service calls must pass through the policy
engine before granting access.

Design principles:
1. DENY by default — no permission unless explicitly granted
2. Roles are assigned at tenant or organization scope
3. Permissions can be checked at tenant, organization, or object level
4. The policy engine is testable in isolation
"""
from __future__ import annotations

import functools
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional


# ---------------------------------------------------------------------------
# Permission definitions — extend as new modules come online
# ---------------------------------------------------------------------------

class Permission(Enum):
    """Canonical permission set for AviatoLMS."""

    # Platform-level
    PLATFORM_MANAGE = "platform.manage"                # Manage platform settings
    PLATFORM_VIEW_TENANTS = "platform.view_tenants"     # List/view orgs (legacy "tenants" codename)
    PLATFORM_MANAGE_TENANTS = "platform.manage_tenants" # Provision/suspend orgs (legacy codename)

    # Tenant admin
    TENANT_MANAGE = "tenant.manage"                     # Manage tenant settings
    TENANT_VIEW_USERS = "tenant.view_users"             # List users in tenant
    TENANT_MANAGE_USERS = "tenant.manage_users"         # Invite/deactivate users
    TENANT_VIEW_ANALYTICS = "tenant.view_analytics"

    # Courses & Content
    COURSE_CREATE = "course.create"
    COURSE_EDIT = "course.edit"
    COURSE_DELETE = "course.delete"
    COURSE_VIEW = "course.view"
    COURSE_PUBLISH = "course.publish"

    # Enrollment
    ENROLLMENT_MANAGE = "enrollment.manage"
    ENROLLMENT_VIEW = "enrollment.view"

    # Assessment
    ASSESSMENT_CREATE = "assessment.create"
    ASSESSMENT_GRADE = "assessment.grade"
    ASSESSMENT_VIEW = "assessment.view"

    # Gradebook
    GRADEBOOK_VIEW = "gradebook.view"
    GRADEBOOK_EDIT = "gradebook.edit"

    # Files
    FILE_UPLOAD = "file.upload"
    FILE_DOWNLOAD = "file.download"
    FILE_DELETE = "file.delete"

    # Audit
    AUDIT_VIEW = "audit.view"
    AUDIT_EXPORT = "audit.export"

    # Certificates & examination (Unified Upgrade Sprint 1 — additive only)
    CERTIFICATE_VIEW = "certificate.view"          # View certificates
    CERTIFICATE_REQUEST = "certificate.request"    # Initiate a certificate run
    CERTIFICATE_RECORD_RESULTS = "certificate.record_results"  # Examiner: record final results
    CERTIFICATE_APPROVE = "certificate.approve"    # Admin-only: release/approve certificates

    # Platform configuration (Unified Upgrade Sprint 1 — additive only)
    AI_PROVIDERS_MANAGE = "ai.providers.manage"    # Admin AI provider registry (keys, toggles)
    FEATURE_FLAGS_MANAGE = "flags.manage"          # Create/enable/disable capability flags
    SYSTEM_SETTINGS_MANAGE = "system.settings.manage"  # Manage system settings

    # Role model alignment (docs/role_extract_for_reference.txt Part VII).
    # Additive only: no existing permission is removed or renamed, so any
    # code or tenant custom role referencing the above keeps working.
    #
    # Transcript Officer — "generates and verifies official transcripts".
    TRANSCRIPT_GENERATE = "transcript.generate"    # Issue an official transcript
    TRANSCRIPT_VERIFY = "transcript.verify"        # Verify a transcript's authenticity
    # AI Administrator — providers, budgets and audit (providers use the
    # existing AI_PROVIDERS_MANAGE).
    AI_BUDGET_MANAGE = "ai.budget.manage"          # Set token/cost limits per tenant
    AI_AUDIT_VIEW = "ai.audit.view"                # Read AI usage/audit log
    # Training Coordinator — classrooms, instructors, simulators, schedules.
    CLASSROOM_MANAGE = "classroom.manage"
    SIMULATOR_MANAGE = "simulator.manage"
    INSTRUCTOR_AVAILABILITY_MANAGE = "instructor.availability.manage"
    SCHEDULE_MANAGE = "schedule.manage"
    # Course-level capabilities that the per-course role layer grants.
    CONTENT_BUILD = "course.content.build"         # Edit modules/content, no grades
    GRADE_MARK = "course.grade.mark"               # Grade submissions, no content edits
    DISCUSSION_MODERATE = "course.discussion.moderate"
    LIVE_SESSION_MANAGE = "course.live_session.manage"

    # Workflow engine (institution automations). The authoring surface
    # (workflow_engine.views) was gated only by a role allowlist plus the
    # ``workflow_authoring_roles`` AdminSetting, whose seeded value omits
    # institution_admin — so the institution admin the Workflows panel is
    # listed for got 403 while the code default said otherwise. Holding
    # this permission in RBAC is now an authoring grant in its own right
    # (see workflow_engine.services._can_author_workflow); the allowlist
    # remains for head_of_training / quality_manager.
    WORKFLOW_MANAGE = "workflow.manage"            # Author workflow templates/rules

    # Non-training-delivery desks (28-29 Dec 2026 rulings): Hospitality,
    # Inventory and tool connectors are not part of training delivery, so
    # NO role holds these by default except platform_admin (superadmin,
    # via set(Permission) above). Anyone else — institution admin
    # included — needs an explicit grant (a CustomRole carrying the
    # permission, assigned by the superadmin).
    HOSPITALITY_MANAGE = "hospitality.manage"      # Hospitality & property desk
    INVENTORY_MANAGE = "inventory.manage"          # Inventory / stock desk
    CONNECTORS_MANAGE = "connectors.manage"        # Tool-connector registry


# ---------------------------------------------------------------------------
# Role → Permission mapping (defaults — per-tenant overrides possible later)
# ---------------------------------------------------------------------------

ROLE_PERMISSIONS: dict[str, set[Permission]] = {
    # platform_admin is the super role: it holds EVERY permission, by
    # construction, so a permission added to the enum tomorrow is granted
    # here automatically instead of silently 403-ing the superadmin on
    # whichever panel adopts it first. (That is exactly how TENANT_MANAGE
    # locked platform_admin out of Roles & Permissions and the Course Map
    # Dashboard while institution_admin worked: authorize()'s blanket
    # only applies to is_global_user platform admins, so everyone else
    # fell through to this granular set.) has_permission()'s docstring
    # has always promised "Platform admins get every permission" — this
    # makes the table literally true, and a superset of every other role.
    "platform_admin": set(Permission),
    "institution_admin": {
        Permission.TENANT_MANAGE,
        Permission.TENANT_VIEW_USERS,
        Permission.TENANT_MANAGE_USERS,
        Permission.TENANT_VIEW_ANALYTICS,
        Permission.COURSE_CREATE,
        Permission.COURSE_EDIT,
        Permission.COURSE_DELETE,
        Permission.COURSE_VIEW,
        Permission.COURSE_PUBLISH,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
        Permission.FILE_DELETE,
        Permission.AUDIT_VIEW,
        Permission.CERTIFICATE_VIEW,
        Permission.CERTIFICATE_REQUEST,
        Permission.CERTIFICATE_APPROVE,
        # AI configuration: admin + superadmin (28 Dec 2026 ruling),
        # ai_administrator, or an explicit CustomRole grant.
        Permission.AI_PROVIDERS_MANAGE,
        Permission.AI_BUDGET_MANAGE,
        Permission.AI_AUDIT_VIEW,
        Permission.FEATURE_FLAGS_MANAGE,
        # The institution administrator administers every institution surface,
        # and the training program (Sprint 7: syllabi, stages, progression,
        # type certificates) is one — `training_coordinator` holds the same
        # grant for the same reason. Additive only.
        #
        # Formerly the ``institution_admin`` role; renamed as part of the single-app
        # naming cleanup.
        Permission.SCHEDULE_MANAGE,
        # Institution admins manage the institution's workflows (TOE):
        # the Workflows panel is listed for this role, and this grant is
        # what workflow_engine.services._can_author_workflow honours even
        # when the seeded ``workflow_authoring_roles`` setting omits the
        # role. Additive only.
        Permission.WORKFLOW_MANAGE,
    },
    # Instructor is a TEACHING role, not a catalogue role: it authors and
    # marks content inside the courses it is assigned to, but does not
    # create or delete the Course records that appear in the catalogue.
    # COURSE_CREATE/COURSE_DELETE are therefore absent; a tenant that wants
    # its instructors publishing new catalogue courses turns on
    # `allow_instructor_course_creation`, which authorize() honours as an
    # explicit, auditable exception rather than a silent default.
    "instructor": {
        Permission.COURSE_EDIT,
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
        Permission.CERTIFICATE_VIEW,
    },
    "student": {
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    # ── Roles aligned to docs/role_extract_for_reference.txt Part VII ──
    # Transcript Officer (absorbs the old `registrar`): issues and verifies
    # official transcripts — the §5.1 "Full Academic Transcript" audience.
    # Deliberately cannot edit grades or publish courses: the registrar
    # records, it does not mark.
    "transcript_officer": {
        Permission.TENANT_VIEW_USERS,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.COURSE_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.CERTIFICATE_VIEW,
        Permission.TRANSCRIPT_GENERATE,
        Permission.TRANSCRIPT_VERIFY,
    },
    # Course Admin (Part II #2): owns course catalogue, terms and
    # enrollment machinery, but not users and not grading.
    "course_admin": {
        Permission.COURSE_CREATE,
        Permission.COURSE_EDIT,
        Permission.COURSE_DELETE,
        Permission.COURSE_VIEW,
        Permission.COURSE_PUBLISH,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
        Permission.SCHEDULE_MANAGE,
    },
    # User Admin (Part II #17): creates/modifies users and assigns roles.
    # No course or grade authority — separation from Course Admin.
    "user_admin": {
        Permission.TENANT_VIEW_USERS,
        Permission.TENANT_MANAGE_USERS,
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
    },
    # AI Administrator (Part VII): provider registry, budgets, usage audit.
    "ai_administrator": {
        Permission.AI_PROVIDERS_MANAGE,
        Permission.AI_BUDGET_MANAGE,
        Permission.AI_AUDIT_VIEW,
        Permission.FEATURE_FLAGS_MANAGE,
        Permission.COURSE_VIEW,
    },
    # Guest (Part III #7 / Part IV): read-only, the floor of the hierarchy.
    # It absorbs the retired `observer`, which is a deliberate narrowing:
    # an observer used to see the gradebook and assessment results. See
    # RETIRED_ROLE_MAP for the note on why that is acceptable here.
    "guest": {
        Permission.COURSE_VIEW,
    },
    # Unified Upgrade Sprint 1 (master plan §7): the dedicated Examiner role.
    # Examiners record final results but can never release certificates —
    # CERTIFICATE_APPROVE is deliberately absent; only admins hold it.
    "examiner": {
        Permission.COURSE_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.CERTIFICATE_RECORD_RESULTS,
        Permission.CERTIFICATE_VIEW,
    },
    # Master Plan §7 roles:
    "training_coordinator": {
        Permission.COURSE_VIEW,
        Permission.COURSE_CREATE,
        Permission.COURSE_EDIT,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.CERTIFICATE_VIEW,
        Permission.CERTIFICATE_REQUEST,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
        # Part VII defines this role as the owner of "classrooms,
        # instructors, simulators, schedules" — which is what
        # SCHEDULE_MANAGE gates (Sprint 7: training programs, stages,
        # progression, type certificates; Sprint 10: the scheduler itself).
        # Additive only: nothing else in the set changes.
        Permission.SCHEDULE_MANAGE,
    },
    "compliance_officer": {
        # Institution analytics are part of the compliance desk
        # (sidebar: compliance + analytics + diagnostics, 28 Dec 2026).
        Permission.TENANT_VIEW_ANALYTICS,
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.AUDIT_VIEW,
        Permission.AUDIT_EXPORT,
        Permission.CERTIFICATE_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    # Chief Flight Instructor (Part VII, course category): oversees flight
    # training records and endorsements. Like `instructor` this is a teaching
    # oversight role rather than a catalogue role, so it edits and publishes
    # course content but does not mint or delete catalogue Courses.
    "chief_flight_instructor": {
        Permission.COURSE_EDIT,
        Permission.COURSE_VIEW,
        Permission.COURSE_PUBLISH,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.CERTIFICATE_VIEW,
        Permission.CERTIFICATE_REQUEST,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    # `authority_inspector` and `training_center_director` were folded into
    # compliance_officer (read-only audit) and the renamed institution_admin role (formerly tenant_admin) respectively
    # per docs/role_extract_for_reference.txt Part VII. Each replacement is a
    # permission superset of what it replaced, so no user loses access —
    # asserted by tests/security/test_role_model.py.

    # ── TOE (Training Organization Exposition) seed roles (P3 D1) ──
    # The AATC TOE names these accountable posts; until now none of them
    # existed as assignable system roles (head_of_training/qm were only
    # strings in the workflow-authoring allowlist). Seeded into the Role
    # catalogue by accounts migration 0022 / `seed_toe_roles`; Instructor,
    # Examiner and Learner (the `student` slug) already exist above.
    #
    # Accountable Manager: ultimate accountability for the training
    # organisation — institution-wide read/audit oversight and certificate
    # release, but not day-to-day course authoring or user administration.
    "accountable_manager": {
        Permission.TENANT_VIEW_USERS,
        Permission.TENANT_VIEW_ANALYTICS,
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.AUDIT_VIEW,
        Permission.AUDIT_EXPORT,
        Permission.CERTIFICATE_VIEW,
        Permission.CERTIFICATE_APPROVE,
        Permission.FILE_DOWNLOAD,
    },
    # Head of Training: owns all on-site training delivery — catalogue
    # creation/edit/publish (not deletion), enrolment, assessment and
    # scheduling. This slug was already referenced by the workflow
    # authoring allowlist; it is a real role now.
    "head_of_training": {
        Permission.SYSTEM_SETTINGS_MANAGE,
        Permission.TENANT_VIEW_USERS,
        Permission.TENANT_VIEW_ANALYTICS,
        Permission.COURSE_CREATE,
        Permission.COURSE_EDIT,
        Permission.COURSE_VIEW,
        Permission.COURSE_PUBLISH,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.CERTIFICATE_VIEW,
        Permission.CERTIFICATE_REQUEST,
        Permission.SCHEDULE_MANAGE,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    # Quality Manager: QMS oversight — read/audit everywhere, edits
    # nothing in delivery. (The workflow allowlist's legacy `qm` string
    # is superseded by this slug.)
    "quality_manager": {
        Permission.TENANT_VIEW_USERS,
        Permission.TENANT_VIEW_ANALYTICS,
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.AUDIT_VIEW,
        Permission.AUDIT_EXPORT,
        Permission.CERTIFICATE_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    # Examination Manager: owns examinations — assessment authoring and
    # grading, gradebook, recording final results and requesting
    # certificates (release stays with admins/Accountable Manager).
    "examination_manager": {
        Permission.COURSE_VIEW,
        Permission.COURSE_EDIT,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.CERTIFICATE_VIEW,
        Permission.CERTIFICATE_REQUEST,
        Permission.CERTIFICATE_RECORD_RESULTS,
        Permission.SCHEDULE_MANAGE,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    # Chief Instructor (generic TOE post; chief_flight_instructor remains
    # the flight-specific one): teaching oversight — edits/publishes
    # course content and marks, but does not mint/delete catalogue rows.
    "chief_instructor": {
        Permission.COURSE_EDIT,
        Permission.COURSE_VIEW,
        Permission.COURSE_PUBLISH,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.CERTIFICATE_VIEW,
        Permission.CERTIFICATE_REQUEST,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    # Assessor: assesses competence — grades and views results, does not
    # author assessments or edit course content.
    "assessor": {
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.CERTIFICATE_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    # Invigilator: supervises examination sittings — sees the course,
    # its assessments and the enrolment roster for identity checks;
    # no grading or content rights.
    "invigilator": {
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
    },
    # Auditor: independent read-only audit access (internal/external
    # quality audits), including audit-trail export.
    "auditor": {
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.AUDIT_VIEW,
        Permission.AUDIT_EXPORT,
        Permission.CERTIFICATE_VIEW,
        Permission.FILE_DOWNLOAD,
    },
}


#: Retired system role slugs → the role that absorbed them.
#:
#: Kept in code (not only in the data migration) so a row the migration
#: has not reached — a fixture, a not-yet-migrated schema, a restored
#: backup — still resolves to real permissions instead of silently
#: dropping to an empty set. ``accounts.models.custom_user`` re-exports
#: this as ``CustomUser.RETIRED_ROLE_MAP``.
#:
#: Three of these four replacements are permission *supersets*, so nobody
#: loses access (asserted by tests/security/test_role_model.py).
#: ``observer → guest`` is the one narrowing: an observer could see the
#: gradebook and assessment results, and Guest is read-only on course
#: content. That is accepted because the target role model
#: (docs/role_extract_for_reference.txt, "Role Hierarchy for Our
#: Platform") has no observer role at all — a progress-viewing, non-
#: participating role was not part of the design. No user in any schema
#: holds `observer` today, so the narrowing changes nothing in practice;
#: a deployment that does have observers should grant them a custom role
#: with gradebook.view instead of relying on this mapping.
RETIRED_ROLE_MAP: dict[str, str] = {
    "registrar": "transcript_officer",
    "observer": "guest",
    "authority_inspector": "compliance_officer",
    "training_center_director": "institution_admin",
}


def resolve_role_slug(role: str) -> str:
    """Map a possibly-retired role slug onto its current replacement."""
    return RETIRED_ROLE_MAP.get(role, role)


# ---------------------------------------------------------------------------
# Course-level roles (docs/role_extract_for_reference.txt Part I §1.2)
# ---------------------------------------------------------------------------
#
# A system role answers "what may this person do anywhere in the
# institution". A course role answers "what may they do *in this
# course*" — the same person is a Student in course A and a Teaching
# Assistant in course B, and gets Control Panel in B only. Course roles
# live on `academic.TeachingAssignment` (offering, user, role) and are
# deliberately NOT in CustomUser.ROLE_CHOICES: putting them there would
# make a "Grader" a grader of every course on the platform.

COURSE_ROLE_PERMISSIONS: dict[str, set[Permission]] = {
    # Part III #1 — builds content and structure; never grades, never
    # touches student records.
    "course_builder": {
        Permission.COURSE_VIEW,
        Permission.CONTENT_BUILD,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    # Part III #2 — runs discussions; no content editing, no grades.
    "facilitator": {
        Permission.COURSE_VIEW,
        Permission.DISCUSSION_MODERATE,
        Permission.FILE_DOWNLOAD,
    },
    # Part III #3 — grades and gives feedback; cannot edit content.
    "grader": {
        Permission.COURSE_VIEW,
        Permission.GRADE_MARK,
        Permission.GRADEBOOK_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    # Part III #7 — supports instruction: grades AND content.
    "ta": {
        Permission.COURSE_VIEW,
        Permission.CONTENT_BUILD,
        Permission.GRADE_MARK,
        Permission.DISCUSSION_MODERATE,
        Permission.GRADEBOOK_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    # Part VII — creates and manages Meet/Zoom sessions.
    "live_session_host": {
        Permission.COURSE_VIEW,
        Permission.LIVE_SESSION_MANAGE,
        Permission.FILE_DOWNLOAD,
    },
    # Part III #5 — full teaching privileges within the course.
    "instructor": {
        Permission.COURSE_VIEW,
        Permission.COURSE_EDIT,
        Permission.CONTENT_BUILD,
        Permission.GRADE_MARK,
        Permission.DISCUSSION_MODERATE,
        Permission.LIVE_SESSION_MANAGE,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.ENROLLMENT_VIEW,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    # Part III #6 — learns and submits; sees only their own work.
    "student": {
        Permission.COURSE_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    # Part VII — records final results / pass-fail for this course.
    "examiner": {
        Permission.COURSE_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.CERTIFICATE_RECORD_RESULTS,
        Permission.CERTIFICATE_VIEW,
    },
    # Part VII — oversees flight training records and endorsements.
    "chief_flight_instructor": {
        Permission.COURSE_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.CERTIFICATE_RECORD_RESULTS,
        Permission.CERTIFICATE_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    # Part III #4 — limited read-only access to course content.
    "guest": {
        Permission.COURSE_VIEW,
    },
    # `assistant` is the legacy spelling of `ta`; kept so pre-existing
    # rows resolve rather than silently losing their grants.
    "assistant": {
        Permission.COURSE_VIEW,
        Permission.GRADE_MARK,
        Permission.GRADEBOOK_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.FILE_DOWNLOAD,
    },
}


# ---------------------------------------------------------------------------
# Policy engine
# ---------------------------------------------------------------------------

@dataclass
class AuthContext:
    """The full context against which an authorization decision is made."""

    user: Any                        # CustomUser instance
    organization_id: Optional[int] = None   # Optional org-scoped check
    object_owner_id: Optional[int] = None   # Optional object-level check
    tenant: Any = None               # Optional tenant instance
    tenant_schema: Optional[str] = None     # Optional tenant schema name


class PolicyViolation(Exception):
    """Raised when access is denied."""

    def __init__(self, permission: Permission, context: AuthContext, reason: str = ""):
        self.permission = permission
        self.context = context
        self.reason = reason
        super().__init__(
            f"Access denied: {permission.value} for "
            f"{context.user.email}. {reason}"
        )


def effective_system_roles(user: Any) -> list[str]:
    """Every system role a user holds, primary first, de-duplicated.

    The Union Rule (docs/role_extract_for_reference.txt Part I §1.1): a
    user with several roles receives the union of their privileges.
    ``user.role`` stays the *primary* role — it is what the UI labels,
    what ``Login As`` and the tenant console report, and what every
    pre-existing reader of the field expects — while ``user.roles``
    carries the additional ones. A user with no ``roles`` rows behaves
    exactly as before.
    """
    roles: list[str] = []
    primary = getattr(user, "role", None)
    if primary:
        # Retired slugs resolve through the documented replacement rather
        # than falling off the map to an empty permission set.
        roles.append(resolve_role_slug(primary))
    try:
        roles.extend(
            slug for (slug,) in user.roles.values_list("slug")
        )
    except Exception:
        # No M2M on this object (a lightweight test double), or the join
        # table does not exist yet (pre-migration schema). Degrading to
        # the primary role alone is fail-closed: a caller can only lose
        # grants, never gain them.
        pass
    seen: set[str] = set()
    return [r for r in roles if r and not (r in seen or seen.add(r))]


def course_role_permissions(user: Any, offering_id: int) -> set[Permission]:
    """Permissions granted by the user's course role in one offering.

    Course privileges apply *only* within the course they were granted
    in, so this is always asked with an offering id — never folded into
    the institution-wide check.
    """
    if not user or not offering_id:
        return set()
    try:
        from academic.models.teaching import TeachingAssignment

        rows = TeachingAssignment.objects.filter(
            offering_id=offering_id, user_id=getattr(user, "id", None),
        ).values_list("role", flat=True)
    except Exception:
        # Table missing (pre-migration) or wrong schema → deny.
        return set()
    granted: set[Permission] = set()
    for role in rows:
        granted |= COURSE_ROLE_PERMISSIONS.get(role, set())
    return granted


def has_course_permission(
    user: Any, permission: Permission, offering_id: int,
) -> bool:
    """Course-scoped check: does this user hold ``permission`` *in this
    offering*, via their course role or their system role?

    A system role (instructor, institution_admin) still applies everywhere,
    which is what the reference's System Scoping rule requires.
    """
    if not user or not getattr(user, "is_active", False):
        return False
    if permission in course_role_permissions(user, offering_id):
        return True
    return any(
        permission in ROLE_PERMISSIONS.get(role, set())
        for role in effective_system_roles(user)
    )


def effective_permissions(user: Any) -> set[Permission]:
    """Every permission a user effectively holds (Union Rule).

    Role union across primary + additional system roles, plus explicit
    CustomRole grants. Fail-closed like has_permission: a missing custom
    -role table (pre-migration schema) contributes nothing, and an
    inactive/anonymous user holds nothing. This is what the API reports
    to the SPA (UserSerializer.permissions) so menus and route guards
    can honour explicit grants, not only role slugs.
    """
    if not user or not getattr(user, "is_active", False):
        return set()
    granted: set[Permission] = set()
    for role in effective_system_roles(user):
        granted |= ROLE_PERMISSIONS.get(role, set())
    try:
        from accounts.models.custom_role import (
            CustomRolePermission,
            CustomUserRoleAssignment,
        )

        role_ids = list(
            CustomUserRoleAssignment.objects.filter(
                user_id=getattr(user, "id", None), role__is_active=True
            ).values_list("role_id", flat=True)
        )
        if role_ids:
            by_value = {p.value: p for p in Permission}
            for value in CustomRolePermission.objects.filter(
                roles__in=role_ids
            ).values_list("permission", flat=True):
                perm = by_value.get(value)
                if perm is not None:
                    granted.add(perm)
    except Exception:
        # Table missing (pre-migration) or schema error → role grants only.
        pass
    return granted


def has_permission(user: Any, permission: Permission) -> bool:
    """
    Check whether a user has a specific permission based on their role.

    This is the core permission check. It looks up the user's role in
    ROLE_PERMISSIONS and returns True only if the permission is explicitly
    granted. Platform admins get every permission.

    Multi-role users get the union across their primary and additional
    system roles. Custom roles (accounts.models.CustomRole) are consulted
    last so an organisation can grant extra permissions to users via
    custom roles.
    """
    if not user or not user.is_active:
        return False

    for role in effective_system_roles(user):
        if permission in ROLE_PERMISSIONS.get(role, set()):
            return True

    # Tenant-defined custom roles (TG-6.4). A user holds a custom role via
    # CustomUserRoleAssignment; the role's permission set is stored in DB.
    try:
        from accounts.models.custom_role import (
            CustomRolePermission,
            CustomUserRoleAssignment,
        )

        assignment_qs = CustomUserRoleAssignment.objects.filter(
            user_id=getattr(user, "id", None), role__is_active=True
        )
        if not assignment_qs.exists():
            return False
        return CustomRolePermission.objects.filter(
            roles__in=[a.role_id for a in assignment_qs],
            permission=permission.value,
        ).exists()
    except Exception:
        # Table missing (pre-migration) or schema error → default deny.
        return False


def authorize(
    permission: Permission,
    context: AuthContext,
    *,
    allow_same_user: bool = False,
    target_user_id: Optional[int] = None,
) -> bool:
    """
    Full authorization check: role permission + scope + optional object-level.

    Raises PolicyViolation if access is denied.
    Returns True if access is granted.

    Args:
        permission: The permission being checked.
        context: Full AuthContext (user, org, object owner).
        allow_same_user: If True and target_user_id matches context.user.id, allow.
        target_user_id: Optional target user ID for self-access checks.
    """
    # 1. Same-user bypass (for profile edits, password changes, etc.)
    if allow_same_user and target_user_id and target_user_id == context.user.id:
        return True

    # 2. Platform admin blanket access
    if context.user.role == "platform_admin" and context.user.is_global_user:
        return True

    # 3. Check role-based permission
    if not has_permission(context.user, permission):
        # Instructor override: when the deployment opts in via
        # INSTRUCTOR_COURSE_CREATION_ENABLED, allow COURSE_CREATE even
        # though it is not in the default instructor permission set.
        from django.conf import settings as django_settings
        if (
            getattr(django_settings, "INSTRUCTOR_COURSE_CREATION_ENABLED", False)
            and context.user.role == "instructor"
            and permission == Permission.COURSE_CREATE
        ):
            pass  # permitted via deployment feature flag
        else:
            raise PolicyViolation(
                permission, context,
                reason=f"Role '{context.user.role}' does not grant '{permission.value}'.",
            )

    # 4. Object-level ownership check (optional)
    if context.object_owner_id is not None:
        if context.object_owner_id != context.user.id:
            raise PolicyViolation(
                permission, context,
                reason="User is not the owner of this resource.",
            )

    return True


def require_perm(permission: Permission):
    """
    Decorator for view functions / DRF actions that enforces a permission.

    Usage:
        @require_perm(Permission.COURSE_EDIT)
        def edit_course(request, course_id):
            ...

    The decorator reads the authenticated user from request.user. Returns a
    403 JSON response on denial rather than raising an unhandled exception.
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            from django.http import JsonResponse

            # Works on DRF actions (view, request, ...) and plain function
            # views (request, ...): the request is whichever leading
            # argument carries a user.
            request = next(
                (a for a in args[:2] if hasattr(a, "user")), args[0],
            )
            ctx = AuthContext(user=request.user)
            try:
                authorize(permission, ctx)
            except PolicyViolation as e:
                return JsonResponse(
                    {"error": "forbidden", "detail": str(e)},
                    status=403,
                )
            return func(*args, **kwargs)
        return wrapper
    return decorator


def require_any_perm(*permissions: Permission):
    """Enforce "holds at least one of these permissions".

    Use when a surface is legitimately reachable by two different roles —
    e.g. reading the AI invocation log is an AI-auditor job
    (``ai.audit.view``) and a tenant-admin job (``audit.view``), while
    exporting it stays ``audit.export``-only. Single-permission views should
    keep using :func:`require_perm`.

    The first permission that is satisfied wins; a user holding none gets the
    same 403 JSON body as :func:`require_perm`.
    """
    if not permissions:
        raise ValueError("require_any_perm needs at least one permission.")

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            from django.http import JsonResponse

            request = next(
                (a for a in args[:2] if hasattr(a, "user")), args[0],
            )
            ctx = AuthContext(user=request.user)
            violations = []
            for permission in permissions:
                try:
                    authorize(permission, ctx)
                    return func(*args, **kwargs)
                except PolicyViolation as exc:
                    violations.append(f"{permission.value}: {exc}")
            return JsonResponse(
                {
                    "error": "forbidden",
                    "detail": "; ".join(violations),
                    "required_any_of": [p.value for p in permissions],
                },
                status=403,
            )

        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Authorization test harness helpers
# ---------------------------------------------------------------------------

def permission_matrix() -> dict[str, set[str]]:
    """
    Return the full role × permission matrix for test verification.

    Returns:
        {role_name: {"course.create", "course.edit", ...}}
    """
    return {
        role: {p.value for p in perms}
        for role, perms in ROLE_PERMISSIONS.items()
    }


def assert_deny_by_default(user: Any, permission: Permission) -> None:
    """
    Test helper: assert that a user without explicit permission is DENIED.

    Usage:
        def test_student_cannot_create_courses(student_user):
            assert_deny_by_default(student_user, Permission.COURSE_CREATE)
    """
    assert not has_permission(user, permission), (
        f"DENY-BY-DEFAULT VIOLATION: {user.role} has '{permission.value}' "
        f"but should NOT. Add it to ROLE_PERMISSIONS['{user.role}'] only if intended."
    )


def assert_has_permission(user: Any, permission: Permission) -> None:
    """
    Test helper: assert that a user has the expected permission.

    Usage:
        def test_instructor_can_create_assessment(instructor_user):
            assert_has_permission(instructor_user, Permission.ASSESSMENT_CREATE)
    """
    assert has_permission(user, permission), (
        f"MISSING PERMISSION: {user.role} should have '{permission.value}' "
        f"but it's not in ROLE_PERMISSIONS['{user.role}']."
    )
