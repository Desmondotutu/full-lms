# P0a: per-criterion rubric scores stored on the assignment grade.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0039_phase5_feedback"),
    ]

    operations = [
        migrations.AddField(
            model_name="assignmentgrade",
            name="rubric_scores",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
