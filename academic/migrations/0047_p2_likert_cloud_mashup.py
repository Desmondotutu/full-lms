# P2 items 2/6/10: Forms Likert scale (E7), cloud-storage picker (C4),
# mashups (C10). Hand-written to exclude pre-existing model drift
# (ContentItem ai_conversation choice, scorm UniqueConstraint) that
# makemigrations also reports; that drift belongs to its own migration.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0046_p1_lesson_pass_mark_default"),
    ]

    operations = [
        migrations.AddField(
            model_name="feedbackquestion",
            name="likert_points",
            field=models.PositiveSmallIntegerField(default=5),
        ),
        migrations.AddField(
            model_name="feedbackquestion",
            name="likert_min_label",
            field=models.CharField(
                blank=True, default="Strongly disagree", max_length=100),
        ),
        migrations.AddField(
            model_name="feedbackquestion",
            name="likert_max_label",
            field=models.CharField(
                blank=True, default="Strongly agree", max_length=100),
        ),
        migrations.AlterField(
            model_name="feedbackquestion",
            name="question_type",
            field=models.CharField(
                choices=[
                    ("text", "Short text"),
                    ("textarea", "Long text"),
                    ("numeric", "Number"),
                    ("multichoice", "Single choice"),
                    ("checkbox", "Checkboxes"),
                    ("dropdown", "Drop-down"),
                    ("yesno", "Yes / No"),
                    ("likert", "Likert scale"),
                ],
                default="text",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="contentitem",
            name="source_provider",
            field=models.CharField(blank=True, default="", max_length=40),
        ),
        migrations.AddField(
            model_name="contentitem",
            name="source_mime_type",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
    ]
