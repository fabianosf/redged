from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("core", "0027_digitalizadores_matrix_refine"),
    ]

    operations = [
        migrations.CreateModel(
            name="DepartmentGroupModulePermission",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("module", models.CharField(max_length=32)),
                ("can_read", models.BooleanField(default=False)),
                ("can_write", models.BooleanField(default=False)),
                ("can_execute", models.BooleanField(default=False)),
                (
                    "department",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="group_module_permissions",
                        to="core.department",
                    ),
                ),
                (
                    "group",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="department_module_permissions",
                        to="auth.group",
                    ),
                ),
            ],
            options={
                "verbose_name": "permissao de modulo do grupo no departamento",
                "verbose_name_plural": "permissoes de modulo dos grupos no departamento",
                "ordering": ["department__nome", "group__name", "module"],
            },
        ),
        migrations.AddConstraint(
            model_name="departmentgroupmodulepermission",
            constraint=models.UniqueConstraint(
                fields=("department", "group", "module"),
                name="uniq_dept_group_module_permission",
            ),
        ),
    ]
