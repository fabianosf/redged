from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0005_scanner_backend_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="integrationconfig",
            name="escl_manual_urls",
            field=models.TextField(blank=True),
        ),
    ]
