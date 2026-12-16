"""Modulo configuracoes separado de digitalizacao; seed global + DP."""

from django.db import migrations

CONFIGURACOES_BY_GROUP = {
    "Administradores": {"can_read": True, "can_write": True, "can_execute": True},
    "Digitalizadores": {"can_read": True, "can_write": True, "can_execute": True},
    "Somente Consulta": {"can_read": False, "can_write": False, "can_execute": False},
}


def seed_configuracoes(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    Department = apps.get_model("core", "Department")
    DepartmentGroupModulePermission = apps.get_model(
        "core", "DepartmentGroupModulePermission"
    )

    for group_name, flags in CONFIGURACOES_BY_GROUP.items():
        group = Group.objects.filter(name=group_name).first()
        if not group:
            continue
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="configuracoes",
            defaults=flags,
        )

    # DP x Digitalizadores: Configuracoes off (admin libera no Editar).
    department = Department.objects.filter(slug="departamento-pessoal").first()
    dig = Group.objects.filter(name="Digitalizadores").first()
    if not department or not dig:
        return
    if not DepartmentGroupModulePermission.objects.filter(
        department=department, group=dig
    ).exists():
        return
    DepartmentGroupModulePermission.objects.update_or_create(
        department=department,
        group=dig,
        module="configuracoes",
        defaults={"can_read": False, "can_write": False, "can_execute": False},
    )


def unseed_configuracoes(apps, schema_editor):
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    DepartmentGroupModulePermission = apps.get_model(
        "core", "DepartmentGroupModulePermission"
    )
    GroupModulePermission.objects.filter(module="configuracoes").delete()
    DepartmentGroupModulePermission.objects.filter(module="configuracoes").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0029_seed_dp_digitalizadores_matrix"),
    ]

    operations = [
        migrations.RunPython(seed_configuracoes, unseed_configuracoes),
    ]
