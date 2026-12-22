# P0c: class-conversation toggle on assessments/tests (mutually exclusive
# with anonymous grading, enforced in Assessment.clean() and the serializer).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("assessment", "0017_rubric_assignment_submissionreceipt_assignment_submission"),
    ]

    operations = [
        migrations.AddField(
            model_name="assessment",
            name="class_conversations_enabled",
            field=models.BooleanField(
                default=False,
                help_text="Allow a class conversation thread on this test. "
                          "Cannot be combined with anonymous grading.",
            ),
        ),
    ]
