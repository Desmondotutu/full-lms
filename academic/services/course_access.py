"""
Per-course membership: who may open a course's content, and in what capacity.

The system role layer (``core_platform.rbac.ROLE_PERMISSIONS``) answers
"what may this person do anywhere in the institution". It cannot answer
"may this person open *CS101*" — a Student holds ``COURSE_VIEW`` for every
course on the platform, so gating the content API on that permission alone
lets any enrolled student read any other course's modules, announcements and
grades simply by changing ``?course_id=`` on the query string.

This module is that missing layer. Membership in a course means one of:

  * **staff** — the offering's primary instructor, or a
    ``TeachingAssignment`` row on one of the course's offerings carrying a
    course role from ``rbac.COURSE_ROLE_PERMISSIONS``;
  * **learner** — an active ``Enrollment`` on one of the course's offerings;
  * **administrator** — a system role that is institution-wide by design
    (``platform_admin``, ``institution_admin``, and the officers whose
    remit covers records/oversight: ``transcript_officer``,
    ``compliance_officer``, ``chief_flight_instructor``, and the TOE
    oversight posts in ``COURSE_WIDE_SYSTEM_ROLES``). The two administrator
    roles are additionally staff in every course
    (``STAFF_SYSTEM_ROLES``).

The rule is fail-closed: an unrecognised role, a missing row, or an
exception during lookup all mean "not a member".
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from core_platform.rbac import COURSE_ROLE_PERMISSIONS, Permission

logger = logging.getLogger(__name__)


#: System roles that reach every course without an enrollment or assignment.
#: Kept narrow on purpose: `instructor` and `student` are NOT here — an
#: instructor teaches the courses they are assigned to, and a student sees
#: the courses they enroll in. That is the whole point of the course layer.
#:
#: The two administrator roles are course-wide by design: platform_admin is
#: the super role (holds every permission) and institution_admin runs the
#: institution, so both must be able to open any course — gradebook,
#: modules, rosters — without a per-course assignment. (An earlier revision
#: excluded them, which left superadmin staring at an empty gradebook grid
#: behind 403s on every course-scoped endpoint.) Compliance/records
#: officers who need cross-course visibility are here for the same reason.
COURSE_WIDE_SYSTEM_ROLES: frozenset[str] = frozenset({
    "platform_admin",
    "institution_admin",
    "transcript_officer",
    "compliance_officer",
    "chief_flight_instructor",
    # TOE oversight posts (P3 D1): accountable for / auditing training
    # across every course. Chief Instructor, Assessor and Invigilator are
    # deliberately absent — they act in assigned courses only.
    "accountable_manager",
    "head_of_training",
    "quality_manager",
    "examination_manager",
    "auditor",
})

#: Course roles that confer *learner* standing rather than staff standing.
#: `student` and `guest` are the two non-staff entries in
#: COURSE_ROLE_PERMISSIONS; everything else in that map can build, mark or
#: moderate, so it is staff.
LEARNER_COURSE_ROLES: frozenset[str] = frozenset({"student", "guest"})

#: System roles that are learners institution-wide. A user holding only
#: these sees their own records (enrolments, add/drop requests) even if a
#: TeachingAssignment row names them TA/grader on some offering — roster
#: visibility requires a genuine staff system role or an explicit
#: permission grant (29 Dec 2026 ruling: a student TA'd on an offering
#: could enumerate that offering's enrolments).
LEARNER_SYSTEM_ROLES: frozenset[str] = frozenset({"student", "guest"})

#: System roles that make a person staff for *every* course. Distinct from
#: COURSE_WIDE_SYSTEM_ROLES (mere visibility): an `instructor` may see all
#: courses' catalogues but is only staff in the offerings they teach, so
#: staff-ness must come from an assignment row, never from a system grant.
#: That is also why staff is not derived by scanning the union of granted
#: permissions for an editing marker — `instructor` holds COURSE_EDIT
#: institution-wide and would become staff everywhere.
#:
#: The administrator roles ARE staff for every course: the gradebook grid,
#: settings/lock/import controls and other staff surfaces gate on
#: ``is_staff``, and an admin who can open a course but is not staff in it
#: gets an empty grid and refused writes. Everyone else's staff-ness still
#: requires a course-level assignment.
STAFF_SYSTEM_ROLES: frozenset[str] = frozenset({
    "platform_admin",
    "institution_admin",
})


@dataclass(frozen=True)
class CourseAccess:
    """The resolved answer to "what may this user do in this course?".

    ``course_roles`` are the per-offering slugs from
    ``TeachingAssignment.ROLE_PERMISSIONS``; ``system_roles`` the
    institution-wide ones. ``permissions`` is the union actually in force
    for this course, so a caller never has to re-derive it.
    """

    user: Any
    course_id: int
    is_member: bool = False
    is_staff: bool = False
    is_learner: bool = False
    course_roles: tuple[str, ...] = ()
    system_roles: tuple[str, ...] = ()
    permissions: frozenset[Permission] = field(default_factory=frozenset)

    def can(self, permission: Permission) -> bool:
        """Permission check that still requires membership.

        ``permissions`` unions the user's system-role grants even for a
        non-member (a Student holds ``COURSE_VIEW`` platform-wide), so
        answering from the set alone would let a bare system permission
        open a course they do not belong to. Membership is the gate; the
        set says what they may do once through it.
        """
        return self.is_member and permission in self.permissions


def _system_roles(user: Any) -> list[str]:
    from core_platform.rbac import effective_system_roles

    try:
        return effective_system_roles(user)
    except Exception:  # pragma: no cover - defensive, fail closed upstream
        logger.exception("effective_system_roles failed for user %s", getattr(user, "id", None))
        return []


def _course_role_rows(user: Any, course_id: int) -> list[tuple[int, str]]:
    """(offering_id, role) pairs the user holds on this course's offerings."""
    from academic.models.teaching import TeachingAssignment

    return list(
        TeachingAssignment.objects.filter(
            offering__course_id=course_id, user_id=getattr(user, "id", None),
        ).values_list("offering_id", "role")
    )


