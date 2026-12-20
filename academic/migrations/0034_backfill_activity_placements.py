"""Backfill Activity placements and default sections for existing content."""
from django.db import migrations


def backfill(apps, schema_editor):
    CourseSection = apps.get_model("academic", "CourseSection")
    ContentItem = apps.get_model("academic", "ContentItem")
    Activity = apps.get_model("academic", "Activity")
    Assessment = apps.get_model("assessment", "Assessment")

    def default_section(course_id):
        section = CourseSection.objects.filter(course_id=course_id).order_by("order", "id").first()
        if section is None:
            section = CourseSection.objects.create(
                course_id=course_id, title="General", order=0, is_visible=True,
            )
        return section

    for item in ContentItem.objects.all().iterator():
        if Activity.objects.filter(content_item_id=item.id).exists():
            continue
        course_id = item.module.course_id
        section = default_section(course_id)
        Activity.objects.create(
            course_id=course_id,
            section_id=section.id,
            activity_type="content_item",
            content_item_id=item.id,
            title=item.title,
            order=item.order,
            is_visible=item.is_published,
            release_at=item.release_at,
            hide_at=item.hide_at,
            completion_mode="manual",
        )

    for assessment in Assessment.objects.all().iterator():
        if Activity.objects.filter(assessment_id=assessment.id).exists():
            continue
        offering = assessment.course_offering
        course_id = offering.course_id
        section = default_section(course_id)
        Activity.objects.create(
            course_id=course_id,
            section_id=section.id,
            activity_type="assessment",
            assessment_id=assessment.id,
            title=assessment.title,
            order=0,
            is_visible=assessment.status == "published",
            completion_mode="manual",
        )


class Migration(migrations.Migration):

    dependencies = [
        ("academic", "0033_course_format_activity_activitycompletionrule_and_more"),
        ("assessment", "0014_alter_assessment_passing_score_pct"),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
