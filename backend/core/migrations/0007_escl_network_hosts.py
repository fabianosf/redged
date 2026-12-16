from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0006_escl_manual_urls"),
    ]

    operations = [
        migrations.AddField(
            model_name="integrationconfig",
            name="escl_network_hosts",
            field=models.TextField(blank=True),
        ),
    ]
