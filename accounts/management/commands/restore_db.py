import os

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Load a JSON backup created by backup_db."

    def add_arguments(self, parser):
        parser.add_argument('path', type=str)

    def handle(self, *args, **options):
        path = options['path']
        if not os.path.isabs(path):
            path = os.path.join(settings.BASE_DIR, path)
        if not os.path.exists(path):
            raise SystemExit(f'Backup file not found: {path}')
        call_command('loaddata', path)
        self.stdout.write(self.style.SUCCESS(f'Restored from {path}'))
