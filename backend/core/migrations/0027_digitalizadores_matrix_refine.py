"""Alinha matriz do grupo Digitalizadores: caixas so leitura; guias_legado R; acervo R/W/X."""

from django.db import migrations

DIGITALIZADORES_MATRIX = {
    "guias": {"can_read": True, "can_write": True, "can_execute": True},
    "guias_lote": {"can_read": True, "can_write": True, "can_execute": True},
    "guias_legado": {"can_read": True, "can_write": False, "can_execute": False},
    "guias_nao_digitalizadas": {"can_read": True, "can_write": False, "can_execute": False},
    "lotes": {"can_read": True, "can_write": True, "can_execute": True},
    "caixas": {"can_read": True, "can_write": False, "can_execute": False},
    "digitalizacao": {"can_read": True, "can_write": True, "can_execute": True},
    "conferencia": {"can_read": True, "can_write": True, "can_execute": True},
    "acervo": {"can_read": True, "can_write": True, "can_execute": True},
    "relatorios": {"can_read": True, "can_write": False, "can_execute": False},
    "admin": {"can_read": False, "can_write": False, "can_execute": False},
}


def sync_digitalizadores(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    group = Group.objects.filter(name="Digitalizadores").first()
    if not group:
        return
    for module, flags in DIGITALIZADORES_MATRIX.items():
        GroupModulePermission.objects.update_or_create(
            group=group,
            module=module,
            defaults=flags,
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0026_departamento_pessoal_acervo"),
    ]

    operations = [
        migrations.RunPython(sync_digitalizadores, noop_reverse),
    ]
