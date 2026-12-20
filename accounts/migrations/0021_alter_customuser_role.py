"""Alter ``CustomUser.role`` choices for the renamed role slug.

Companion schema half of 0020 (which rewrites the *data*): 0020 renamed
``tenant_admin`` → ``institution_admin`` in the role catalogue and in
every user row, but the field's ``choices`` tuple also carries the slug,
so this migration updates the field definition to match. Choices are
validation-only (no DB constraint), so this is a no-op on stored data.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0020_rename_tenant_admin_to_institution_admin"),
    ]

    operations = [
        migrations.AlterField(
            model_name="customuser",
            name="role",
            field=models.CharField(
                choices=[
                    ("platform_admin", "System Administrator"),
                    ("institution_admin", "Institution Administrator"),
                    ("compliance_officer", "Compliance Officer"),
                    ("ai_administrator", "AI Administrator"),
                    ("transcript_officer", "Transcript Officer"),
                    ("training_coordinator", "Training Coordinator"),
                    ("course_admin", "Course Admin"),
                    ("user_admin", "User Admin"),
                    ("chief_flight_instructor", "Chief Flight Instructor"),
                    ("examiner", "Examiner"),
                    ("instructor", "Instructor"),
                    ("student", "Student"),
                    ("guest", "Guest"),
                ],
                default="student",
                max_length=32,
            ),
        ),
    ]
