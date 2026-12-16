from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0021_caixa_legado_obsoleto"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="guia",
            index=models.Index(fields=["-created_at"], name="guia_created_at_idx"),
        ),
        migrations.AddIndex(
            model_name="guia",
            index=models.Index(
                fields=["created_by", "-created_at"], name="guia_created_by_at_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="lotedeguia",
            index=models.Index(fields=["-created_at"], name="loteguia_created_at_idx"),
        ),
        migrations.AddIndex(
            model_name="scandocument",
            index=models.Index(fields=["-created_at"], name="scandoc_created_at_idx"),
        ),
    ]