from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


DP_TYPES = (
    ("ctps", "Carteira de Trabalho", "carteira de trabalho,ctps,trabalho", 10),
    ("rg", "RG", "registro geral,identidade,rg", 20),
    ("cpf", "CPF", "cadastro de pessoas fisicas,cpf", 30),
    ("certidao_nascimento", "Certidão de Nascimento", "certidao de nascimento,nascimento", 40),
    ("outros", "Outros", "", 90),
)


def seed_departamento_pessoal(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    DocumentType = apps.get_model("core", "DocumentType")
    Group = apps.get_model("auth", "Group")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")

    dept, _ = Department.objects.get_or_create(
        slug="departamento-pessoal",
        defaults={
            "nome": "Departamento Pessoal",
            "pode_guia": False,
            "ativo": True,
        },
    )
    if dept.nome != "Departamento Pessoal":
        dept.nome = "Departamento Pessoal"
        dept.pode_guia = False
        dept.ativo = True
        dept.save(update_fields=["nome", "pode_guia", "ativo", "updated_at"])

    for codigo, nome, keywords, ordem in DP_TYPES:
        DocumentType.objects.update_or_create(
            department=dept,
            codigo=codigo,
            defaults={
                "nome": nome,
                "palavras_chave": keywords,
                "ativo": True,
                "ordem": ordem,
            },
        )

    seeds = {
        "Administradores": {"can_read": True, "can_write": True, "can_execute": True},
        "Digitalizadores": {"can_read": True, "can_write": True, "can_execute": True},
        "Somente Consulta": {"can_read": False, "can_write": False, "can_execute": False},
    }
    for group_name, flags in seeds.items():
        group = Group.objects.filter(name=group_name).first()
        if not group:
            continue
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="acervo",
            defaults=flags,
        )


def unseed_departamento_pessoal(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    GroupModulePermission = apps.get_model("core", "GroupModulePermission")
    GroupModulePermission.objects.filter(module="acervo").delete()
    Department.objects.filter(slug="departamento-pessoal").delete()


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0025_guias_nao_digitalizadas_module"),
    ]

    operations = [
        migrations.CreateModel(
            name="DocumentType",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("codigo", models.SlugField(max_length=64)),
                ("nome", models.CharField(max_length=120)),
                (
                    "palavras_chave",
                    models.TextField(
                        blank=True,
                        help_text="Palavras/frases separadas por virgula ou linha para classificacao OCR.",
                    ),
                ),
                ("ativo", models.BooleanField(default=True)),
                ("ordem", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "department",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="document_types",
                        to="core.department",
                    ),
                ),
            ],
            options={
                "verbose_name": "tipo de documento",
                "verbose_name_plural": "tipos de documento",
                "ordering": ["ordem", "nome"],
            },
        ),
        migrations.CreateModel(
            name="SubjectFolder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("nome", models.CharField(max_length=255)),
                ("codigo_externo", models.CharField(blank=True, default="", max_length=64)),
                ("ativo", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="subject_folders_criadas",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "department",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="subject_folders",
                        to="core.department",
                    ),
                ),
            ],
            options={
                "verbose_name": "pasta do departamento",
                "verbose_name_plural": "pastas do departamento",
                "ordering": ["nome"],
            },
        ),
        migrations.CreateModel(
            name="DepartmentDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("titulo", models.CharField(blank=True, default="", max_length=255)),
                ("arquivo", models.CharField(blank=True, default="", max_length=1024)),
                ("texto_ocr", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="department_documents_criados",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "department",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="documents",
                        to="core.department",
                    ),
                ),
                (
                    "document_type",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="documents",
                        to="core.documenttype",
                    ),
                ),
                (
                    "folder",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="documents",
                        to="core.subjectfolder",
                    ),
                ),
                (
                    "lote",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="department_documents",
                        to="core.lote",
                    ),
                ),
            ],
            options={
                "verbose_name": "documento do departamento",
                "verbose_name_plural": "documentos do departamento",
                "ordering": ["-id"],
            },
        ),
        migrations.AddField(
            model_name="departmentdocument",
            name="scan_document",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="department_documents_enviados",
                to="core.scandocument",
            ),
        ),
        migrations.AddField(
            model_name="scandocument",
            name="classification_confidence",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="scandocument",
            name="department_document",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="scan_sources",
                to="core.departmentdocument",
            ),
        ),
        migrations.AddField(
            model_name="scandocument",
            name="document_type",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="scan_documents",
                to="core.documenttype",
            ),
        ),
        migrations.AddField(
            model_name="scandocument",
            name="subject_folder",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="scan_documents",
                to="core.subjectfolder",
            ),
        ),
        migrations.AddField(
            model_name="scandocument",
            name="suggested_document_type_codigo",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="scandocument",
            name="suggested_folder_name",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddIndex(
            model_name="subjectfolder",
            index=models.Index(fields=["department", "nome"], name="subjfolder_dept_nome_idx"),
        ),
        migrations.AddIndex(
            model_name="subjectfolder",
            index=models.Index(
                fields=["department", "codigo_externo"], name="subjfolder_dept_codigo_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="departmentdocument",
            index=models.Index(
                fields=["department", "-created_at"], name="deptdoc_dept_created_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="departmentdocument",
            index=models.Index(
                fields=["folder", "-created_at"], name="deptdoc_folder_created_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="documenttype",
            constraint=models.UniqueConstraint(
                fields=("department", "codigo"), name="uniq_dept_document_type"
            ),
        ),
        migrations.RunPython(seed_departamento_pessoal, unseed_departamento_pessoal),
    ]
