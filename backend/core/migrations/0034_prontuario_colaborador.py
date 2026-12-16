from django.db import migrations, models


DP_OBRIGATORIOS = (
    "ctps",
    "rg",
    "cpf",
    "cnh",
    "certidao_nascimento",
    "comprovante_residencia",
    "comprovante_escolaridade",
    "controle_entrega",
)


def mark_obrigatorios(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    DocumentType = apps.get_model("core", "DocumentType")
    dept = Department.objects.filter(slug="departamento-pessoal").first()
    if not dept:
        return
    DocumentType.objects.filter(department=dept, codigo__in=DP_OBRIGATORIOS).update(
        obrigatorio=True
    )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0033_lote_default_subject_folder"),
    ]

    operations = [
        migrations.AddField(
            model_name="documenttype",
            name="obrigatorio",
            field=models.BooleanField(
                default=False,
                help_text="Se marcado, entra no checklist do prontuario (ex.: 11/14).",
            ),
        ),
        migrations.AddField(
            model_name="subjectfolder",
            name="cpf",
            field=models.CharField(blank=True, default="", max_length=14),
        ),
        migrations.AddField(
            model_name="subjectfolder",
            name="cargo",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
        migrations.AddField(
            model_name="subjectfolder",
            name="empresa",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
        migrations.AddField(
            model_name="subjectfolder",
            name="situacao",
            field=models.CharField(
                choices=[("ativo", "Ativo"), ("desligado", "Desligado")],
                db_index=True,
                default="ativo",
                max_length=16,
            ),
        ),
        migrations.AddIndex(
            model_name="subjectfolder",
            index=models.Index(
                fields=["department", "empresa"], name="subjfolder_dept_empresa_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="subjectfolder",
            index=models.Index(
                fields=["department", "situacao"], name="subjfolder_dept_sit_idx"
            ),
        ),
        migrations.RunPython(mark_obrigatorios, noop_reverse),
    ]
