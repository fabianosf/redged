from django.db import migrations, models


class Migration(migrations.Migration):
    """Alinha o model com as colunas globus_* de core_lotedeguia.

    O banco DB_REDGED ja tem esta migracao registrada em django_migrations com este
    mesmo nome (e as colunas criadas); o nome precisa ser identico para o Django nao
    tentar recria-las. Em bancos novos (SQLite de teste) ela cria as colunas.
    """

    dependencies = [
        ('core', '0044_subjectfolder_data_emissao_cnh_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='lotedeguia',
            name='globus_pendente',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='lotedeguia',
            name='globus_tentativas',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='lotedeguia',
            name='globus_ultima_tentativa',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
