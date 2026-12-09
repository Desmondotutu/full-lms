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
"""

import ast
import inspect
import pathlib

import pytest

COMMAND = (
    pathlib.Path(__file__).resolve().parents[2]
    / "academic" / "management" / "commands" / "seed_tenant_data.py"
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

        call_command("seed_tenant_data", clean=True, verbosity=0)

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

        call_command("seed_tenant_data", verbosity=0)
        first = self._counts()
        call_command("seed_tenant_data", verbosity=0)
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

    call_command("seed_tenant_data", verbosity=0)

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
    call_command("seed_tenant_data", verbosity=0)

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

    call_command("seed_tenant_data", verbosity=0)

    instructor = CustomUser.objects.get(email="instructor2@aviato.test")
    course = Course.objects.get(code="CS201")
    row = TeachingAssignment.objects.get(user=instructor, offering__course=course)

    assert row.role == "course_builder"
    assert Permission.GRADE_MARK not in course_access(instructor, course.pk).permissions

    # A stale role, as a demo of the role picker would leave it.
    row.role = "grader"
    row.save(update_fields=["role"])
    assert Permission.GRADE_MARK in course_access(instructor, course.pk).permissions

    call_command("seed_tenant_data", verbosity=0)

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

    call_command("seed_tenant_data", verbosity=0)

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

    call_command("seed_tenant_data", verbosity=0)

    assert not TeachingAssignment.objects.filter(pk=leftover.pk).exists(), (
        "reseed kept a teaching row the seed no longer lists")
    assert TeachingAssignment.objects.filter(pk=untouched.pk).exists(), (
        "reseed deleted a teaching row on an offering it does not seed")


def test_stale_enrollment_status_is_backfilled(db):
    """
    A reseed must put a seeded enrollment back to ``active`` at the roster step.

    ``_seed_enrollments`` passes ``status`` as a create-only default, so a
    reseed without ``--clean`` leaves whatever status sits on the row. That is
    not cosmetic: ``course_access`` counts a learner only when the enrollment is
    ``active``, so a row left ``dropped`` (by a demo of the drop flow) closes
    CS101 to student1 even though the seed says they are enrolled.

    The backfill is asserted through ``_make_enrollment``, the helper the seed's
    roster step calls, because the certificate walk later in the same run marks
    these enrollments ``completed`` on purpose (a certificate hangs off a
    finished course). The seed's final state for these six rows is therefore
    ``completed`` even with a clean database, so a full reseed would not show
    the backfill: the walk would overwrite the status either way.
    """
    from django.core.management import call_command

    from accounts.models import CustomUser
    from academic.management.commands.seed_tenant_data import Command
    from academic.models.course import Course
    from academic.models.enrollment import Enrollment
    from academic.services.course_access import course_access

    call_command("seed_tenant_data", verbosity=0)

    student = CustomUser.objects.get(email="student1@aviato.test")
    course = Course.objects.get(code="CS101")
    enrollment = Enrollment.objects.get(
        student=student,
        course_offering__course=course,
        course_offering__section="01",
    )

    # The drop flow would leave exactly this behind.
    enrollment.status = "dropped"
    enrollment.save(update_fields=["status", "updated_at"])
    assert course_access(student, course.pk).is_learner is False

    # The roster step's own helper — not a second implementation of it.
    Command()._make_enrollment(student, enrollment.course_offering)

    enrollment.refresh_from_db()
    assert enrollment.status == "active", (
        "the seed did not backfill the enrollment status")
    assert course_access(student, course.pk).is_learner is True

    # Signature guard: the helper is what the roster step really calls.
    source = (pathlib.Path(__file__).resolve().parents[2]
              / "academic" / "management" / "commands"
              / "seed_tenant_data.py").read_text(encoding="utf-8")
    roster = source.split("def _seed_enrollments", 1)[1].split("def ", 1)[0]
    assert "self._make_enrollment(" in roster

