import core.models
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0037_alter_guialegado_options_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='departmentdocument',
            name='status',
            field=models.CharField(
                choices=[('pendente', 'Pendente (local)'), ('verificado', 'Verificado (Wasabi)')],
                db_index=True,
                default='verificado',
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name='departmentdocument',
            name='arquivo_local',
            field=models.FileField(
                blank=True,
                max_length=255,
                null=True,
                upload_to=core.models.department_document_upload_path,
            ),
        ),
        migrations.AddField(
            model_name='departmentdocument',
            name='verificado_em',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='departmentdocument',
            name='verificado_por',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='department_documents_verificados',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