def _primary_instructor_offering_ids(user: Any, course_id: int) -> list[int]:
    from academic.models.course import CourseOffering

    return list(
        CourseOffering.objects.filter(
            course_id=course_id, instructor_id=getattr(user, "id", None),
        ).values_list("id", flat=True)
    )


def _active_enrollment_offering_ids(user: Any, course_id: int) -> list[int]:
    from academic.models.enrollment import Enrollment

    return list(
        Enrollment.objects.filter(
            student_id=getattr(user, "id", None),
            course_offering__course_id=course_id,
            status="active",
        ).values_list("course_offering_id", flat=True)
    )


def course_access(user: Any, course_id: int) -> CourseAccess:
    """Resolve a user's standing in one course. Never raises."""
    from core_platform.rbac import ROLE_PERMISSIONS

    empty = CourseAccess(user=user, course_id=int(course_id or 0))
    if not user or not getattr(user, "is_active", False) or not course_id:
        return empty

    system_roles = _system_roles(user)
    permissions: set[Permission] = set()
    for role in system_roles:
        permissions |= ROLE_PERMISSIONS.get(role, set())

    try:
        assignments = _course_role_rows(user, int(course_id))
        instructor_of = _primary_instructor_offering_ids(user, int(course_id))
        enrolled_in = _active_enrollment_offering_ids(user, int(course_id))
    except Exception:
        # Missing table, wrong schema, bad id → treat as no membership at
        # all rather than half-resolved. The system-role grants below still
        # apply, because those are institution-wide by design.
        logger.exception("course membership lookup failed for course %s", course_id)
        assignments, instructor_of, enrolled_in = [], [], []

    course_roles = sorted({role for _oid, role in assignments})
    for role in course_roles:
        permissions |= COURSE_ROLE_PERMISSIONS.get(role, set())
    if instructor_of:
        permissions |= COURSE_ROLE_PERMISSIONS.get("instructor", set())

    roleset = set(system_roles)
    is_admin_wide = bool(roleset & COURSE_WIDE_SYSTEM_ROLES)
    is_learner = bool(enrolled_in) or any(
        r in LEARNER_COURSE_ROLES for r in course_roles
    )
    # Staff-ness comes from an *assignment to this course* (a teaching row,
    # or being the offering's primary instructor), or from a system role
    # that is staff everywhere. Never from a system permission alone — see
    # STAFF_SYSTEM_ROLES.
    is_staff = bool(
        instructor_of
        or any(r not in LEARNER_COURSE_ROLES for r in course_roles)
        or bool(roleset & STAFF_SYSTEM_ROLES)
    )

    return CourseAccess(
        user=user,
        course_id=int(course_id),
        is_member=bool(is_staff or is_learner or is_admin_wide),
        is_staff=is_staff,
        is_learner=is_learner,
        course_roles=tuple(course_roles),
        system_roles=tuple(system_roles),
        permissions=frozenset(permissions),
    )


