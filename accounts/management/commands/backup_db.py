import json
import os
from datetime import datetime

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Write a JSON backup of the database to backups/."

    def add_arguments(self, parser):
        parser.add_argument('--output', type=str, default=None)

    def handle(self, *args, **options):
        backup_dir = os.path.join(settings.BASE_DIR, 'backups')
        os.makedirs(backup_dir, exist_ok=True)
        if options['output']:
            path = options['output']
        else:
            stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            path = os.path.join(backup_dir, f'backup_{stamp}.json')
        with open(path, 'w', encoding='utf-8') as f:
            call_command('dumpdata', '--natural-foreign', '--natural-primary', stdout=f)
        self.stdout.write(self.style.SUCCESS(f'Backup written to {path}'))
