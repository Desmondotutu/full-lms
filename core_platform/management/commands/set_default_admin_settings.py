from django.core.management.base import BaseCommand
from core_platform.models import AdminSetting, set_setting


class Command(BaseCommand):
    help = "Set default admin settings for D3/D5 rulings"

    def handle(self, *args, **options):
        # D5: Default course map covered rule (Option A)
        if not AdminSetting.objects.filter(key="course_map_covered_rule").exists():
            set_setting(
                "course_map_covered_rule",
                {
                    "rule": "content_completed_and_graded_submitted",
                    "description": "Option A: content completed + graded item submitted"
                }
            )
            self.stdout.write(self.style.SUCCESS(
                "[OK] Set course_map_covered_rule to Option A"
            ))
        else:
            self.stdout.write("[INFO] course_map_covered_rule already exists")

        # D3: Default workflow authoring roles
        if not AdminSetting.objects.filter(key="workflow_authoring_roles").exists():
            set_setting(
                "workflow_authoring_roles",
                {
                    "roles": ["platform_admin", "head_of_training", "qm"],
                    "description": "Admin, Head of Training, and Quality Manager may author templates"
                }
            )
            self.stdout.write(self.style.SUCCESS(
                "[OK] Set workflow_authoring_roles"
            ))
        else:
            self.stdout.write("[INFO] workflow_authoring_roles already exists")

        # D3: Default workflow custom events allowed
        if not AdminSetting.objects.filter(key="workflow_custom_events_allowed").exists():
            set_setting(
                "workflow_custom_events_allowed",
                {
                    "allowed": False,
                    "description": "Custom templates may only reference existing KNOWN_EVENTS"
                }
            )
            self.stdout.write(self.style.SUCCESS(
                "[OK] Set workflow_custom_events_allowed to False"
            ))
        else:
            self.stdout.write("[INFO] workflow_custom_events_allowed already exists")
