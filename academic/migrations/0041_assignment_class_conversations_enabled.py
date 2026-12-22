# P0c: class-conversation toggle on assignments (mutually exclusive with
# blind marking, enforced in Assignment.clean()).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0040_assignmentgrade_rubric_scores"),
    ]

    operations = [
        migrations.AddField(
            model_name="assignment",
            name="class_conversations_enabled",
            field=models.BooleanField(default=False),
        ),
    ]
