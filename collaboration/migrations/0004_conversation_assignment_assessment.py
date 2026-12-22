# P0c: anchor a class conversation to an assignment or a test
# (assessment), one thread per anchor.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0041_assignment_class_conversations_enabled"),
        ("assessment", "0018_assessment_class_conversations_enabled"),
        ("collaboration", "0003_conversation_content_item_alter_conversation_kind"),
    ]

    operations = [
        migrations.AddField(
            model_name="conversation",
            name="assignment",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="class_conversations",
                to="academic.assignment",
            ),
        ),
        migrations.AddField(
            model_name="conversation",
            name="assessment",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="class_conversations",
                to="assessment.assessment",
            ),
        ),
        migrations.AddConstraint(
            model_name="conversation",
            constraint=models.UniqueConstraint(
                condition=models.Q(assignment__isnull=False),
                fields=("assignment",),
                name="collab_one_class_conversation_per_assignment",
            ),
        ),
        migrations.AddConstraint(
            model_name="conversation",
            constraint=models.UniqueConstraint(
                condition=models.Q(assessment__isnull=False),
                fields=("assessment",),
                name="collab_one_class_conversation_per_assessment",
            ),
        ),
    ]
