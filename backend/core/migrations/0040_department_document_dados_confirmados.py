import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0039_department_document_dados_extraidos'),
    ]

    operations = [
        migrations.AddField(
            model_name='departmentdocument',
            name='dados_confirmados',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='departmentdocument',
            name='dados_confirmados_em',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='departmentdocument',
            name='dados_confirmados_por',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='department_documents_dados_confirmados',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
