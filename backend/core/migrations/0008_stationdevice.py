from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0007_escl_network_hosts"),
    ]

    operations = [
        migrations.CreateModel(
            name="StationDevice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("station_id", models.CharField(max_length=64)),
                ("station_name", models.CharField(blank=True, max_length=255)),
                (
                    "kind",
                    models.CharField(
                        choices=[("scanner", "Scanner"), ("printer", "Impressora")],
                        max_length=16,
                    ),
                ),
                ("device_id", models.CharField(max_length=64)),
                ("agent_device", models.CharField(blank=True, max_length=512)),
                ("label", models.CharField(max_length=512)),
                ("driver", models.CharField(blank=True, max_length=64)),
                ("connection", models.CharField(blank=True, max_length=16)),
                ("is_default", models.BooleanField(default=False)),
                ("dismissed", models.BooleanField(default=False)),
                ("last_seen", models.DateTimeField(auto_now=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="station_devices",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "dispositivo da estacao",
                "verbose_name_plural": "dispositivos da estacao",
                "ordering": ["kind", "-is_default", "label"],
            },
        ),
        migrations.AddConstraint(
            model_name="stationdevice",
            constraint=models.UniqueConstraint(
                fields=("user", "station_id", "kind", "device_id"),
                name="uniq_station_device_per_user",
            ),
        ),
    ]
