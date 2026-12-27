from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("academic", "0052_p3_course_theme"),
    ]

    operations = [
        migrations.AddField(
            model_name="chatchannel",
            name="kind",
            field=models.CharField(
                choices=[("channel", "Channel"), ("dm", "Direct Message")],
                db_index=True,
                default="channel",
                max_length=20,
            ),
        ),
    ]
