from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0034_prontuario_colaborador"),
    ]

    operations = [
        migrations.AddField(
            model_name="departmentdocument",
            name="data_emissao",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="departmentdocument",
            name="data_validade",
            field=models.DateField(
                blank=True,
                db_index=True,
                help_text="Se preenchida, entra nas pendencias Critico/Vencendo.",
                null=True,
            ),
        ),
    ]
