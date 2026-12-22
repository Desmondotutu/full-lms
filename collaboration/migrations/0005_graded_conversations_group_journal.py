# P1 item 10: graded discussions/journals (points, gradebook link,
# group journal) + per-student ConversationGrade.
# Academic dependency pinned to the committed 0042: the FK targets
# (AssessmentComponent, CourseGroup, ScoreEntry) all predate it, and a
# concurrent uncommitted academic migration must not become a
# prerequisite for this one.

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('academic', '0042_originality_assignment_submission'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('collaboration', '0004_conversation_assignment_assessment'),
    ]

    operations = [
        migrations.CreateModel(
            name='ConversationGrade',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('score', models.DecimalField(blank=True, decimal_places=2, help_text='Null = feedback only / grade cleared.', max_digits=7, null=True)),
                ('feedback', models.TextField(blank=True)),
                ('graded_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'collaboration_conversation_grades',
                'ordering': ['conversation_id', 'student__last_name', 'student_id'],
            },
        ),
        migrations.AddField(
            model_name='conversation',
            name='grade_component',
            field=models.ForeignKey(blank=True, help_text='Gradebook column created on the first grade.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='conversations', to='academic.assessmentcomponent'),
        ),
        migrations.AddField(
            model_name='conversation',
            name='grade_weight',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Gradebook weight (percent) of the linked component. Defaults to points_possible (capped at 100) when points are set without a weight.', max_digits=5, null=True),
        ),
        migrations.AddField(
            model_name='conversation',
            name='group',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='journal_conversations', to='academic.coursegroup'),
        ),
        migrations.AddField(
            model_name='conversation',
            name='points_possible',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Points possible when graded. Null = ungraded.', max_digits=7, null=True),
        ),
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.CheckConstraint(check=models.Q(('points_possible__isnull', True), ('points_possible__gt', 0), _connector='OR'), name='collab_points_possible_positive'),
        ),
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.CheckConstraint(check=models.Q(('grade_weight__isnull', True), models.Q(('grade_weight__gt', 0), ('grade_weight__lte', 100)), _connector='OR'), name='collab_grade_weight_range'),
        ),
        migrations.AddField(
            model_name='conversationgrade',
            name='conversation',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='grades', to='collaboration.conversation'),
        ),
        migrations.AddField(
            model_name='conversationgrade',
            name='graded_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='conversation_grades_given', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='conversationgrade',
            name='score_entry',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='conversation_grades', to='academic.scoreentry'),
        ),
        migrations.AddField(
            model_name='conversationgrade',
            name='student',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='conversation_grades', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddIndex(
            model_name='conversationgrade',
            index=models.Index(fields=['student', 'conversation'], name='collaborati_student_e76327_idx'),
        ),
        migrations.AddConstraint(
            model_name='conversationgrade',
            constraint=models.CheckConstraint(check=models.Q(('score__isnull', True), ('score__gte', 0), _connector='OR'), name='collab_grade_score_non_negative'),
        ),
        migrations.AlterUniqueTogether(
            name='conversationgrade',
            unique_together={('conversation', 'student')},
        ),
    ]
