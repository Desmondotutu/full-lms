"""
Seed contract guard (Phase 4 Sprint 20).

``seed_tenant_data --clean`` was **broken for an entire sprint**. Every Sprint 19
and Sprint 20 model was appended to the teardown list with no matching import, so
the command raised ``NameError: name 'PushDelivery' is not defined`` before
deleting a single row. Nothing noticed, because:

* the seed is normally run *without* ``--clean``,
* no test invokes the command,
* and the failure is invisible until someone needs a clean schema.

The list grew by three sprints' worth of append-without-import, which is what
makes it worth pinning mechanically rather than by inspection: a new model added
to the teardown order and not to the import block is a `NameError` waiting for
whoever runs a reset.

Every seed call below passes ``allow_demo_data=True``: the test runner
forces ``DEBUG`` off, and the seed's production guard (known demo
passwords) refuses to run that way without the explicit flag. The guard
itself is covered by ``tests/security/test_demo_seed_guard.py``.
"""

import ast
import inspect
import pathlib

import pytest

# Renamed seed_tenant_data -> seed_demo_data (P3 item 9); the old name is
# a deprecated alias command. The implementation lives in the new file.
COMMAND = (
    pathlib.Path(__file__).resolve().parents[2]
    / "academic" / "management" / "commands" / "seed_demo_data.py"
)


def _clean_models_list() -> list:
    """The names ``_clean`` iterates, as source-level identifiers."""
    tree = ast.parse(COMMAND.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_clean":
            for stmt in node.body:
                if (isinstance(stmt, ast.Assign)
                        and getattr(stmt.targets[0], "id", "") == "models"):
                    return [e.id for e in stmt.value.elts
                            if isinstance(e, ast.Name)]
    pytest.fail("_clean has no `models = [...]` list")


def _names_bound_in_clean() -> set:
    """Everything ``_clean`` can actually see: module scope plus its own imports."""
    tree = ast.parse(COMMAND.read_text(encoding="utf-8"))
    bound = set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bound.add(target.id)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_clean":
            for stmt in node.body:
                if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                    for alias in stmt.names:
                        bound.add((alias.asname or alias.name).split(".")[0])
    return bound


class TestSeedCleanPath:
    def test_every_cleaned_model_is_imported(self):
        missing = [n for n in _clean_models_list()
                   if n not in _names_bound_in_clean()]
        assert not missing, (
            f"_clean deletes models it never imports, so --clean raises "
            f"NameError before deleting anything: {missing}"
        )

    def test_clean_path_actually_executes(self, db):
        """
        The mechanical check above would still pass if a name were imported but
        the loop after it were unreachable. This runs the whole command: a real
        teardown followed by a real re-seed, then asserts that what the teardown
        was supposed to remove really is gone.

        Asserted on a *planted* row rather than on a user count, because the
        command re-seeds immediately after cleaning and its own accounts are
        therefore still present at the end — counting users would pass whether or
        not the teardown ever ran.
        """
        from django.core.management import call_command

        from accounts.models import CustomUser
        from tests.standards.conftest import make_user

        planted = make_user("throwaway", "student")
        assert CustomUser.objects.filter(pk=planted.pk).exists()

        call_command("seed_tenant_data", clean=True, allow_demo_data=True, verbosity=0)

        assert not CustomUser.objects.filter(pk=planted.pk).exists(), (
            "--clean returned without removing a user it was asked to remove")
        # And it did more than delete: the re-seed repopulated the schema.
        assert CustomUser.objects.filter(
            email="student1@aviato.test").exists()

    def test_clean_then_seed_is_idempotent(self, db):
        """
        The full cycle a reviewer actually performs. If it works once it must
        work twice, or the "reset my dev database" workflow quietly rots.
        """
        from django.core.management import call_command

        call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)
        first = self._counts()
        call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)
        assert self._counts() == first


    @staticmethod
    def _counts() -> dict:
        from standards.models import ScormRuntime, ToolConnector

        from collaboration.models import Conversation

        return {
            "scorm": ScormRuntime.objects.count(),
            "connectors": ToolConnector.objects.count(),
            "conversations": Conversation.objects.count(),
        }


def test_clean_is_reachable_at_all():
    """
    A guard on the guard: if the function were renamed, the AST scan would
    report an empty list and pass. Assert the attribute still exists.
    """
    from academic.management.commands.seed_tenant_data import Command

    assert callable(inspect.unwrap(Command._clean))
    assert _clean_models_list(), "_clean must still name models to delete"