def assignable_teaching_roles() -> list[str]:
    """System roles that may be given a course-level teaching role.

    `student` is included deliberately: a senior student running discussion
    sections as a TA, or acting as instructor of record for one offering, is
    the case the two-layer model exists for (Part I §1.2). `guest` is
    excluded — the read-only floor should not be promotable to staff.

    Single definition shared by ``TeachingAssignment.limit_choices_to`` and
    the assignment serializer's validation, so the two cannot drift.
    """
    return [
        "platform_admin", "institution_admin", "instructor",
        "chief_flight_instructor", "course_admin",
        "training_coordinator", "examiner", "student",
    ]


def can_create_courses(user: Any, tenant: Any = None) -> bool:
    """May this user add a course to the institution's catalogue?

    A system-role question, not a course-scoped one: holding a role in one
    course says nothing about the catalogue. Two ways to qualify:

    1. a system role that grants COURSE_CREATE (the Part VII catalogue
       owners: platform_admin, institution_admin, course_admin,
       training_coordinator); or
    2. the tenant's ``allow_instructor_course_creation`` flag with an
       ``instructor`` system role — an administrator's explicit opt-in, so
       it is checked against the live tenant rather than the role table.

    Deleting is deliberately *not* covered here: see
    :func:`can_delete_courses`.
    """
    from core_platform.rbac import ROLE_PERMISSIONS

    roles = _system_roles(user)
    if any(Permission.COURSE_CREATE in ROLE_PERMISSIONS.get(r, set()) for r in roles):
        return True
    if (
        tenant is not None
        and getattr(tenant, "allow_instructor_course_creation", False)
        and "instructor" in roles
    ):
        return True
    return False


def can_delete_courses(user: Any) -> bool:
    """May this user delete a catalogue Course?

    Stricter than creation and not open to a feature flag: deleting the
    Course row cascades to every offering, module, enrollment and grade in
    it, so a single section's instructor or TA must never reach it. Only a
    system role that holds COURSE_DELETE outright qualifies.
    """
    from core_platform.rbac import ROLE_PERMISSIONS

    return any(
        Permission.COURSE_DELETE in ROLE_PERMISSIONS.get(role, set())
        for role in _system_roles(user)
    )


def can_view_course_content(user: Any, course_id: int) -> bool:
    """May this user see the *contents* of this course at all?

    The gate on modules, content items, announcements, rosters, grades and
    chat. Membership is required; a bare ``COURSE_VIEW`` system permission
    is not enough, because every student holds it for every course.
    """
    return course_access(user, course_id).is_member


def offering_ids_for_course(course_id: int) -> list[int]:
    from academic.models.course import CourseOffering

    return list(
        CourseOffering.objects.filter(course_id=course_id).values_list("id", flat=True)
    )


def course_id_for_offering(offering_id: int) -> Optional[int]:
    from academic.models.course import CourseOffering

    return (
        CourseOffering.objects.filter(id=offering_id)
        .values_list("course_id", flat=True)
        .first()
    )


def accessible_course_ids(user: Any) -> Optional[list[int]]:
    """Course ids this user may open — for filtering list endpoints.

    ``None`` means *unrestricted* (an institution-wide role). An empty list
    means the user belongs to nothing, which callers must honour as "no
    rows" rather than "no filter" — conflating the two would leak every
    course to a user with no memberships at all.
    """
    from academic.models.course import CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.teaching import TeachingAssignment

    roles = set(_system_roles(user))
    if roles & COURSE_WIDE_SYSTEM_ROLES:
        return None

    uid = getattr(user, "id", None)
    if not uid:
        return []
    try:
        assigned = TeachingAssignment.objects.filter(
            user_id=uid,
        ).values_list("offering__course_id", flat=True)
        primary = CourseOffering.objects.filter(
            instructor_id=uid,
        ).values_list("course_id", flat=True)
        learner = Enrollment.objects.filter(
            student_id=uid, status="active",
        ).values_list("course_offering__course_id", flat=True)
    except Exception:
        logger.exception("accessible_course_ids lookup failed for user %s", uid)
        return []

    return sorted({int(i) for i in list(assigned) + list(primary) + list(learner) if i})
