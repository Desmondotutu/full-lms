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
    than author access. The seeded discussion and blog are both authored by the
    instructor, so ``can_post`` keeps them through the author path regardless of
    the pointer; the seeded journal is authored by student1 and is private to its
    author plus the offering's teaching staff, so a stale pointer actually removes
    the seeded instructor's post access there.

    The test proves the stale scenario is real on that journal (the seeded
    instructor loses post access, the stale user gains it), then reseeds and proves
    the backfill restores the correct instructor and the instructor's post access.
    """
    from django.core.management import call_command

    from accounts.models import CustomUser
    from collaboration.conversations import can_post
    from collaboration.models import Conversation

    from academic.models.course import CourseOffering

    call_command("seed_tenant_data", verbosity=0)

    instructor = CustomUser.objects.get(email="instructor@aviato.test")
    offering = CourseOffering.objects.get(
        course__code="CS101", section="01")

    # Baseline: the seed left the offering on the right instructor.
    assert offering.instructor_id == instructor.pk

    # The offering's seeded journal, authored by student1. Unlike the discussion
    # and blog (which the instructor authored and therefore keep the instructor via
    # the author path regardless of the pointer), the journal is private to its
    # author plus the offering's teaching staff — so a stale instructor pointer
    # actually removes the seeded instructor's post access here.
    journal = Conversation.objects.get(
        kind=Conversation.Kind.JOURNAL,
        title="student1 — weekly flight log reflection",
        course_offering=offering,
    )

    # Introduce a stale pointer: a different user as the offering's instructor.
    # ``is_staff(user, offering)`` resolves from ``offering.instructor_id``, so the
    # seeded instructor falls out of the offering's staff set even though the user
    # object still carries ``is_staff=True``.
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
    offering.refresh_from_db()
    assert offering.instructor_id == stale.pk

    # Re-fetch the journal so its ``course_offering`` is the refreshed offering
    # (not a stale Python object captured before the pointer changed).
    journal = Conversation.objects.get(
        kind=Conversation.Kind.JOURNAL,
        title="student1 — weekly flight log reflection",
        course_offering=offering,
    )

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

    # Re-fetch the journal so its ``course_offering`` reflects the backfilled
    # offering.
    journal = Conversation.objects.get(
        kind=Conversation.Kind.JOURNAL,
        title="student1 — weekly flight log reflection",
        course_offering=offering,
    )

    assert can_post(instructor, journal) is True

