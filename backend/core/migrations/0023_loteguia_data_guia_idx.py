from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0022_report_created_at_indexes"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="lotedeguia",
            index=models.Index(fields=["data_guia"], name="loteguia_data_guia_idx"),
        ),
    ]