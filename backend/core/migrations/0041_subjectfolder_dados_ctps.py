from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0040_department_document_dados_confirmados"),
    ]

    operations = [
        migrations.AddField(
            model_name="subjectfolder",
            name="dados_ctps",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
