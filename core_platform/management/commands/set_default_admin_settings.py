import copy

from django.core.management.base import BaseCommand

from core_platform.models import AdminSetting, set_setting
from core_platform.system_settings import DEFAULT_SYSTEM_SETTINGS


class Command(BaseCommand):
    help = "Set default admin settings for D3/D5 rulings"

    def handle(self, *args, **options):
        # Defaults live in core_platform.system_settings (the same values
        # the System Settings API serves when nothing is stored), so the
        # seed can never drift from the API/page defaults. Existing rows
        # are left untouched.
        for key, value in DEFAULT_SYSTEM_SETTINGS.items():
            if AdminSetting.objects.filter(key=key).exists():
                self.stdout.write(f"[INFO] {key} already exists")
            else:
                set_setting(key, copy.deepcopy(value))
                self.stdout.write(self.style.SUCCESS(f"[OK] Set {key}"))
