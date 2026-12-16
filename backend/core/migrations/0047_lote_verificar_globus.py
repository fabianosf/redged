from django.db import migrations, models


class Migration(migrations.Migration):
    """Alinha o model Lote com a coluna verificar_globus de core_lote.

    O banco DB_REDGED ja tem esta migracao registrada em django_migrations com este
    mesmo nome (e a coluna criada); o nome precisa ser identico para o Django nao
    tentar recria-la. Em bancos novos (SQLite de teste) ela cria a coluna.
    """

    dependencies = [
        ('core', '0045_lotedeguia_globus_pendente'),
    ]

    operations = [
        migrations.AddField(
            model_name='lote',
            name='verificar_globus',
            field=models.BooleanField(default=True),
        ),
    ]
