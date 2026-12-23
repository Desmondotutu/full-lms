"""Print the development logins documented in core_platform/dev_credentials.py.

``start-dev.bat`` calls this instead of echoing its own copy of the passwords,
so the banner cannot drift from what the seeders actually set.

These are known, published passwords, so with ``DEBUG`` off the command
refuses to print them unless ``--allow-demo-data`` is passed for that one
invocation (see ``core_platform.dev_credentials.require_demo_data_allowed``).
The warning goes to stderr so stdout stays the plain credential list the
banner consumes.
"""
from django.core.management.base import BaseCommand

from core_platform.dev_credentials import (
    DEMO_DATA_WARNING,
    add_allow_demo_data_argument,
    display_lines,
    require_demo_data_allowed,
)


class Command(BaseCommand):
    help = (
        "Print the development logins from core_platform/dev_credentials.py. "
        "Refuses with DEBUG off unless --allow-demo-data is passed."
    )

    def add_arguments(self, parser):
        add_allow_demo_data_argument(parser)

    def handle(self, *args, **options):
        require_demo_data_allowed(
            "print_dev_credentials",
            allow_demo_data=options["allow_demo_data"],
        )
        self.stderr.write(self.style.WARNING(DEMO_DATA_WARNING))
        self.stdout.write("Development logins (password shown in parentheses):")
        for line in display_lines():
            self.stdout.write(line)
