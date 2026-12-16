"""Somente Consulta: apenas modulo guias (ler). Demais modulos sem acesso."""

from django.db import migrations

MODULES = (
    "guias",
    "guias_lote",
    "guias_legado",
    "lotes",
    "caixas",
    "digitalizacao",
    "conferencia",
    "relatorios",
    "admin",
)


def aplicar_somente_consulta(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    group = Group.objects.filter(name="Somente Consulta").first()
    if not group:
        return
    for module in MODULES:
        GroupModulePermission.objects.update_or_create(
            group=group,
            module=module,
            defaults={
                "can_read": module == "guias",
                "can_write": False,
                "can_execute": False,
            },
        )


def reverter_somente_consulta(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    group = Group.objects.filter(name="Somente Consulta").first()
    if not group:
        return
    for module in MODULES:
        GroupModulePermission.objects.update_or_create(
            group=group,
            module=module,
            defaults={
                "can_read": module != "admin",
                "can_write": False,
                "can_execute": False,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0023_loteguia_data_guia_idx"),
    ]

    operations = [
        migrations.RunPython(aplicar_somente_consulta, reverter_somente_consulta),
    ]