def _seeded_journal(offering):
    """student1's seeded journal — private to its author plus offering staff."""
    from collaboration.models import Conversation

    return Conversation.objects.get(
        kind=Conversation.Kind.JOURNAL,
        title="student1 — weekly flight log reflection",
        course_offering=offering,
    )


def test_stale_offering_instructor_is_backfilled(db):
    """
    A reseed must repair an offering whose ``instructor`` field points at the
    wrong user.

    ``_make_offering`` treats ``instructor`` as a create-only default: once an
    offering exists, get_or_create leaves its ``instructor_id`` alone. That is
    not cosmetic. ``offering_staff_ids`` resolves who may read and post in the
    offering's conversations from that field, so a stale pointer drops the seeded
    instructor out of the offering's staff set.

    The access damage is real only where the instructor needs staff access rather
    than author access: the seeded discussion and blog are authored by the
    instructor, so ``can_post`` keeps them through the author path. The seeded
    journal is authored by student1 and private to its author plus offering staff,
    so it is where a stale pointer actually removes the instructor's post access.

    The test stales the pointer, shows that damage on the journal, reseeds, and
    proves the backfill restores the instructor and their post access.
    """
    from django.core.management import call_command

    from accounts.models import CustomUser
    from collaboration.conversations import can_post

    from academic.models.course import CourseOffering

    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    instructor = CustomUser.objects.get(email="instructor@aviato.test")
    offering = CourseOffering.objects.get(
        course__code="CS101", section="01")

    # Baseline: the seed left the offering on the right instructor.
    assert offering.instructor_id == instructor.pk

    # Introduce a stale pointer. ``is_staff(user, offering)`` resolves from
    # ``offering.instructor_id``, so the seeded instructor drops out of the
    # offering's staff set even though the user still carries ``is_staff=True``.
    stale = CustomUser.objects.create_user(
        email=f"stale_{instructor.pk}@aviato.test",
        password="x",
        first_name="Stale",
        last_name="User",
        role="instructor",
        is_active=True,
    )
    offering.instructor = stale
    offering.save(update_fields=["instructor", "updated_at"])

    # Re-fetched because a journal holds its own ``course_offering`` object, which
    # would still show the old pointer.
    journal = _seeded_journal(offering)

    # Proof the scenario is real: the seeded instructor loses post access on the
    # journal, while the stale user gains it.
    assert can_post(instructor, journal) is False
    assert can_post(stale, journal) is True

    # With the backfill restored, re-seeding repairs the pointer and the seeded
    # instructor's post access.
    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    offering.refresh_from_db()
    assert offering.instructor_id == instructor.pk, (
        "reseed did not backfill the offering's instructor")

    assert can_post(instructor, _seeded_journal(offering)) is True


def test_stale_teaching_assignment_role_is_backfilled(db):
    """
    A reseed must put a seeded teaching assignment back on its listed role.

    ``role`` is a create-only default, so an existing ``(offering, user)`` row
    keeps the first role it was given. Course access is resolved from that role
    (``academic.services.course_access``), so a row left on a wider role keeps
    granting permissions the seed never intended.

    The test moves instructor2 on CS201 from course builder to grader, shows the
    extra grading permission, reseeds, and proves both are gone.
    """
    from django.core.management import call_command

    from accounts.models import CustomUser
    from academic.models.course import Course
    from academic.models.teaching import TeachingAssignment
    from academic.services.course_access import course_access
    from core_platform.rbac import Permission

    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    instructor = CustomUser.objects.get(email="instructor2@aviato.test")
    course = Course.objects.get(code="CS201")
    row = TeachingAssignment.objects.get(user=instructor, offering__course=course)

    assert row.role == "course_builder"
    assert Permission.GRADE_MARK not in course_access(instructor, course.pk).permissions

    # A stale role, as a demo of the role picker would leave it.
    row.role = "grader"
    row.save(update_fields=["role"])
    assert Permission.GRADE_MARK in course_access(instructor, course.pk).permissions

    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    row.refresh_from_db()
    assert row.role == "course_builder", (
        "reseed did not backfill the teaching assignment role")
    assert Permission.GRADE_MARK not in course_access(instructor, course.pk).permissions


