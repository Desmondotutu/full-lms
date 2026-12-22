# P0c: originality checks for assignment submissions + per-assignment
# auto-check toggle. OriginalityReport.attempt becomes nullable so a
# report can target an assignment submission instead of an attempt.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0041_assignment_class_conversations_enabled"),
    ]

    operations = [
        migrations.AddField(
            model_name="assignment",
            name="originality_check_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name="originalityreport",
            name="attempt",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="originality_reports",
                to="assessment.assessmentattempt",
            ),
        ),
        migrations.AddField(
            model_name="originalityreport",
            name="assignment_submission",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="originality_reports",
                to="academic.assignmentsubmission",
            ),
        ),
    ]
