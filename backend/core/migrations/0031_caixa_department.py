from django.db import migrations, models
import django.db.models.deletion


def assign_operacional_caixas(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    Caixa = apps.get_model("core", "Caixa")
    operacional = Department.objects.filter(slug="operacional").first()
    if not operacional:
        return
    Caixa.objects.filter(department__isnull=True).update(department_id=operacional.id)


def unassign_operacional_caixas(apps, schema_editor):
    Caixa = apps.get_model("core", "Caixa")
    Caixa.objects.all().update(department_id=None)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0030_module_configuracoes"),
    ]

    operations = [
        migrations.AddField(
            model_name="caixa",
            name="department",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="caixas",
                to="core.department",
            ),
        ),
        migrations.AddIndex(
            model_name="caixa",
            index=models.Index(fields=["department", "caixa"], name="caixa_dept_codigo_idx"),
        ),
        migrations.RunPython(assign_operacional_caixas, unassign_operacional_caixas),
    ]