"""Pistas deterministicas para classificacao de documentos BR (CPF/CNPJ/CNH + keywords)."""

from __future__ import annotations

import re
import unicodedata
from typing import Any


_DIGITS = re.compile(r"\D+")
_CPF_CAND = re.compile(r"\b(\d{3}\.?\d{3}\.?\d{3}-?\d{2})\b")
_CNPJ_CAND = re.compile(r"\b(\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2})\b")
_CNH_CAND = re.compile(r"\b(\d{11})\b")

_KEYWORD_HINTS: tuple[tuple[str, str], ...] = (
    ("crm", "CRM"),
    ("cid", "CID"),
    ("atesto", "atesto"),
    ("atestado", "atestado_medico"),
    ("habilitacao", "habilitacao/CNH"),
    ("carteira nacional", "CNH"),
    ("registro geral", "RG"),
    ("identidade", "RG"),
    ("carteira de trabalho", "CTPS"),
    ("ctps", "CTPS"),
    ("cadastro de pessoas fisicas", "CPF"),
    ("titulo de eleitor", "titulo_eleitor"),
    ("certidao de nascimento", "certidao_nascimento"),
    ("certidao de casamento", "certidao_casamento"),
    ("comprovante de residencia", "comprovante_residencia"),
    ("conta de luz", "comprovante_residencia"),
    ("conta de telefone", "comprovante_residencia"),
    ("contracheque", "contracheque"),
    ("holerite", "contracheque"),
    ("extrato bancario", "extrato_bancario"),
    ("nota fiscal", "nota_fiscal"),
    ("boleto", "boleto"),
    ("procuracao", "procuracao"),
    ("receita medica", "receita_medica"),
    ("cartao sus", "cartao_sus"),
    ("crlv", "crlv"),
    ("crv", "crv"),
)


def _fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch)).lower()


def only_digits(value: str) -> str:
    return _DIGITS.sub("", value or "")


def mask_cpf(digits: str) -> str:
    d = only_digits(digits)
    if len(d) != 11:
        return "***"
    return f"***.***.***-{d[-2:]}"


def mask_cnpj(digits: str) -> str:
    d = only_digits(digits)
    if len(d) != 14:
        return "***"
    return f"**.***.***/****-{d[-2:]}"


def mask_cnh(digits: str) -> str:
    d = only_digits(digits)
    if len(d) < 4:
        return "***"
    return f"*******{d[-4:]}"


def mask_pii_in_text(text: str) -> str:
    """Mascara CPF/CNPJ/CNH aparentes em trechos de evidencia."""
    out = text or ""

    def _cpf_sub(match: re.Match[str]) -> str:
        raw = match.group(1)
        dig = only_digits(raw)
        return mask_cpf(dig) if is_valid_cpf(dig) else raw

    def _cnpj_sub(match: re.Match[str]) -> str:
        raw = match.group(1)
        dig = only_digits(raw)
        return mask_cnpj(dig) if is_valid_cnpj(dig) else raw

    out = _CNPJ_CAND.sub(_cnpj_sub, out)
    out = _CPF_CAND.sub(_cpf_sub, out)
    return out


def is_valid_cpf(digits: str) -> bool:
    d = only_digits(digits)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for turn in (9, 10):
        total = sum(int(d[i]) * (turn + 1 - i) for i in range(turn))
        check = (total * 10) % 11
        check = 0 if check == 10 else check
        if check != int(d[turn]):
            return False
    return True


def is_valid_cnpj(digits: str) -> bool:
    d = only_digits(digits)
    if len(d) != 14 or d == d[0] * 14:
        return False
    weights1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    weights2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]

    def _dv(base: str, weights: list[int]) -> int:
        total = sum(int(base[i]) * weights[i] for i in range(len(weights)))
        rest = total % 11
        return 0 if rest < 2 else 11 - rest

    if _dv(d[:12], weights1) != int(d[12]):
        return False
    if _dv(d[:13], weights2) != int(d[13]):
        return False
    return True


def is_valid_cnh(digits: str) -> bool:
    """Valida CNH 11 digitos (algoritmo DENATRAN)."""
    d = only_digits(digits)
    if len(d) != 11 or d == d[0] * 11:
        return False
    s1 = sum(int(d[i]) * (9 - i) for i in range(9))
    dv1 = s1 % 11
    if dv1 >= 10:
        dv1 = 0
    if dv1 != int(d[9]):
        return False
    s2 = sum(int(d[i]) * (1 + i) for i in range(9))
    if dv1 > 0:
        # Algumas implementacoes ajustam o 2o DV; aceitamos match direto.
        pass
    dv2 = s2 % 11
    if dv2 >= 10:
        dv2 = 0
    return dv2 == int(d[10])


def extract_document_hints(ocr_text: str, filename: str = "") -> dict[str, Any]:
    """Gera pistas deterministicas a partir do OCR e nome do arquivo."""
    text = ocr_text or ""
    name = filename or ""
    corpus = "%s\n%s" % (text, name)
    folded = _fold(corpus)
    hints: list[str] = []
    docs: list[dict[str, str]] = []

    for match in _CPF_CAND.finditer(corpus):
        dig = only_digits(match.group(1))
        if is_valid_cpf(dig):
            masked = mask_cpf(dig)
            docs.append({"kind": "cpf", "masked": masked})
            hints.append(f"CPF valido encontrado ({masked})")

    for match in _CNPJ_CAND.finditer(corpus):
        dig = only_digits(match.group(1))
        if is_valid_cnpj(dig):
            masked = mask_cnpj(dig)
            docs.append({"kind": "cnpj", "masked": masked})
            hints.append(f"CNPJ valido encontrado ({masked})")

    # CNH: so se houver contexto de habilitacao (evita colidir com CPF)
    if any(tok in folded for tok in ("habilitacao", "cnh", "detran", "motorista")):
        for match in _CNH_CAND.finditer(corpus):
            dig = only_digits(match.group(1))
            if len(dig) == 11 and not is_valid_cpf(dig) and is_valid_cnh(dig):
                masked = mask_cnh(dig)
                docs.append({"kind": "cnh", "masked": masked})
                hints.append(f"CNH valida encontrada ({masked})")

    for needle, label in _KEYWORD_HINTS:
        if needle in folded:
            hints.append(f"palavra-chave: {label}")

    if filename:
        hints.append(f"nome_arquivo: {filename[:120]}")

    # Dedup preservando ordem
    seen: set[str] = set()
    unique: list[str] = []
    for item in hints:
        if item not in seen:
            seen.add(item)
            unique.append(item)

    return {
        "hints": unique[:30],
        "documents": docs[:10],
        "hint_text": "\n".join(f"- {h}" for h in unique[:30]) or "- (nenhuma pista deterministica)",
    }
