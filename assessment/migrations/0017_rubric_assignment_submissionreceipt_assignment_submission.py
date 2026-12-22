# P0a: rubric -> assignment link; receipts for assignment submissions.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0035_lessonanswer_assignment_activity_assignment_and_more"),
        ("assessment", "0016_assessment_allow_redo_assessment_attempt_on_last_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="rubric",
            name="assignment",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="rubrics",
                to="academic.assignment",
            ),
        ),
        migrations.AlterField(
            model_name="submissionreceipt",
            name="attempt",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="receipt",
                to="assessment.assessmentattempt",
            ),
        ),
        migrations.AddField(
            model_name="submissionreceipt",
            name="assignment_submission",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="receipt",
                to="academic.assignmentsubmission",
            ),
        ),
    ]
