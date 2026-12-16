from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0008_stationdevice"),
    ]

    operations = [
        migrations.AddField(
            model_name="lotedeguia",
            name="oracle_status",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
    ]
