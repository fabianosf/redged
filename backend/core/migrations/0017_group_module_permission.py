from django.db import migrations, models
import django.db.models.deletion


def seed_group_module_permissions(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")

    modules = (
        "guias",
        "guias_lote",
        "lotes",
        "caixas",
        "digitalizacao",
        "conferencia",
        "relatorios",
        "admin",
    )
    full = {"can_read": True, "can_write": True, "can_execute": True}
    seeds = {
        "Administradores": {module: dict(full) for module in modules},
        "Digitalizadores": {
            "guias": dict(full),
            "guias_lote": dict(full),
            "lotes": dict(full),
            "caixas": {"can_read": True, "can_write": True, "can_execute": False},
            "digitalizacao": dict(full),
            "conferencia": dict(full),
            "relatorios": {"can_read": True, "can_write": False, "can_execute": False},
            "admin": {"can_read": False, "can_write": False, "can_execute": False},
        },
        "Somente Consulta": {
            module: {
                "can_read": module != "admin",
                "can_write": False,
                "can_execute": False,
            }
            for module in modules
        },
    }
    for group_name, matrix in seeds.items():
        group, _ = Group.objects.get_or_create(name=group_name)
        for module, flags in matrix.items():
            GroupModulePermission.objects.update_or_create(
                group=group,
                module=module,
                defaults=flags,
            )


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("core", "0016_status_unique_and_activity_log"),
    ]

    operations = [
        migrations.CreateModel(
            name="GroupModulePermission",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "module",
                    models.CharField(
                        choices=[
                            ("guias", "Guias"),
                            ("guias_lote", "Guia do lote"),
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
                ("can_read", models.BooleanField(default=False)),
                ("can_write", models.BooleanField(default=False)),
                ("can_execute", models.BooleanField(default=False)),
                (
                    "group",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="module_permissions",
                        to="auth.group",
                    ),
                ),
            ],
            options={
                "verbose_name": "permissao de modulo do grupo",
                "verbose_name_plural": "permissoes de modulo dos grupos",
                "ordering": ["group__name", "module"],
            },
        ),
        migrations.AddConstraint(
            model_name="groupmodulepermission",
            constraint=models.UniqueConstraint(
                fields=("group", "module"), name="uniq_group_module_permission"
            ),
        ),
        migrations.RunPython(seed_group_module_permissions, migrations.RunPython.noop),
    ]
