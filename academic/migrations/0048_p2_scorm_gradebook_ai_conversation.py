# P2 items 7/8 (C6 SCORM -> gradebook, C12 AI Conversation item).
# Hand-trimmed: makemigrations also picked up another workstream's
# unmigrated models; those belong to that workstream's migration.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('academic', '0047_p2_likert_cloud_mashup'),
    ]

    operations = [
        migrations.AddField(
            model_name='assessmentcomponent',
            name='scorm_package',
            field=models.ForeignKey(blank=True, help_text='SCORM package whose score feeds this column, if any.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='grade_components', to='academic.scormpackage'),
        ),
        migrations.AlterField(
            model_name='contentitem',
            name='content_type',
            field=models.CharField(choices=[('rich_text', 'Rich Text'), ('video_embed', 'Video Embed'), ('video_link', 'Video Link'), ('document', 'Document Upload'), ('link', 'External Link'), ('activity', 'Embedded Activity'), ('ai_conversation', 'AI Conversation')], max_length=20),
        ),
        migrations.AddConstraint(
            model_name='assessmentcomponent',
            constraint=models.UniqueConstraint(condition=models.Q(('scorm_package__isnull', False)), fields=('course_offering', 'scorm_package'), name='uniq_scorm_component_per_offering'),
        ),
    ]
