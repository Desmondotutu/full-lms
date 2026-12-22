# P2 items 3/4/5: Ultra Document + Knowledge Check attempts (C1/C2/C14),
# course-level progress switch (B12), Learning Object Repository (B14),
# Content Collection (B13). Hand-written to exclude other workstreams'
# unmigrated model drift that makemigrations also reports.

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0048_p2_scorm_gradebook_ai_conversation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="course",
            name="progress_tracking_enabled",
            field=models.BooleanField(
                default=True,
                help_text="Master switch for learner progress tracking in this course.",
            ),
        ),
        migrations.AlterField(
            model_name="contentitem",
            name="content_type",
            field=models.CharField(
                choices=[
                    ("rich_text", "Rich Text"),
                    ("video_embed", "Video Embed"),
                    ("video_link", "Video Link"),
                    ("document", "Document Upload"),
                    ("link", "External Link"),
                    ("activity", "Embedded Activity"),
                    ("ai_conversation", "AI Conversation"),
                    ("ultra_document", "Document (blocks)"),
                ],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="contentblock",
            name="block_type",
            field=models.CharField(
                choices=[
                    ("text", "Text Editor"),
                    ("html", "HTML"),
                    ("knowledge-check", "Knowledge Check"),
                    ("file-upload", "File Upload"),
                    ("cloud-upload", "Cloud Upload"),
                    ("image", "Image"),
                    ("divider", "Divider"),
                    ("link", "Link"),
                ],
                max_length=20,
            ),
        ),
        migrations.CreateModel(
            name="LearningObject",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("body", models.TextField(blank=True,
                                          help_text="Rich-text HTML payload")),
                ("blocks", models.JSONField(
                    blank=True, default=list,
                    help_text="[{block_type, content_json}] document payload")),
                ("external_url", models.URLField(blank=True)),
                ("file", models.FileField(blank=True, null=True,
                                          upload_to="learning_objects/")),
                ("version", models.PositiveIntegerField(default=1)),
                ("tags", models.JSONField(blank=True, default=list)),
                ("visibility", models.CharField(
                    choices=[("private", "Private (owner only)"),
                             ("institution", "Institution"),
                             ("public", "Public")],
                    default="institution", max_length=20)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("institution", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name="learning_objects", to="academic.institution")),
                ("owner", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="learning_objects",
                    to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-updated_at"]},
        ),
        migrations.CreateModel(
            name="ContentCollectionFile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("file", models.FileField(upload_to="content_collection/")),
                ("original_name", models.CharField(max_length=255)),
                ("folder", models.CharField(blank=True, default="",
                                            max_length=255)),
                ("tags", models.JSONField(blank=True, default=list)),
                ("size_bytes", models.PositiveBigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("course", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="collection_files", to="academic.course")),
                ("uploaded_by", models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name="collection_uploads",
                    to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["folder", "original_name"]},
        ),
        migrations.CreateModel(
            name="KnowledgeCheckAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("answers", models.JSONField(default=dict)),
                ("score", models.PositiveSmallIntegerField(default=0)),
                ("total", models.PositiveSmallIntegerField(default=0)),
                ("completed", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("block", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="kc_attempts", to="academic.contentblock")),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="knowledge_check_attempts",
                    to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddField(
            model_name="contentitem",
            name="learning_object",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="linked_items", to="academic.learningobject"),
        ),
        migrations.AddField(
            model_name="contentitem",
            name="source_collection_file",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="inserted_items",
                to="academic.contentcollectionfile"),
        ),
        migrations.AddIndex(
            model_name="knowledgecheckattempt",
            index=models.Index(fields=["block", "user"],
                               name="academic_kn_block_i_idx"),
        ),
    ]
