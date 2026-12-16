from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0004_integration_config"),
    ]

    operations = [
        migrations.AddField(
            model_name="integrationconfig",
            name="naps2_console_path",
            field=models.CharField(blank=True, max_length=1024),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="scanner_backend",
            field=models.CharField(blank=True, max_length=16),
        ),
    ]
