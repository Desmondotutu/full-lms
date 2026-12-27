# Gradebook column link for assessments (quiz -> gradebook sync).

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('academic', '0052_p3_course_theme'),
        ('assessment', '0020_alter_question_question_type'),
    ]

    operations = [
        migrations.AddField(
            model_name='assessment',
            name='grade_component',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='assessments', to='academic.assessmentcomponent'),
        ),
    ]
