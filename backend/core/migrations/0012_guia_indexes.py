from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0011_seed_departments"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="guia",
            index=models.Index(fields=["data_guia"], name="guia_data_idx"),
        ),
        migrations.AddIndex(
            model_name="guia",
            index=models.Index(fields=["guia"], name="guia_numero_idx"),
        ),
        migrations.AddIndex(
            model_name="guia",
            index=models.Index(fields=["matricula_motorista"], name="guia_matricula_idx"),
        ),
        migrations.AddIndex(
            model_name="guia",
            index=models.Index(fields=["nome_motorista"], name="guia_motorista_idx"),
        ),
        migrations.AddIndex(
            model_name="guia",
            index=models.Index(fields=["carro"], name="guia_carro_idx"),
        ),
    ]
