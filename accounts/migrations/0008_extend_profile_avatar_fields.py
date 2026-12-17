from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0007_customuser_notification_preferences"),
    ]

    operations = [
        # The legacy profile_picture column is superseded by `avatar`.
        migrations.RemoveField(
            model_name="profile",
            name="profile_picture",
        ),
        migrations.AddField(
            model_name="profile",
            name="avatar",
            field=models.ImageField(
                blank=True,
                help_text="Profile photo shown across the platform (chats, rosters, header).",
                null=True,
                upload_to="avatars/%Y/%m/",
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="job_title",
            field=models.CharField(
                blank=True,
                help_text="e.g. 'Associate Professor' or 'Graduate Student'.",
                max_length=120,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="pronouns",
            field=models.CharField(
                blank=True,
                help_text="e.g. 'she/her' — optional, shown next to the display name.",
                max_length=40,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="phone_number_secondary",
            field=models.CharField(
                blank=True,
                help_text="Optional second contact number (the primary lives on the user).",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="timezone",
            field=models.CharField(
                blank=True,
                default="UTC",
                help_text="IANA zone used to render dates for this user, e.g. 'Africa/Lagos'.",
                max_length=64,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="website_url",
            field=models.URLField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name="profile",
            name="linkedin_url",
            field=models.URLField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name="profile",
            name="office_location",
            field=models.CharField(
                blank=True,
                help_text="Physical office / room — useful for instructors and staff.",
                max_length=120,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, null=True),
        ),
        migrations.AddField(
            model_name="profile",
            name="updated_at",
            field=models.DateTimeField(auto_now=True, null=True),
        ),
        migrations.AlterField(
            model_name="profile",
            name="bio",
            field=models.TextField(
                blank=True,
                help_text="Short self-introduction shown on the profile card.",
                max_length=2000,
            ),
        ),
        migrations.AlterField(
            model_name="profile",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True),
        ),
        migrations.AlterField(
            model_name="profile",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AddIndex(
            model_name="profile",
            index=models.Index(fields=["user"], name="profile_user_idx"),
        ),
    ]
