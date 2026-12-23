"""The development logins, in one place.

Every seeder takes its passwords from here, ``manage.py print_dev_credentials``
prints this list (``start-dev.bat`` calls it for its banner), and
``scripts/align_dev_credentials.py`` checks a long-lived development database
against it. Adding or changing a development login means editing only this
module — a password repeated in a seeder, a script and a banner is a password
that eventually disagrees with itself.

These are development fixtures. Nothing here belongs in a deployed tenant.
Every command or script that creates, resets, or prints these logins goes
through :func:`require_demo_data_allowed` first: with ``DEBUG`` off it
refuses to run unless the operator passes ``--allow-demo-data`` for that
one invocation. A flag, not an environment variable, on purpose — an env
var set for a staging demo lingers in the production environment, a flag
typed at a shell does not.
"""
from __future__ import annotations

# Order matters: it is the order the banner and the seed summary print in.
DEV_CREDENTIALS: dict[str, str] = {
    "admin@aviato.test": "admin123",
    "superadmin@aviato.test": "superadmin123",
    "instructor@aviato.test": "instructor123",
    "instructor2@aviato.test": "instructor123",
    "cfi@aviato.test": "cfi123",
    "student1@aviato.test": "student123",
    "student2@aviato.test": "student123",
    "registrar@aviato.test": "registrar123",
    "coordinator@aviato.test": "coordinator123",
    "auditor@aviato.test": "auditor123",
    "observer@aviato.test": "observer123",
    "examiner@aviato.test": "examiner123",
}


def password_for(email: str) -> str:
    """The documented password for ``email``; a KeyError is a missing entry."""
    try:
        return DEV_CREDENTIALS[email]
    except KeyError:
        raise KeyError(
            f"{email!r} has no development password; add it to "
            "core_platform/dev_credentials.py instead of hard-coding one."
        ) from None


def set_dev_password(user) -> None:
    """Give ``user`` its documented password. Does not save."""
    user.set_password(password_for(user.email))


DEMO_DATA_WARNING = (
    "WARNING: demo accounts use known, published passwords "
    "(core_platform/dev_credentials.py), including a superuser. "
    "Development/demo databases only — never production."
)

ALLOW_DEMO_DATA_HELP = (
    "Allow running with DEBUG off. This command creates/resets accounts "
    "with known, published demo passwords; without this flag it refuses "
    "to run when settings.DEBUG is False. Only for a disposable "
    "demo/staging database — never production."
)


def add_allow_demo_data_argument(parser) -> None:
    """Add the shared ``--allow-demo-data`` flag to a command parser."""
    parser.add_argument(
        "--allow-demo-data", action="store_true", help=ALLOW_DEMO_DATA_HELP,
    )


def require_demo_data_allowed(command_name: str, *, allow_demo_data: bool = False) -> None:
    """Refuse to touch demo credentials outside a development database.

    Raises ``CommandError`` when ``settings.DEBUG`` is off and the operator
    did not pass ``--allow-demo-data`` for this invocation. Callers print
    :data:`DEMO_DATA_WARNING` after this returns, so the warning shows in
    every environment that proceeds — DEBUG on included.
    """
    # Imported here, not at module scope: this module is also read by
    # tooling that has no Django settings configured.
    from django.conf import settings
    from django.core.management.base import CommandError

    if settings.DEBUG or allow_demo_data:
        return
    raise CommandError(
        f"{command_name} creates, resets, or prints accounts with known, "
        "published demo passwords (core_platform/dev_credentials.py) and "
        "refuses to run with DEBUG off. If this really is a disposable "
        "demo/staging database, re-run with --allow-demo-data. "
        "Never use it against production."
    )


def display_lines() -> list[str]:
    """The credentials as aligned lines, ready to print as-is."""
    width = max(len(email) for email in DEV_CREDENTIALS)
    return [
        f"  {email.ljust(width)}  ({password})"
        for email, password in DEV_CREDENTIALS.items()
    ]
