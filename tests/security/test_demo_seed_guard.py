"""Production guard on the demo seeders (perfection pass, workstream D).

``seed_demo_data`` creates accounts — including a superuser — with the
known, published passwords in ``core_platform/dev_credentials.py``. That
is fine on a development database and a standing invitation anywhere
else, so with ``DEBUG`` off the seed (and the other commands that
create, reset, or print those logins) must refuse unless the operator
passes ``--allow-demo-data`` for that one invocation. With ``DEBUG`` on,
behaviour is unchanged apart from a warning on stderr.

``audit_settings`` sets ``DEBUG=True`` but the test runner forces it
off; either way each test pins the value it means with
``override_settings`` rather than inheriting it.
"""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings


def _call(name, **options):
    stdout, stderr = io.StringIO(), io.StringIO()
    call_command(name, stdout=stdout, stderr=stderr, **options)
    return stdout.getvalue(), stderr.getvalue()


class TestSeedDemoDataGuard:
    def test_refuses_with_debug_off_and_no_flag(self, db):
        from accounts.models import CustomUser

        with override_settings(DEBUG=False):
            with pytest.raises(CommandError, match="--allow-demo-data"):
                _call("seed_demo_data", verbosity=0)

        assert not CustomUser.objects.filter(
            email="admin@aviato.test").exists()

    def test_refused_clean_deletes_nothing(self, db):
        """The guard runs before --clean: a refused run is a no-op."""
        from accounts.models import CustomUser

        planted = CustomUser.objects.create_user(
            email="planted@example.test", password="not-a-demo-password",
            first_name="Planted", last_name="User", role="student",
            is_active=True,
        )

        with override_settings(DEBUG=False):
            with pytest.raises(CommandError, match="--allow-demo-data"):
                _call("seed_demo_data", clean=True, verbosity=0)

        assert CustomUser.objects.filter(pk=planted.pk).exists()

    def test_alias_refuses_with_debug_off_and_no_flag(self, db):
        with override_settings(DEBUG=False):
            with pytest.raises(CommandError, match="seed_tenant_data"):
                _call("seed_tenant_data", verbosity=0)

    def test_succeeds_with_debug_off_and_flag(self, db):
        from accounts.models import CustomUser

        with override_settings(DEBUG=False):
            _stdout, stderr = _call(
                "seed_demo_data", allow_demo_data=True, verbosity=0)

        admin = CustomUser.objects.get(email="admin@aviato.test")
        assert admin.check_password("admin123")
        assert "WARNING" in stderr
        assert "known, published passwords" in stderr

    def test_succeeds_with_debug_on_and_warns(self, db):
        from accounts.models import CustomUser

        with override_settings(DEBUG=True):
            _stdout, stderr = _call("seed_demo_data", verbosity=0)

        assert CustomUser.objects.filter(
            email="superadmin@aviato.test", is_superuser=True).exists()
        assert "WARNING" in stderr
        assert "known, published passwords" in stderr


class TestPrintDevCredentialsGuard:
    def test_refuses_with_debug_off_and_no_flag(self):
        with override_settings(DEBUG=False):
            with pytest.raises(CommandError, match="--allow-demo-data"):
                _call("print_dev_credentials")

    def test_succeeds_with_debug_off_and_flag(self):
        with override_settings(DEBUG=False):
            stdout, stderr = _call(
                "print_dev_credentials", allow_demo_data=True)

        assert "admin@aviato.test" in stdout
        assert "WARNING" in stderr

    def test_succeeds_with_debug_on_and_warns(self):
        with override_settings(DEBUG=True):
            stdout, stderr = _call("print_dev_credentials")

        assert "admin@aviato.test" in stdout
        # Warning on stderr: stdout stays the plain list the banner reads.
        assert "WARNING" not in stdout
        assert "WARNING" in stderr


class TestSeedCourseDemoGuard:
    def test_refuses_with_debug_off_and_no_flag(self, db):
        with override_settings(DEBUG=False):
            with pytest.raises(CommandError, match="--allow-demo-data"):
                _call("seed_course_demo", offering=1)

    def test_flag_gets_past_the_guard(self, db):
        """With the flag the guard passes; the missing offering is what fails."""
        with override_settings(DEBUG=False):
            with pytest.raises(CommandError, match="No matching course offering"):
                _call("seed_course_demo", offering=1, allow_demo_data=True)


def test_help_documents_the_flag():
    from academic.management.commands.seed_demo_data import Command

    help_text = Command().create_parser("manage.py", "seed_demo_data").format_help()
    assert "--allow-demo-data" in help_text
    assert "DEBUG" in help_text
