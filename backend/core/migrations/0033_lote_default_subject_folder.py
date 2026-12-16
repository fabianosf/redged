from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0032_enrich_dp_document_types"),
    ]

    operations = [
        migrations.AddField(
            model_name="lote",
            name="default_subject_folder",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="lotes_padrao",
                to="core.subjectfolder",
            ),
        ),
    ]
