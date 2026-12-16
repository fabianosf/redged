"""Leitura de campos de documentos do departamento (hoje: CTPS) por visao LLM.

O resultado serve so para conferencia: nao altera o prontuario nem o cadastro.
Chave, endpoint e modelo vem do mesmo ambiente do classificador (llm_classify.py).
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

from .llm_classify import (
    _chat_completion,
    _image_data_url,
    llm_base_url,
    llm_configured,
    llm_vision_model,
)

logger = logging.getLogger(__name__)

CTPS_CODIGO = "ctps"

# Similaridade minima (0 a 1) entre nome lido e nome do prontuario para "confere".
NOME_CONFERE_MIN = 0.9

CTPS_CAMPOS: dict[str, str] = {
    "numero": "Numero da CTPS (somente digitos)",
    "serie": "Serie da CTPS",
    "uf_serie": "UF da serie (sigla de 2 letras)",
    "data_emissao": "Data de emissao da CTPS",
    "nome": "Nome completo do portador",
    "data_nascimento": "Data de nascimento",
    "naturalidade": "Local de nascimento (cidade/UF)",
    "filiacao": "Nomes do pai e da mae separados por ' / '",
    "documento_identidade": "Numero do documento de identidade (RG), se visivel",
    "cpf": "CPF com 11 digitos, se visivel",
    "pis": "Numero PIS/PASEP, se visivel",
    "empregador": "Nome do empregador (registro de contrato), se visivel",
    "data_admissao": "Data de admissao (registro de contrato), se visivel",
    "cargo": "Cargo ou funcao (registro de contrato), se visivel",
}

SYSTEM_PROMPT = (
    "Voce le Carteira de Trabalho (CTPS) brasileira em imagem e responde APENAS com JSON valido. "
    "Nao invente dados: se um campo nao estiver legivel ou nao existir na imagem, "
    "devolva valor vazio e confianca 0. "
    "Nao copie dados de outros documentos (RG, certidao, comprovante) para campos da CTPS. "
    "Datas no formato AAAA-MM-DD quando possivel."
)


def _user_prompt() -> str:
    linhas = "\n".join('- "%s": %s' % (chave, descricao) for chave, descricao in CTPS_CAMPOS.items())
    return (
        "Extraia os campos abaixo desta CTPS.\n"
        + linhas
        + "\n\nResponda neste formato: "
        + '{"campos": {"<campo>": {"valor": "...", "confianca": 0.0}}}\n'
        + "confianca vai de 0 a 1. Campo ilegivel ou ausente: valor \"\" e confianca 0."
    )


def campos_vazios() -> dict[str, dict[str, Any]]:
    return {chave: {"valor": "", "confianca": 0.0} for chave in CTPS_CAMPOS}


def is_ctps_document_type(document_type) -> bool:
    codigo = (getattr(document_type, "codigo", "") or "").strip().lower()
    return codigo == CTPS_CODIGO


def leitura_automatica_ctps_ligada() -> bool:
    """Desligada por padrao: a leitura por IA ainda erra campos manuscritos (validacao na homolog).

    So roda no anexo se REDGED_CTPS_LEITURA_AUTO=1. O botao "Ler dados com IA" continua disponivel.
    """
    return os.environ.get("REDGED_CTPS_LEITURA_AUTO", "0").strip() == "1"


# --- Normalizacao -----------------------------------------------------------

def _limpar_texto(valor: Any) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()[:255]


def _so_digitos(valor: Any) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def _norm_numero(texto: str) -> str:
    return _so_digitos(texto)[:20]


def _norm_serie(texto: str) -> str:
    return re.sub(r"[^A-Za-z0-9/\-]", "", texto).upper()[:20]


def _norm_uf(texto: str) -> str:
    sigla = re.sub(r"[^A-Za-z]", "", texto).upper()
    return sigla if len(sigla) == 2 else ""


def _norm_data(texto: str) -> str:
    iso = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", texto)
    if iso:
        ano, mes, dia = int(iso.group(1)), int(iso.group(2)), int(iso.group(3))
    else:
        partes = re.search(r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{2,4})", texto)
        if not partes:
            return ""
        dia, mes, ano = int(partes.group(1)), int(partes.group(2)), int(partes.group(3))
        if ano < 100:
            # Ano de 2 digitos: acima do ano atual (2 digitos) = seculo passado.
            ano += 2000 if ano <= date.today().year % 100 else 1900
    try:
        return date(ano, mes, dia).isoformat()
    except ValueError:
        return ""


def _norm_cpf(texto: str) -> str:
    digitos = _so_digitos(texto)
    if len(digitos) != 11:
        return ""
    return "%s.%s.%s-%s" % (digitos[:3], digitos[3:6], digitos[6:9], digitos[9:])


def _norm_pis(texto: str) -> str:
    digitos = _so_digitos(texto)
    return digitos if len(digitos) == 11 else ""


_NORMALIZADORES = {
    "numero": _norm_numero,
    "serie": _norm_serie,
    "uf_serie": _norm_uf,
    "data_emissao": _norm_data,
    "data_nascimento": _norm_data,
    "data_admissao": _norm_data,
    "cpf": _norm_cpf,
    "pis": _norm_pis,
}


def normalizar_campos_ctps(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Garante o formato fixo {campo: {valor, confianca}} e valida formatos."""
    saida = campos_vazios()
    for chave in CTPS_CAMPOS:
        item = raw.get(chave)
        if isinstance(item, dict):
            bruto = item.get("valor")
            conf_raw = item.get("confianca")
        else:
            bruto = item
            conf_raw = 0.5 if item else 0
        texto = _limpar_texto(bruto)
        normalizador = _NORMALIZADORES.get(chave)
        valor = normalizador(texto) if normalizador else texto
        try:
            confianca = float(conf_raw or 0)
        except (TypeError, ValueError):
            confianca = 0.0
        confianca = min(1.0, max(0.0, confianca))
        if not valor:
            confianca = 0.0
        saida[chave] = {"valor": valor, "confianca": round(confianca, 2)}
    return saida


