"""Print the development logins documented in core_platform/dev_credentials.py.

``start-dev.bat`` calls this instead of echoing its own copy of the passwords,
so the banner cannot drift from what the seeders actually set.
"""

from django.core.management.base import BaseCommand

from core_platform.dev_credentials import display_lines


class Command(BaseCommand):
    help = "Print the development logins from core_platform/dev_credentials.py."

    def handle(self, *args, **options):
        self.stdout.write("Development logins (password shown in parentheses):")
        for line in display_lines():
            self.stdout.write(line)
