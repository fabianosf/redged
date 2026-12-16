"""Catalogo fixo de tipos para o classificador preciso (LLM) + metadados do Acervo."""

from __future__ import annotations

from typing import Any

# codigo -> (nome, palavras_chave, ordem)
CATALOG_TYPE_META: dict[str, tuple[str, str, int]] = {
    "rg": ("RG", "registro geral,identidade,rg,carteira de identidade", 20),
    "cin": ("CIN", "carteira de identidade nacional,cin", 22),
    "cpf": ("CPF", "cadastro de pessoas fisicas,cpf,receita federal", 30),
    "cnh": (
        "CNH",
        "carteira nacional,habilitacao,cnh,carteira de motorista,detran,motorista",
        25,
    ),
    "passaporte": ("Passaporte", "passaporte,republica federativa", 28),
    "certidao_nascimento": (
        "Certidão de Nascimento",
        "certidao de nascimento,nascimento,registro civil",
        40,
    ),
    "certidao_casamento": (
        "Certidão de Casamento",
        "certidao de casamento,casamento,registro civil",
        42,
    ),
    "titulo_eleitor": ("Título de Eleitor", "titulo de eleitor,titulo eleitor,tse", 35),
    "ctps": (
        "Carteira de Trabalho",
        "carteira de trabalho,ctps,trabalho,previdencia social,carteira_trabalho",
        10,
    ),
    "atestado_medico": ("Atestado Médico", "atestado medico,atesto,crm,cid", 70),
    "receita_medica": ("Receita Médica", "receita medica,prescricao,crm", 72),
    "laudo_exame": ("Laudo / Exame", "laudo,exame,resultado de exame", 74),
    "cartao_sus": ("Cartão SUS", "cartao sus,sus,cns", 76),
    "comprovante_residencia": (
        "Comprovante de Residência",
        "comprovante de residencia,conta de luz,conta de agua,conta de telefone,endereco,energia",
        50,
    ),
    "contracheque": ("Contracheque", "contracheque,holerite,folha de pagamento", 55),
    "extrato_bancario": ("Extrato Bancário", "extrato bancario,extrato,banco", 56),
    "nota_fiscal": ("Nota Fiscal", "nota fiscal,nf-e,danfe", 80),
    "boleto": ("Boleto", "boleto,linha digitavel,pagamento", 81),
    "comprovante_pagamento": (
        "Comprovante de Pagamento",
        "comprovante de pagamento,comprovante pix,transferencia",
        82,
    ),
    "contrato": ("Contrato", "contrato,clausula,contratante", 60),
    "procuracao": ("Procuração", "procuracao,outorgante,outorgado", 62),
    "cnpj_cartao": ("Cartão CNPJ", "cnpj,cartao cnpj,receita federal", 85),
    "declaracao": ("Declaração", "declaracao,declaro para os devidos fins", 65),
    "crlv": ("CRLV", "crlv,licenciamento,veiculo", 88),
    "crv": ("CRV", "crv,certificado de registro de veiculo", 89),
    "controle_jornada": (
        "Controle de Jornada",
        "controle de jornada,registro de ponto,folha de ponto,cartao ponto,marcacao de ponto",
        58,
    ),
    "comprovante_escolaridade": (
        "Comprovante de Escolaridade",
        "escolaridade,diploma,historico escolar,certificado,conclusao",
        55,
    ),
    "controle_entrega": (
        "Controle de Entrega de Documentos",
        "controle de entrega,entrega de documentos,protocolo,recibo de documentos",
        60,
    ),
    # Acervo: codigo usado no DP; LLM pode ainda devolver outro_documento.
    "outros": ("Outros", "outros,outro documento", 90),
    "outro_documento": ("Outro documento", "outro documento", 98),
    "ilegivel": ("Ilegível", "ilegivel", 99),
}

ALLOWED_DOCUMENT_TYPES: tuple[str, ...] = tuple(CATALOG_TYPE_META.keys())
ALLOWED_DOCUMENT_TYPE_SET = frozenset(ALLOWED_DOCUMENT_TYPES)

# Tipos que nao devem ser promovidos automaticamente ao Acervo.
# outro_documento e mapeado para "outros" no HybridClassifier.
NON_LEARNABLE_TYPES = frozenset({"outro_documento", "ilegivel"})

# Codigos da LLM → codigo do DocumentType no Acervo.
LLM_TO_ACERVO_CODE = {
    "outro_documento": "outros",
    "outro": "outros",
}

HUMAN_REVIEW_CONFIDENCE = 0.70
LLM_OCR_CHAR_LIMIT = 6000


def catalog_meta(codigo: str) -> dict[str, Any] | None:
    code = str(codigo or "").strip().lower()
    if code not in CATALOG_TYPE_META:
        return None
    nome, keywords, ordem = CATALOG_TYPE_META[code]
    return {
        "codigo": code,
        "nome": nome,
        "palavras_chave": keywords,
        "ordem": ordem,
        "learnable": code not in NON_LEARNABLE_TYPES,
    }


def ensure_document_type(
    department_id: int,
    codigo: str,
    *,
    activate: bool = True,
):
    """Garante DocumentType no Acervo a partir do catalogo fixo.

    Retorna (doc_type, created). Nao cria ilegivel/outro_documento.
    """
    from core.models import DocumentType

    meta = catalog_meta(codigo)
    if not meta or not meta["learnable"]:
        return None, False

    existing = (
        DocumentType.objects.filter(department_id=department_id, codigo=meta["codigo"])
        .order_by("id")
        .first()
    )
    if existing is not None:
        changed = False
        if activate and not existing.ativo:
            existing.ativo = True
            changed = True
        # Enriquece keywords vazias com o catalogo.
        if not (existing.palavras_chave or "").strip():
            existing.palavras_chave = meta["palavras_chave"]
            changed = True
        if changed:
            existing.save(update_fields=["ativo", "palavras_chave", "updated_at"])
        return existing, False

    created = DocumentType.objects.create(
        department_id=department_id,
        codigo=meta["codigo"],
        nome=meta["nome"],
        palavras_chave=meta["palavras_chave"],
        ativo=True,
        ordem=meta["ordem"],
    )
    return created, True
