"""The development logins, in one place.

Every seeder takes its passwords from here, ``manage.py print_dev_credentials``
prints this list (``start-dev.bat`` calls it for its banner), and
``scripts/align_dev_credentials.py`` checks a long-lived development database
against it. Adding or changing a development login means editing only this
module — a password repeated in a seeder, a script and a banner is a password
that eventually disagrees with itself.

These are development fixtures. Nothing here belongs in a deployed tenant.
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


def display_lines() -> list[str]:
    """The credentials as aligned lines, ready to print as-is."""
    width = max(len(email) for email in DEV_CREDENTIALS)
    return [
        f"  {email.ljust(width)}  ({password})"
        for email, password in DEV_CREDENTIALS.items()
    ]