# --- Esquema por tipo de documento (campos digitados e confirmados) ---------

_NORMALIZADORES_POR_TIPO = {
    "texto": _limpar_texto,
    "digitos": _norm_numero,
    "codigo": _norm_serie,
    "data": _norm_data,
    "uf": _norm_uf,
    "cpf": _norm_cpf,
    "pis": _norm_pis,
}

_MENSAGEM_INVALIDO = {
    "digitos": "use apenas numeros",
    "codigo": "valor invalido",
    "data": "use DD/MM/AAAA",
    "uf": "use a sigla de 2 letras",
    "cpf": "CPF deve ter 11 digitos",
    "pis": "PIS/PASEP deve ter 11 digitos",
}


def _campo(chave: str, rotulo: str, tipo: str, *, pesquisavel: bool = False, tabela: bool = False) -> dict:
    return {
        "chave": chave,
        "rotulo": rotulo,
        "tipo": tipo,
        "pesquisavel": pesquisavel,
        "tabela": tabela,
    }


# Novos tipos entram so adicionando uma entrada aqui.
DOCUMENT_SCHEMAS: dict[str, dict[str, Any]] = {
    CTPS_CODIGO: {
        "codigo": CTPS_CODIGO,
        "nome": "Carteira de Trabalho",
        "campos": [
            _campo("numero", "Número", "digitos", pesquisavel=True, tabela=True),
            _campo("serie", "Série", "codigo", pesquisavel=True, tabela=True),
            _campo("uf_serie", "UF da série", "uf", pesquisavel=True, tabela=True),
            _campo("data_emissao", "Data de emissão", "data", pesquisavel=True, tabela=True),
            _campo("nome", "Nome", "texto"),
            _campo("data_nascimento", "Data de nascimento", "data"),
            _campo("naturalidade", "Naturalidade", "texto"),
            _campo("filiacao", "Filiação", "texto"),
            _campo("documento_identidade", "RG", "texto"),
            _campo("cpf", "CPF", "cpf"),
            _campo("pis", "PIS/PASEP", "pis"),
            _campo("empregador", "Empregador", "texto", pesquisavel=True),
            _campo("data_admissao", "Data de admissão", "data"),
            _campo("cargo", "Cargo", "texto", pesquisavel=True),
        ],
    },
}


def schema_para_codigo(codigo: str) -> dict[str, Any] | None:
    return DOCUMENT_SCHEMAS.get((codigo or "").strip().lower())


def schema_para_tipo(document_type) -> dict[str, Any] | None:
    return schema_para_codigo(getattr(document_type, "codigo", "") or "")


def validar_valores(schema: dict[str, Any], valores: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """Normaliza os valores digitados pelo esquema. Devolve (limpos, erros por campo).

    Campo vazio fica vazio; valor preenchido que nao passa na normalizacao vira erro
    (nunca e apagado em silencio).
    """
    limpos: dict[str, str] = {}
    erros: dict[str, str] = {}
    for campo in schema["campos"]:
        chave = campo["chave"]
        bruto = _limpar_texto((valores or {}).get(chave))
        if not bruto:
            limpos[chave] = ""
            continue
        valor = _NORMALIZADORES_POR_TIPO[campo["tipo"]](bruto)
        if not valor:
            erros[chave] = "%s: %s" % (campo["rotulo"], _MENSAGEM_INVALIDO.get(campo["tipo"], "valor invalido"))
            continue
        limpos[chave] = valor
    return limpos, erros


def normalizar_busca_campo(campo: dict[str, Any], valor: str) -> str:
    """Normaliza um filtro de busca para comparar com o valor confirmado (tolerante)."""
    bruto = _limpar_texto(valor)
    if not bruto:
        return ""
    return _NORMALIZADORES_POR_TIPO[campo["tipo"]](bruto) or ""


# --- Leitura via LLM --------------------------------------------------------

def _resultado(campos: dict[str, dict[str, Any]] | None, *, erro: str = "", modelo: str = "") -> dict:
    return {
        "tipo": CTPS_CODIGO,
        "campos": campos if campos is not None else campos_vazios(),
        "erro": erro,
        "modelo": modelo,
    }


def _build_payload(model: str, data_url: str) -> dict[str, Any]:
    item: dict[str, Any] = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _user_prompt()},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ],
    }
    if "deepseek" in model.lower() or "deepseek" in llm_base_url().lower():
        item["thinking"] = {"type": "disabled"}
    if "openai.com" in llm_base_url() or os.environ.get("REDGED_LLM_JSON_MODE", "1") == "1":
        item["response_format"] = {"type": "json_object"}
    return item


