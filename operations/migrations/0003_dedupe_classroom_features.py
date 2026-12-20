from django.db import migrations


def dedupe_features(apps, schema_editor):
    Classroom = apps.get_model('operations', 'Classroom')
    for room in Classroom.objects.all():
        equipment = list(room.equipment or [])
        accessibility = list(room.accessibility_features or [])
        acc_set = set(accessibility)
        new_equipment = [item for item in equipment if item not in acc_set]
        if new_equipment != equipment:
            room.equipment = new_equipment
            room.save(update_fields=['equipment'])


def reverse_dedupe(apps, schema_editor):
    # Data change is not safely reversible.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ('operations', '0002_classroominstructorassignment_and_more'),
    ]

    operations = [
        migrations.RunPython(dedupe_features, reverse_dedupe),
    ]