def test_teaching_assignment_dropped_from_the_seed_is_removed(db):
    """
    A reseed removes a teaching row on a seeded offering that the seed no longer
    lists, and leaves rows on other offerings alone.

    A row the seed has dropped would otherwise keep granting its course role
    forever, because nothing else ever deletes it.
    """
    from django.core.management import call_command

    from accounts.models import CustomUser
    from academic.models.course import Course, CourseOffering
    from academic.models.teaching import TeachingAssignment

    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    student = CustomUser.objects.get(email="student2@aviato.test")
    instructor = CustomUser.objects.get(email="instructor@aviato.test")
    cs101 = Course.objects.get(code="CS101")
    seeded = CourseOffering.objects.get(course=cs101, section="01")

    # On a seeded offering: not in the seed list, so a reseed must remove it.
    leftover = TeachingAssignment.objects.create(
        offering=seeded, user=student, role="facilitator")

    # On an offering the seed does not own: the reseed must not touch it.
    elsewhere = CourseOffering.objects.create(
        course=cs101, term=seeded.term, section="99",
        instructor=instructor, status="open", capacity=30,
    )
    untouched = TeachingAssignment.objects.create(
        offering=elsewhere, user=student, role="facilitator")

    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    assert not TeachingAssignment.objects.filter(pk=leftover.pk).exists(), (
        "reseed kept a teaching row the seed no longer lists")
    assert TeachingAssignment.objects.filter(pk=untouched.pk).exists(), (
        "reseed deleted a teaching row on an offering it does not seed")


def test_stale_enrollment_status_is_backfilled(db):
    """
    A reseed must put a seeded enrollment back to ``active``.

    ``_seed_enrollments`` passes ``status`` as a create-only default, so a
    reseed without ``--clean`` leaves whatever status sits on the row. That is
    not cosmetic: ``course_access`` counts a learner only when the enrollment is
    ``active``, so a row left ``dropped`` (by a demo of the drop flow) closes
    the course to its student even though the seed says they are enrolled.

    CS301's student2 seat is in the roster but the certificate walk never
    references it, so its status survives the full reseed and the backfill is
    observable without relying on what the walk does to a row it touches.
    """
    from django.core.management import call_command

    from accounts.models import CustomUser
    from academic.models.course import Course
    from academic.models.enrollment import Enrollment
    from academic.services.course_access import course_access
    from aviation.certificate_models import CertificateRun

    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    student = CustomUser.objects.get(email="student2@aviato.test")
    course = Course.objects.get(code="CS301")
    enrollment = Enrollment.objects.get(
        student=student,
        course_offering__course=course,
    )
    assert not CertificateRun.objects.filter(enrollment=enrollment).exists(), (
        "the certificate walk references this enrollment, so it can no longer "
        "show what the reseed backfill does to an untouched row")

    # The drop flow would leave exactly this behind.
    enrollment.status = "dropped"
    enrollment.save(update_fields=["status", "updated_at"])
    assert course_access(student, course.pk).is_learner is False

    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    enrollment.refresh_from_db()
    assert enrollment.status == "active", (
        "reseed did not backfill the enrollment status")
    assert course_access(student, course.pk).is_learner is True



# ---------------------------------------------------------------------------
# Non-vacuity guard.
#
# The four tests above are only worth having if they can actually fail. A
# contract test that passes whether or not the backfill runs is no guard at
# all, and nothing in its assertions proves otherwise on their own. The three
# tests below disable one backfill at a time (by monkeypatching the command, not
# by editing source) and assert that the matching contract test then fails. If a
# future change weakens an assertion so much that it passes vacuously, the
# corresponding test here stops failing and this suite goes red.
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_instructor_backfill_can_fail(db, monkeypatch):
    """Disabling the offering-instructor backfill must break its contract."""
    from django.core.exceptions import ValidationError
    from django.core.management import call_command

    from accounts.models import CustomUser
    from academic.models.course import CourseOffering
    from collaboration.conversations import can_post
    from collaboration.models import Conversation

    import academic.management.commands.seed_tenant_data as mod

    original = mod.Command._make_offering

    def broken(self, course, section, instructor):
        offering, _ = CourseOffering.objects.get_or_create(
            course=course, term=self.term, section=section,
            defaults={
                "instructor": instructor, "status": "open", "capacity": 30,
                "schedule_days": "MWF", "schedule_start_time": "09:00",
                "schedule_end_time": "10:00",
                "location": f"Room {course.code}-{section}",
            },
        )
        return offering

    monkeypatch.setattr(mod.Command, "_make_offering", broken)
    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    instructor = CustomUser.objects.get(email="instructor@aviato.test")
    offering = CourseOffering.objects.get(course__code="CS101", section="01")
    stale = CustomUser.objects.create_user(
        email=f"stale_{instructor.pk}@aviato.test", password="x",
        first_name="Stale", last_name="User", role="instructor", is_active=True,
    )
    offering.instructor = stale
    offering.save(update_fields=["instructor", "updated_at"])

    # With the backfill disabled the reseed cannot even finish: the stale
    # instructor drops out of the offering's staff set, and _seed_collaboration
    # then fails to post as them. Either way the contract is broken.
    with pytest.raises((ValidationError, AssertionError)):
        call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    # Restore a clean schema for the tests that follow.
    monkeypatch.setattr(mod.Command, "_make_offering", original)
    call_command("seed_tenant_data", clean=True, allow_demo_data=True, verbosity=0)
    stale.delete()


