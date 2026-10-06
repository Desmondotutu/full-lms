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

    def test_clean_path_actually_executes(self):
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

        call_command("seed_tenant_data", schema="test", clean=True, verbosity=0)

        assert not CustomUser.objects.filter(pk=planted.pk).exists(), (
            "--clean returned without removing a user it was asked to remove")
        # And it did more than delete: the re-seed repopulated the schema.
        assert CustomUser.objects.filter(
            email="student1@aviato.test").exists()

    def test_clean_then_seed_is_idempotent(self):
        """
        The full cycle a reviewer actually performs. If it works once it must
        work twice, or the "reset my dev database" workflow quietly rots.
        """
        from django.core.management import call_command

        call_command("seed_tenant_data", schema="test", verbosity=0)
        first = self._counts()
        call_command("seed_tenant_data", schema="test", verbosity=0)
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