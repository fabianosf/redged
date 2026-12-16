from django.db import migrations, models

# codigo -> (categoria, validade_padrao, obrigatorio, confidencial)
DP_LIBRARY_META = {
    "ctps": ("admissao", "indeterminado", True, False),
    "rg": ("admissao", "indeterminado", True, False),
    "cpf": ("admissao", "indeterminado", True, False),
    "cnh": ("admissao", "variavel", True, False),
    "certidao_nascimento": ("admissao", "indeterminado", True, False),
    "comprovante_residencia": ("admissao", "90_dias", True, False),
    "comprovante_escolaridade": ("admissao", "indeterminado", True, False),
    "controle_entrega": ("admissao", "na", True, False),
    "atestado_medico": ("sst", "variavel", False, True),
    "receita_medica": ("sst", "variavel", False, True),
    "laudo_exame": ("sst", "variavel", False, True),
    "cartao_sus": ("beneficios", "indeterminado", False, False),
    "titulo_eleitor": ("admissao", "indeterminado", False, False),
    "passaporte": ("admissao", "variavel", False, False),
    "contrato": ("juridico", "variavel", False, True),
    "procuracao": ("juridico", "variavel", False, True),
    "contracheque": ("beneficios", "na", False, True),
}


def enrich_library_meta(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    DocumentType = apps.get_model("core", "DocumentType")
    dept = Department.objects.filter(slug="departamento-pessoal").first()
    if not dept:
        return
    for codigo, (categoria, validade, obrigatorio, confidencial) in DP_LIBRARY_META.items():
        DocumentType.objects.filter(department=dept, codigo=codigo).update(
            categoria=categoria,
            validade_padrao=validade,
            obrigatorio=obrigatorio,
            confidencial=confidencial,
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0035_document_validade_pendencias"),
    ]

    operations = [
        migrations.AddField(
            model_name="documenttype",
            name="categoria",
            field=models.CharField(
                choices=[
                    ("admissao", "Admissão"),
                    ("sst", "Saúde e Segurança (SST)"),
                    ("beneficios", "Benefícios"),
                    ("juridico", "Jurídico"),
                    ("outros", "Outros"),
                ],
                db_index=True,
                default="admissao",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="documenttype",
            name="validade_padrao",
            field=models.CharField(
                choices=[
                    ("na", "N/A"),
                    ("indeterminado", "Indeterminado"),
                    ("variavel", "Variável"),
                    ("90_dias", "90 Dias"),
                    ("12_meses", "12 Meses"),
                    ("24_meses", "24 Meses"),
                ],
                default="na",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="documenttype",
            name="confidencial",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(enrich_library_meta, noop_reverse),
    ]