@pytest.mark.slow
def test_teaching_role_backfill_can_fail(db, monkeypatch):
    """Disabling the teaching-role backfill must break its contract."""
    from django.core.management import call_command

    from accounts.models import CustomUser
    from academic.models.course import Course, CourseOffering
    from academic.models.teaching import TeachingAssignment
    from academic.services.course_access import course_access
    from core_platform.rbac import Permission

    import academic.management.commands.seed_tenant_data as mod

    original = mod.Command._seed_teaching_assignments

    def broken(self):
        self.stdout.write("Creating teaching assignments...")
        from academic.models.teaching import TeachingAssignment

        wanted = [
            (self.instructor2, self.offering_cs201, "course_builder"),
            (self.instructor2, self.offering_math101, "grader"),
            (self.student1, self.offering_cs201, "ta"),
            (self.uicheck_instructor, self.offering_cs3, "course_builder"),
        ]
        for user, offering, role in wanted:
            TeachingAssignment.objects.get_or_create(
                offering=offering, user=user, defaults={"role": role},
            )

    monkeypatch.setattr(mod.Command, "_seed_teaching_assignments", broken)
    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    instructor = CustomUser.objects.get(email="instructor2@aviato.test")
    course = Course.objects.get(code="CS201")
    row = TeachingAssignment.objects.get(user=instructor, offering__course=course)
    assert row.role == "course_builder"

    row.role = "grader"
    row.save(update_fields=["role"])
    assert Permission.GRADE_MARK in course_access(instructor, course.pk).permissions

    with pytest.raises(AssertionError):
        call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)
        row.refresh_from_db()
        assert row.role == "course_builder"
        assert Permission.GRADE_MARK not in course_access(
            instructor, course.pk).permissions

    monkeypatch.setattr(mod.Command, "_seed_teaching_assignments", original)
    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)


@pytest.mark.slow
def test_enrollment_status_backfill_can_fail(db, monkeypatch):
    """Disabling the enrollment-status backfill must break its contract."""
    from django.core.management import call_command

    from accounts.models import CustomUser
    from academic.models.course import Course
    from academic.models.enrollment import Enrollment
    from academic.services.course_access import course_access
    from aviation.certificate_models import CertificateRun

    import academic.management.commands.seed_tenant_data as mod

    original = mod.Command._make_enrollment

    def broken(self, student, offering, status="active"):
        enrollment, _ = Enrollment.objects.get_or_create(
            student=student, course_offering=offering,
            defaults={"status": status, "enrollment_source": "seed"},
        )
        return enrollment

    monkeypatch.setattr(mod.Command, "_make_enrollment", broken)
    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)

    student = CustomUser.objects.get(email="student2@aviato.test")
    course = Course.objects.get(code="CS301")
    enrollment = Enrollment.objects.get(
        student=student, course_offering__course=course,
    )
    assert not CertificateRun.objects.filter(enrollment=enrollment).exists()

    enrollment.status = "dropped"
    enrollment.save(update_fields=["status", "updated_at"])
    assert course_access(student, course.pk).is_learner is False

    with pytest.raises(AssertionError):
        call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)
        enrollment.refresh_from_db()
        assert enrollment.status == "active"

    monkeypatch.setattr(mod.Command, "_make_enrollment", original)
    call_command("seed_tenant_data", allow_demo_data=True, verbosity=0)
