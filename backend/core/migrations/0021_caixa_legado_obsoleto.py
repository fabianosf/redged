from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0020_guialegado_and_module"),
    ]

    operations = [
        migrations.AddField(
            model_name="caixa",
            name="legado",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="caixa",
            name="obsoleto",
            field=models.BooleanField(default=False),
        ),
    ]
