"""Classificacao de documentos de departamento (regras + LLM opcional).

Auto-aplica tipo quando a confianca do tipo e alta; pasta/colaborador so com
match exato do nome (nunca parcial automatico).

Tambem usa o nome do arquivo (ex.: rg.jpeg, carteira_trabalho.pdf) quando o OCR
vem fraco — comum em fotos JPEG.

LLM (OpenAI-compatible) entra quando REDGED_LLM_ENABLED=1 e a confianca das
regras fica abaixo do limiar — ver core.integrations.llm_classify.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from core.models import DocumentType, SubjectFolder

_NAME_LINE = re.compile(
    r"(?:nome[:\s]+|titular[:\s]+|trabalhador[:\s]+)?([A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]+(?:\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]+){1,4})",
    re.UNICODE,
)

# Confianca minima do *tipo* para gravar document_type automaticamente.
DEFAULT_TYPE_AUTO_THRESHOLD = 0.72


def type_auto_threshold() -> float:
    raw = os.environ.get("REDGED_CLASSIFY_TYPE_THRESHOLD", "").strip()
    if not raw:
        return DEFAULT_TYPE_AUTO_THRESHOLD
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TYPE_AUTO_THRESHOLD
    return min(0.99, max(0.5, value))


def llm_fallback_threshold() -> float:
    """Chama LLM quando type_confidence das regras fica abaixo deste valor."""
    raw = os.environ.get("REDGED_CLASSIFY_LLM_THRESHOLD", "").strip()
    if not raw:
        return type_auto_threshold()
    try:
        value = float(raw)
    except ValueError:
        return type_auto_threshold()
    return min(0.99, max(0.3, value))


def _fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch)).lower()


def _filename_corpus(filename: str) -> str:
    """Normaliza nome do arquivo para matching (underscores/hifens → espaco)."""
    stem = Path(filename or "").stem
    cleaned = re.sub(r"[_\-.]+", " ", stem)
    return _fold(cleaned)


def _keyword_hits(folded: str, keyword: str) -> int:
    """Pontua keyword no texto. Tokens curtos (rg, cpf) usam borda de palavra."""
    key = _fold(keyword).strip()
    if not key:
        return 0
    tokens = key.split()
    if len(key) <= 3 and len(tokens) == 1:
        if re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", folded):
            return 2
        return 0
    if key in folded:
        return max(1, len(tokens))
    # Tokens significativos do keyword (ex.: "carteira de trabalho" vs "carteira trabalho")
    significant = [tok for tok in tokens if len(tok) > 2]
    if len(significant) >= 2 and all(tok in folded for tok in significant):
        return max(1, len(significant) - 1)
    return 0


@dataclass(frozen=True)
class ClassificationResult:
    document_type_codigo: str = ""
    document_type_id: int | None = None
    folder_name_hint: str = ""
    folder_id: int | None = None
    confidence: float = 0.0
    type_confidence: float = 0.0
    folder_match: str = ""  # "exact" | "partial" | ""
    applied_type: bool = False
    applied_folder: bool = False
    raw: dict | None = None


class RulesClassifier:
    """Sugere tipo por palavras-chave / nome do arquivo e pasta pelo nome no texto."""

    def classify(
        self,
        ocr_text: str,
        department_id: int,
        *,
        filename: str = "",
    ) -> ClassificationResult:
        text = ocr_text or ""
        folded = _fold(text)
        file_fold = _filename_corpus(filename)
        corpus = f"{folded}\n{file_fold}".strip()

        types = list(
            DocumentType.objects.filter(department_id=department_id, ativo=True).order_by(
                "ordem", "nome"
            )
        )
        best_type = None
        best_score = 0
        best_from_filename = False
        for doc_type in types:
            score = 0
            for keyword in doc_type.keyword_list():
                score += _keyword_hits(corpus, keyword)

            # Nome e codigo do tipo tambem contam (cadastro custom do usuario).
            nome_fold = _fold(doc_type.nome)
            if nome_fold and len(nome_fold) > 2:
                score += _keyword_hits(corpus, nome_fold)
            codigo = _fold(doc_type.codigo or "")
            if codigo:
                score += _keyword_hits(corpus, codigo)

            from_filename = False
            if file_fold:
                file_score = 0
                if codigo and _keyword_hits(file_fold, codigo):
                    file_score += 4
                nome_tokens = [tok for tok in nome_fold.split() if len(tok) > 2]
                if nome_tokens and all(tok in file_fold for tok in nome_tokens):
                    file_score += 5
                for keyword in doc_type.keyword_list():
                    hit = _keyword_hits(file_fold, keyword)
                    if hit:
                        file_score += hit + 1
                if file_score:
                    score += file_score
                    from_filename = True

            if score > best_score:
                best_score = score
                best_type = doc_type
                best_from_filename = from_filename

        type_confidence = 0.0
        if best_type and best_score:
            type_confidence = min(0.95, 0.40 + 0.10 * best_score)
            if best_from_filename and best_score >= 4:
                type_confidence = max(type_confidence, 0.85)

        folder_hint = _guess_person_name(text)
        folder_id = None
        folder_match = ""
        if folder_hint:
            folder = (
                SubjectFolder.objects.filter(
                    department_id=department_id,
                    ativo=True,
                    nome__iexact=folder_hint,
                )
                .order_by("id")
                .first()
            )
            if folder is not None:
                folder_id = folder.id
                folder_hint = folder.nome
                folder_match = "exact"
            else:
                for candidate in SubjectFolder.objects.filter(
                    department_id=department_id, ativo=True
                ).order_by("nome")[:200]:
                    candidate_fold = _fold(candidate.nome)
                    if candidate_fold and candidate_fold in folded:
                        folder_id = candidate.id
                        folder_hint = candidate.nome
                        folder_match = "partial"
                        break

        confidence = type_confidence
        if folder_match == "exact":
            confidence = min(0.98, confidence + 0.2)
        elif folder_match == "partial":
            confidence = min(0.9, confidence + 0.08)

        return ClassificationResult(
            document_type_codigo=(best_type.codigo if best_type else ""),
            document_type_id=(best_type.id if best_type else None),
            folder_name_hint=(folder_hint or "")[:255],
            folder_id=folder_id,
            confidence=confidence,
            type_confidence=type_confidence,
            folder_match=folder_match,
            raw={
                "score": best_score,
                "engine": "rules",
                "folder_match": folder_match,
                "type_confidence": type_confidence,
                "from_filename": best_from_filename,
                "filename": file_fold[:120],
            },
        )


def _guess_person_name(text: str) -> str:
    for line in (text or "").splitlines():
        cleaned = " ".join(line.strip().split())
        if len(cleaned) < 5 or len(cleaned) > 80:
            continue
        match = _NAME_LINE.search(cleaned)
        if not match:
            continue
        name = match.group(1).strip()
        folded = _fold(name)
        if any(
            token in folded
            for token in (
                "carteira",
                "trabalho",
                "certidao",
                "republica",
                "federativa",
                "habilitacao",
                "motorista",
            )
        ):
            continue
        return name
    return ""


def _classificacao_from_llm(llm_payload: dict) -> dict:
    """Extrai bloco rich do spec (ou monta a partir dos aliases)."""
    tipo = str(
        llm_payload.get("tipo") or llm_payload.get("document_type_codigo") or ""
    ).strip()
    try:
        conf = float(llm_payload.get("confianca", llm_payload.get("confidence", 0)) or 0)
    except (TypeError, ValueError):
        conf = 0.0
    return {
        "tipo": tipo,
        "tipos_secundarios": list(llm_payload.get("tipos_secundarios") or [])[:5],
        "confianca": conf,
        "evidencias": list(llm_payload.get("evidencias") or [])[:5],
        "segunda_hipotese": llm_payload.get("segunda_hipotese")
        or {"tipo": "outro_documento", "motivo_descarte": ""},
        "qualidade_leitura": llm_payload.get("qualidade_leitura") or "media",
        "revisao_humana": bool(llm_payload.get("revisao_humana")),
        "observacao": str(llm_payload.get("observacao") or "")[:300],
        "folder_name_hint": str(llm_payload.get("folder_name_hint") or "")[:255],
    }


def _merge_llm_result(
    rules: ClassificationResult,
    llm_payload: dict,
    department_id: int,
    *,
    hints: dict | None = None,
) -> ClassificationResult:
    from core.integrations.document_types_catalog import HUMAN_REVIEW_CONFIDENCE
    from core.integrations.llm_classify import llm_model

    codigo = str(
        llm_payload.get("tipo") or llm_payload.get("document_type_codigo") or ""
    ).strip()
    try:
        llm_conf = float(
            llm_payload.get("confianca", llm_payload.get("confidence", 0)) or 0
        )
    except (TypeError, ValueError):
        llm_conf = 0.0
    hint = str(llm_payload.get("folder_name_hint") or "").strip()[:255]
    classificacao = _classificacao_from_llm(llm_payload)

    document_type_id = rules.document_type_id
    document_type_codigo = rules.document_type_codigo
    type_confidence = rules.type_confidence
    mapped_in_acervo = False

    # Preferir LLM: regras so vencem se ja tinham tipo E confianca maior.
    prefer_llm = bool(codigo) and (
        not rules.document_type_id
        or llm_conf >= rules.type_confidence
        or llm_conf >= 0.55
    )
    if prefer_llm:
        from core.integrations.document_types_catalog import (
            LLM_TO_ACERVO_CODE,
            NON_LEARNABLE_TYPES,
            ensure_document_type,
        )

        # outro_documento → Outros no Acervo (evita "Sem tipo" na UI).
        acervo_codigo = LLM_TO_ACERVO_CODE.get(codigo, codigo)
        doc_type = (
            DocumentType.objects.filter(
                department_id=department_id, codigo=acervo_codigo, ativo=True
            )
            .order_by("id")
            .first()
        )
        created_type = False
        if doc_type is None and acervo_codigo not in NON_LEARNABLE_TYPES:
            # Aprende / reativa: promove codigo do catalogo para o Acervo.
            doc_type, created_type = ensure_document_type(department_id, acervo_codigo)
        if doc_type is not None:
            document_type_id = doc_type.id
            document_type_codigo = doc_type.codigo
            type_confidence = max(type_confidence, llm_conf)
            mapped_in_acervo = True
            classificacao["tipo_criado"] = created_type
            classificacao["tipo_acervo"] = doc_type.codigo
        else:
            # ilegivel ou codigo invalido: so sugestao (Sem tipo).
            document_type_codigo = codigo
            document_type_id = None
            type_confidence = max(type_confidence, llm_conf)
            classificacao["revisao_humana"] = True
            if not classificacao.get("observacao"):
                classificacao["observacao"] = (
                    "Tipo sugerido nao pode ser cadastrado automaticamente"
                )

    if llm_conf < HUMAN_REVIEW_CONFIDENCE:
        classificacao["revisao_humana"] = True
    if codigo == "ilegivel":
        classificacao["revisao_humana"] = True
        document_type_codigo = "ilegivel"
        document_type_id = None
    elif codigo == "outro_documento" and not mapped_in_acervo:
        classificacao["revisao_humana"] = True

    folder_name_hint = rules.folder_name_hint or hint
    folder_id = rules.folder_id
    folder_match = rules.folder_match

    # LLM so sugere nome; pasta so aplica se houver colaborador com match exato.
    if hint and folder_match != "exact":
        folder = (
            SubjectFolder.objects.filter(
                department_id=department_id,
                ativo=True,
                nome__iexact=hint,
            )
            .order_by("id")
            .first()
        )
        if folder is not None:
            folder_id = folder.id
            folder_name_hint = folder.nome
            folder_match = "exact"
        elif not folder_name_hint:
            folder_name_hint = hint
            folder_match = folder_match or "partial"

    confidence = type_confidence
    if folder_match == "exact":
        confidence = min(0.98, confidence + 0.15)

    raw = dict(rules.raw or {})
    raw.update(
        {
            "engine": "rules+llm",
            "llm_model": llm_payload.get("model") or llm_model(),
            "llm_confidence": llm_conf,
            "llm_codigo": codigo,
            "type_confidence": type_confidence,
            "folder_match": folder_match,
            "mapped_in_acervo": mapped_in_acervo,
            "revisao_humana": classificacao["revisao_humana"],
            "qualidade_leitura": classificacao.get("qualidade_leitura"),
            "vision": bool(llm_payload.get("vision")),
            "classificacao": classificacao,
            "hints": (hints or {}).get("hints") if hints else None,
        }
    )
    return ClassificationResult(
        document_type_codigo=document_type_codigo,
        document_type_id=document_type_id,
        folder_name_hint=folder_name_hint,
        folder_id=folder_id,
        confidence=confidence,
        type_confidence=type_confidence,
        folder_match=folder_match,
        raw=raw,
    )


class HybridClassifier:
    """Regras primeiro; LLM so se confianca baixa / sem tipo (ou force_llm)."""

    def __init__(self):
        self.rules = RulesClassifier()

    def classify(
        self,
        ocr_text: str,
        department_id: int,
        *,
        filename: str = "",
        force_llm: bool = False,
        image_path: str | Path | None = None,
    ) -> ClassificationResult:
        from core.integrations.doc_hints import extract_document_hints

        hints = extract_document_hints(ocr_text or "", filename or "")
        rules = self.rules.classify(ocr_text, department_id, filename=filename)
        # Anexa pistas mesmo no caminho so de regras (log / payload).
        rules_raw = dict(rules.raw or {})
        rules_raw["hints"] = hints.get("hints")
        rules = ClassificationResult(
            document_type_codigo=rules.document_type_codigo,
            document_type_id=rules.document_type_id,
            folder_name_hint=rules.folder_name_hint,
            folder_id=rules.folder_id,
            confidence=rules.confidence,
            type_confidence=rules.type_confidence,
            folder_match=rules.folder_match,
            applied_type=rules.applied_type,
            applied_folder=rules.applied_folder,
            raw=rules_raw,
        )

        need_llm = (
            force_llm
            or rules.type_confidence < llm_fallback_threshold()
            or not rules.document_type_id
        )
        if not need_llm:
            return rules

        from core.integrations.llm_classify import classify_with_llm, llm_configured

        if not llm_configured():
            return rules

        types = list(
            DocumentType.objects.filter(department_id=department_id, ativo=True).order_by(
                "ordem", "nome"
            )
        )
        catalog = [
            {
                "codigo": row.codigo,
                "nome": row.nome,
                "palavras_chave": row.palavras_chave or "",
            }
            for row in types
        ]
        llm_payload = classify_with_llm(
            ocr_text=ocr_text or "",
            filename=filename or "",
            types=catalog,
            precision=force_llm,
            hints=hints,
            image_path=image_path,
        )
        if not llm_payload:
            return rules
        return _merge_llm_result(rules, llm_payload, department_id, hints=hints)


def get_classifier() -> HybridClassifier:
    return HybridClassifier()


def apply_classification_to_scan(
    document,
    department_id: int,
    *,
    force_llm: bool = False,
    replace_type: bool = False,
) -> ClassificationResult:
    """Persiste sugestoes; auto-aplica tipo/pasta conforme limiares de seguranca.

    replace_type=True (modo precisao): pode substituir o tipo ja aplicado se a nova
    confianca atingir o limiar.
    """
    filename = getattr(document, "nome_original", "") or ""
    if not filename and getattr(document, "arquivo", None):
        filename = Path(document.arquivo.name).name
    result = get_classifier().classify(
        document.texto_extraido or "",
        department_id,
        filename=filename,
        force_llm=force_llm,
    )
    threshold = type_auto_threshold()
    # No modo precisao, aceita um pouco mais baixo se a LLM veio com boa confianca.
    if force_llm and (result.raw or {}).get("engine") == "rules+llm":
        threshold = min(threshold, 0.65)
    applied_type = False
    applied_folder = False

    updates = {
        "suggested_folder_name": result.folder_name_hint or "",
        "suggested_document_type_codigo": result.document_type_codigo or "",
        "classification_confidence": result.confidence,
    }

    can_set_type = bool(result.document_type_id) and result.type_confidence >= threshold
    if can_set_type:
        if replace_type or not document.document_type_id:
            updates["document_type_id"] = result.document_type_id
            applied_type = True

    # Colaborador: so match exato (evita mandar doc para pasta errada).
    if (
        result.folder_id
        and not document.subject_folder_id
        and result.folder_match == "exact"
    ):
        updates["subject_folder_id"] = result.folder_id
        applied_folder = True

    for key, value in updates.items():
        setattr(document, key, value)
    document.save(update_fields=list(updates.keys()))

    return ClassificationResult(
        document_type_codigo=result.document_type_codigo,
        document_type_id=result.document_type_id,
        folder_name_hint=result.folder_name_hint,
        folder_id=result.folder_id,
        confidence=result.confidence,
        type_confidence=result.type_confidence,
        folder_match=result.folder_match,
        applied_type=applied_type,
        applied_folder=applied_folder,
        raw=result.raw,
    )