def _parse_json_object(texto: str) -> dict[str, Any] | None:
    raw = (texto or "").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def _parse_envelope(body: str) -> dict[str, Any] | None:
    try:
        envelope = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(envelope, dict):
        return None
    escolha = (envelope.get("choices") or [{}])[0] or {}
    mensagem = escolha.get("message") or {}
    conteudo = mensagem.get("content") or mensagem.get("reasoning_content") or ""
    return _parse_json_object(str(conteudo))


def extract_ctps_fields(image_path: str | Path) -> dict[str, Any]:
    """Le os campos da CTPS (imagem ou 1a pagina de PDF). Falha de IA nao levanta erro."""
    if not llm_configured():
        return _resultado(None, erro="IA desligada ou sem chave no servidor.")
    data_url = _image_data_url(image_path)
    if not data_url:
        return _resultado(None, erro="Nao foi possivel ler a imagem ou o PDF.")
    modelo = llm_vision_model()
    body = _chat_completion(_build_payload(modelo, data_url))
    if not body:
        return _resultado(None, erro="A IA nao respondeu.", modelo=modelo)
    parsed = _parse_envelope(body)
    if parsed is None:
        return _resultado(None, erro="Resposta da IA sem JSON valido.", modelo=modelo)
    bruto = parsed.get("campos") if isinstance(parsed.get("campos"), dict) else parsed
    campos = normalizar_campos_ctps(bruto)
    lidos = sum(1 for item in campos.values() if item["valor"])
    erro = "" if lidos else "Nenhum campo legivel nesta imagem."
    return _resultado(campos, erro=erro, modelo=modelo)


# --- Conferencia com o prontuario -------------------------------------------

_STOPWORDS = {"DA", "DE", "DO", "DAS", "DOS", "E"}


def _nome_chave(texto: str) -> str:
    base = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    tokens = re.findall(r"[A-Za-z]+", base.upper())
    return " ".join(token for token in tokens if token not in _STOPWORDS)


def similaridade_nome(primeiro: str, segundo: str) -> float:
    chave_a = _nome_chave(primeiro)
    chave_b = _nome_chave(segundo)
    if not chave_a or not chave_b:
        return 0.0
    return difflib.SequenceMatcher(None, chave_a, chave_b).ratio()


def conferir_ctps(
    *,
    campos: dict[str, Any] | None,
    prontuario_nome: str = "",
    prontuario_cpf: str = "",
) -> dict[str, Any]:
    """Compara nome e CPF lidos com o prontuario. Nao altera nada."""
    campos = campos or {}

    def valor(chave: str) -> str:
        return str((campos.get(chave) or {}).get("valor") or "").strip()

    nome_lido = valor("nome")
    cpf_lido = valor("cpf")

    nome: dict[str, Any] = {"lido": nome_lido, "prontuario": prontuario_nome or "", "status": "sem_dado"}
    if nome_lido and prontuario_nome:
        score = similaridade_nome(nome_lido, prontuario_nome)
        nome["similaridade"] = round(score, 2)
        nome["status"] = "confere" if score >= NOME_CONFERE_MIN else "diverge"

    cpf: dict[str, Any] = {"lido": cpf_lido, "prontuario": prontuario_cpf or "", "status": "sem_dado"}
    digitos_lido = _so_digitos(cpf_lido)
    digitos_prontuario = _so_digitos(prontuario_cpf)
    if digitos_lido and digitos_prontuario:
        cpf["status"] = "confere" if digitos_lido == digitos_prontuario else "diverge"

    status = {nome["status"], cpf["status"]}
    if "diverge" in status:
        situacao = "diverge"
    elif "confere" in status:
        situacao = "confere"
    elif any(valor(chave) for chave in CTPS_CAMPOS):
        situacao = "sem_comparacao"
    else:
        situacao = "nao_lido"
    return {"situacao": situacao, "nome": nome, "cpf": cpf}
