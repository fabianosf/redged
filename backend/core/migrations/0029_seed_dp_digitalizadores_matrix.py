"""Seed matriz DP x Digitalizadores: digitalizacao+acervo(+relatorios); operacao off.

So cria se ainda nao houver linhas para o par (nao sobrescreve ajuste do admin).
"""

from django.db import migrations

MODULES = (
    "guias",
    "guias_lote",
    "guias_legado",
    "guias_nao_digitalizadas",
    "lotes",
    "caixas",
    "digitalizacao",
    "conferencia",
    "acervo",
    "relatorios",
    "admin",
)

# Perfil RH: digitalizacao em todo setor; acervo no DP; Guias/Lotes/Caixas so se admin ligar.
DP_DIGITALIZADORES_MATRIX = {
    "guias": {"can_read": False, "can_write": False, "can_execute": False},
    "guias_lote": {"can_read": False, "can_write": False, "can_execute": False},
    "guias_legado": {"can_read": False, "can_write": False, "can_execute": False},
    "guias_nao_digitalizadas": {"can_read": False, "can_write": False, "can_execute": False},
    "lotes": {"can_read": False, "can_write": False, "can_execute": False},
    "caixas": {"can_read": False, "can_write": False, "can_execute": False},
    "digitalizacao": {"can_read": True, "can_write": True, "can_execute": True},
    "conferencia": {"can_read": False, "can_write": False, "can_execute": False},
    "acervo": {"can_read": True, "can_write": True, "can_execute": True},
    "relatorios": {"can_read": True, "can_write": False, "can_execute": False},
    "admin": {"can_read": False, "can_write": False, "can_execute": False},
}


def seed_dp_matrix(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Department = apps.get_model("core", "Department")
    DepartmentGroupModulePermission = apps.get_model(
        "core", "DepartmentGroupModulePermission"
    )
    department = Department.objects.filter(slug="departamento-pessoal").first()
    group = Group.objects.filter(name="Digitalizadores").first()
    if not department or not group:
        return
    if DepartmentGroupModulePermission.objects.filter(
        department=department, group=group
    ).exists():
        return
    for module in MODULES:
        flags = DP_DIGITALIZADORES_MATRIX.get(
            module, {"can_read": False, "can_write": False, "can_execute": False}
        )
        DepartmentGroupModulePermission.objects.create(
            department=department,
            group=group,
            module=module,
            **flags,
        )


def unseed_dp_matrix(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Department = apps.get_model("core", "Department")
    DepartmentGroupModulePermission = apps.get_model(
        "core", "DepartmentGroupModulePermission"
    )
    department = Department.objects.filter(slug="departamento-pessoal").first()
    group = Group.objects.filter(name="Digitalizadores").first()
    if not department or not group:
        return
    DepartmentGroupModulePermission.objects.filter(
        department=department, group=group
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0028_department_group_module_permission"),
    ]

    operations = [
        migrations.RunPython(seed_dp_matrix, unseed_dp_matrix),
    ]
