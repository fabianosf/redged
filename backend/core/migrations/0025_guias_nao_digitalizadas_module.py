"""Modulo guias_nao_digitalizadas + labels PT-BR na matriz de permissoes."""

from django.db import migrations, models

MODULE_CHOICES = [
    ("guias", "Guias"),
    ("guias_lote", "Guia do lote"),
    ("guias_legado", "Guias legado"),
    ("guias_nao_digitalizadas", "Guias não digitalizadas"),
    ("lotes", "Lotes"),
    ("caixas", "Caixas"),
    ("digitalizacao", "Digitalização"),
    ("conferencia", "Conferência"),
    ("relatorios", "Relatórios"),
    ("admin", "Administração"),
]


def seed_guias_nao_digitalizadas_module(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    seeds = {
        "Administradores": {"can_read": True, "can_write": True, "can_execute": True},
        "Digitalizadores": {"can_read": True, "can_write": False, "can_execute": False},
        "Somente Consulta": {"can_read": False, "can_write": False, "can_execute": False},
    }
    for group_name, flags in seeds.items():
        group = Group.objects.filter(name=group_name).first()
        if not group:
            continue
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="guias_nao_digitalizadas",
            defaults=flags,
        )


def unseed_guias_nao_digitalizadas_module(apps, schema_editor):
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    GroupModulePermission.objects.filter(module="guias_nao_digitalizadas").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0024_somente_consulta_only_guias"),
    ]

    operations = [
        migrations.AlterField(
            model_name="groupmodulepermission",
            name="module",
            field=models.CharField(choices=MODULE_CHOICES, max_length=32),
        ),
        migrations.RunPython(
            seed_guias_nao_digitalizadas_module,
            unseed_guias_nao_digitalizadas_module,
        ),
    ]