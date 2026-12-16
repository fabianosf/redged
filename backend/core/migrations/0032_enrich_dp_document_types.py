from django.db import migrations


# Tipos adicionais + palavras-chave enriquecidas (OCR e nome de arquivo).
DP_TYPES = (
    (
        "ctps",
        "Carteira de Trabalho",
        "carteira de trabalho,ctps,trabalho,previdencia social,carteira_trabalho",
        10,
    ),
    (
        "rg",
        "RG",
        "registro geral,identidade,rg,carteira de identidade,secretaria de seguranca",
        20,
    ),
    (
        "cpf",
        "CPF",
        "cadastro de pessoas fisicas,cpf,receita federal,cadastro de pessoa",
        30,
    ),
    (
        "cnh",
        "CNH",
        "carteira nacional,habilitacao,cnh,carteira de motorista,detran,motorista",
        25,
    ),
    (
        "certidao_nascimento",
        "Certidão de Nascimento",
        "certidao de nascimento,nascimento,registro civil",
        40,
    ),
    (
        "comprovante_residencia",
        "Comprovante de Residência",
        "comprovante de residencia,conta de luz,conta de agua,conta de telefone,endereco,energia",
        50,
    ),
    (
        "comprovante_escolaridade",
        "Comprovante de Escolaridade",
        "escolaridade,diploma,historico escolar,certificado,conclusao",
        55,
    ),
    (
        "controle_entrega",
        "Controle de Entrega de Documentos",
        "controle de entrega,entrega de documentos,protocolo,recibo de documentos",
        60,
    ),
    ("outros", "Outros", "", 90),
)


def enrich_document_types(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    DocumentType = apps.get_model("core", "DocumentType")
    dept = Department.objects.filter(slug="departamento-pessoal").first()
    if not dept:
        return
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


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0031_caixa_department"),
    ]

    operations = [
        migrations.RunPython(enrich_document_types, noop_reverse),
    ]
