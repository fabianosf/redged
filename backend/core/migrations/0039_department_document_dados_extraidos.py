from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0038_department_document_verificacao'),
    ]

    operations = [
        migrations.AddField(
            model_name='departmentdocument',
            name='dados_extraidos',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='departmentdocument',
            name='dados_lidos_em',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
