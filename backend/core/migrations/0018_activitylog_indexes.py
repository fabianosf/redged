# Generated manually for ActivityLog composite indexes.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0017_group_module_permission"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="activitylog",
            index=models.Index(
                fields=["-created_at", "action"],
                name="actlog_created_action_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="activitylog",
            index=models.Index(
                fields=["action", "entity_type"],
                name="actlog_action_entity_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="activitylog",
            index=models.Index(
                fields=["entity_type", "-created_at"],
                name="actlog_entity_created_idx",
            ),
        ),
    ]
