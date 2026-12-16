from django.db import migrations, models


def seed_guias_legado_permissions(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    seeds = {
        "Administradores": {"can_read": True, "can_write": True, "can_execute": True},
        "Digitalizadores": {"can_read": True, "can_write": False, "can_execute": False},
        "Somente Consulta": {"can_read": True, "can_write": False, "can_execute": False},
    }
    for group_name, flags in seeds.items():
        group, _ = Group.objects.get_or_create(name=group_name)
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="guias_legado",
            defaults=flags,
        )


def unseed_guias_legado_permissions(apps, schema_editor):
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    GroupModulePermission.objects.filter(module="guias_legado").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0019_activitylog_action_choices"),
    ]

    operations = [
        migrations.CreateModel(
            name="GuiaLegado",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("guia", models.CharField(db_index=True, max_length=255)),
                ("pag_ini", models.CharField(blank=True, default="", max_length=32)),
                ("pag_fim", models.CharField(blank=True, default="", max_length=32)),
                ("empresa", models.CharField(blank=True, default="", max_length=255)),
                ("data_viagem", models.DateField(blank=True, db_index=True, null=True)),
                ("linha", models.CharField(blank=True, default="", max_length=255)),
                ("carro", models.CharField(blank=True, default="", max_length=255)),
                ("placa", models.CharField(blank=True, default="", max_length=32)),
                ("matricula_motorista", models.CharField(blank=True, default="", max_length=255)),
                ("nome_motorista", models.CharField(blank=True, default="", max_length=255)),
                ("matricula_cobrador", models.CharField(blank=True, default="", max_length=255)),
                ("nome_cobrador", models.CharField(blank=True, default="", max_length=255)),
                ("caixa", models.CharField(blank=True, db_index=True, default="", max_length=64)),
                ("arquivo", models.CharField(blank=True, default="", max_length=1024)),
                ("ano", models.PositiveIntegerField(blank=True, db_index=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "guia legado",
                "verbose_name_plural": "guias legado",
                "ordering": ["-id"],
            },
        ),
        migrations.AddIndex(
            model_name="guialegado",
            index=models.Index(fields=["guia"], name="guialegado_guia_idx"),
        ),
        migrations.AddIndex(
            model_name="guialegado",
            index=models.Index(fields=["arquivo"], name="guialegado_arquivo_idx"),
        ),
        migrations.AddIndex(
            model_name="guialegado",
            index=models.Index(fields=["ano", "caixa"], name="guialegado_ano_caixa_idx"),
        ),
        migrations.AlterField(
            model_name="groupmodulepermission",
            name="module",
            field=models.CharField(
                choices=[
                    ("guias", "Guias"),
                    ("guias_lote", "Guia do lote"),
                    ("guias_legado", "Guias legado"),
                    ("lotes", "Lotes"),
                    ("caixas", "Caixas"),
                    ("digitalizacao", "Digitalizacao"),
                    ("conferencia", "Conferencia"),
                    ("relatorios", "Relatorios"),
                    ("admin", "Administracao"),
                ],
                max_length=32,
            ),
        ),
        migrations.RunPython(seed_guias_legado_permissions, unseed_guias_legado_permissions),
    ]
