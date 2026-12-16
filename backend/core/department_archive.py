"""Envio de lotes tipo Documento para acervo do departamento (Wasabi)."""

from __future__ import annotations

import re
import tempfile
from datetime import date, timedelta
from pathlib import Path

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .integrations.wasabi_storage import (
    WasabiConfigurationError,
    WasabiObjectNotFound,
    WasabiSettings,
    WasabiUploadError,
    build_department_object_key,
    download_object,
    get_wasabi_settings,
    is_probable_wasabi_key,
    object_exists,
    upload_file,
)
from .integrations.document_fields import (
    extract_ctps_fields,
    is_ctps_document_type,
    leitura_automatica_ctps_ligada,
)
from .models import DepartmentDocument, DocumentType, Lote, ScanDocument, SubjectFolder

_MAX_KEY_COLLISIONS = 99


def is_department_document_lote(lote: Lote) -> bool:
    return lote.tipo_de_lote == Lote.Tipo.DOCUMENTO


# Qualquer sugestao com tipo e confianca > 0 preenche o select; revisao se < limiar alto.
APPLY_TYPE_MIN_CONFIDENCE = 0.01

_WHATSAPP_NAME = re.compile(r"^whatsapp\s+image", re.I)


def _default_validade(doc_type: DocumentType | None, data_emissao: date | None) -> date | None:
    if not doc_type or not data_emissao:
        return None
    code = (doc_type.validade_padrao or "").strip()
    if code == DocumentType.ValidadePadrao.MESES_12:
        return data_emissao + timedelta(days=365)
    if code == DocumentType.ValidadePadrao.MESES_24:
        return data_emissao + timedelta(days=730)
    return None


def classify_local_attachment(
    local_path: Path,
    *,
    department_id: int,
    filename: str = "",
    force_llm: bool = True,
) -> dict:
    """OCR + regras/LLM sobre arquivo local. Nao grava nada no banco."""
    from .digitalization import extract_document_data
    from .integrations.document_classifier import get_classifier, type_auto_threshold

    name = (filename or local_path.name or "").strip()
    meta = {
        "document_type_codigo": "",
        "document_type_id": None,
        "type_confidence": 0.0,
        "confidence": 0.0,
        "engine": "",
        "applied_type": False,
        "revisao_humana": False,
        "error": "",
    }
    texto_ocr = ""
    try:
        texto_ocr, _guide, _warning = extract_document_data(str(local_path))
    except (RuntimeError, ValueError, OSError) as error:
        meta["error"] = str(error) or "Falha ao ler o documento."

    result = get_classifier().classify(
        texto_ocr or "",
        department_id,
        filename=name,
        force_llm=force_llm,
        image_path=local_path,
    )
    raw = result.raw or {}
    rich = raw.get("classificacao") or {}
    type_confidence = float(result.type_confidence or 0)
    high_threshold = type_auto_threshold()
    if force_llm and raw.get("engine") == "rules+llm":
        high_threshold = min(high_threshold, 0.65)

    llm_revisao = bool(
        rich.get("revisao_humana")
        if "revisao_humana" in rich
        else raw.get("revisao_humana")
    )
    needs_review = llm_revisao or (
        type_confidence > 0 and type_confidence < high_threshold
    )

    engine = raw.get("engine") or ("rules+llm" if force_llm else "rules")
    meta.update(
        {
            "document_type_codigo": result.document_type_codigo or "",
            "document_type_id": result.document_type_id,
            "type_confidence": type_confidence,
            "confidence": float(result.confidence or 0),
            "engine": engine,
            "revisao_humana": needs_review,
            "vision": bool(raw.get("vision") or rich.get("vision")),
            "llm_model": raw.get("llm_model") or "",
        }
    )
    # Se pediu LLM e nao veio tipo, deixa pista clara para a UI.
    if force_llm and not result.document_type_id and not meta.get("error"):
        if engine == "rules" or not raw.get("llm_codigo"):
            meta["error"] = (
                "IA nao respondeu (verifique LLM no servidor). "
                "Escolha o tipo no select ou tente de novo com o botao IA."
            )
        elif result.document_type_codigo in ("ilegivel", ""):
            meta["error"] = "IA nao conseguiu ler o documento. Escolha o tipo manualmente."

    document_type = None
    # Sempre preenche o Tipo quando o classificador indica um id (usuario revisa e salva).
    if result.document_type_id and (
        type_confidence >= APPLY_TYPE_MIN_CONFIDENCE or bool(result.document_type_codigo)
    ):
        document_type = DocumentType.objects.filter(
            pk=result.document_type_id, department_id=department_id, ativo=True
        ).first()
        # Id veio inativo / de outro dept: cria/reativa pelo codigo do catalogo.
        if document_type is None and result.document_type_codigo:
            from .integrations.document_types_catalog import (
                LLM_TO_ACERVO_CODE,
                ensure_document_type,
            )

            acervo_codigo = LLM_TO_ACERVO_CODE.get(
                result.document_type_codigo, result.document_type_codigo
            )
            document_type, _created = ensure_document_type(department_id, acervo_codigo)
        meta["applied_type"] = document_type is not None
        if document_type is None:
            meta["document_type_id"] = None
            meta["sugestao_tipo_codigo"] = result.document_type_codigo or ""
            meta["revisao_humana"] = True
        else:
            meta["document_type_id"] = document_type.id
            meta["document_type_codigo"] = document_type.codigo or ""
            meta["sugestao_tipo_codigo"] = document_type.codigo or ""
            if needs_review or type_confidence < high_threshold:
                meta["revisao_humana"] = True
    elif result.document_type_codigo and result.document_type_codigo not in (
        "ilegivel",
        "",
    ):
        from .integrations.document_types_catalog import (
            LLM_TO_ACERVO_CODE,
            ensure_document_type,
        )

        acervo_codigo = LLM_TO_ACERVO_CODE.get(
            result.document_type_codigo, result.document_type_codigo
        )
        document_type, _created = ensure_document_type(department_id, acervo_codigo)
        meta["sugestao_tipo_codigo"] = acervo_codigo or result.document_type_codigo
        meta["revisao_humana"] = True
        if document_type is not None:
            meta["document_type_id"] = document_type.id
            meta["document_type_codigo"] = document_type.codigo or ""
            meta["applied_type"] = True
        else:
            meta["document_type_id"] = None
            meta["applied_type"] = False

    # Campos estaveis para a UI (mesmo quando nao aplica).
    meta.setdefault("sugestao_tipo_codigo", meta.get("document_type_codigo") or "")
    meta.setdefault("error", meta.get("error") or "")
    meta.setdefault("vision", bool(meta.get("vision")))

    return {"texto_ocr": texto_ocr or "", "document_type": document_type, "meta": meta}


def _titulo_looks_generic(titulo: str) -> bool:
    t = (titulo or "").strip().lower()
    if not t or t == "documento":
        return True
    return bool(_WHATSAPP_NAME.search(t))


def _suffix_from_key_or_name(key_or_name: str) -> str:
    name = (key_or_name or "").replace("\\", "/").split("/")[-1]
    suffix = Path(name).suffix.lower()
    if suffix in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
        return suffix
    return ".pdf"


def reclassify_department_document(
    document: DepartmentDocument,
    *,
    force_llm: bool = True,
    filename_hint: str = "",
) -> dict:
    """Re-roda OCR+IA no arquivo (local se pendente, Wasabi se verificado)."""
    pending = is_pending_document(document)
    key = (document.arquivo or "").strip()
    if not pending and (not key or not is_probable_wasabi_key(key)):
        raise ValueError("Documento sem arquivo no Wasabi para reclassificar.")
    if pending and not document.arquivo_local:
        raise ValueError("Documento pendente sem arquivo local para reclassificar.")

    name = (filename_hint or document.titulo or key or document.arquivo).strip()
    suffix = _suffix_from_key_or_name(name if "." in name else key or document.arquivo)
    tmp_path = None
    try:
        if pending:
            source_path = Path(document.arquivo_local.path)
            classified = classify_local_attachment(
                source_path,
                department_id=document.department_id,
                filename=name,
                force_llm=force_llm,
            )
        else:
            data = download_object(key)
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(data)
                tmp_path = Path(tmp.name)
            classified = classify_local_attachment(
                tmp_path,
                department_id=document.department_id,
                filename=name,
                force_llm=force_llm,
            )
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    meta = classified["meta"]
    doc_type = classified["document_type"]
    update_fields = []
    if classified["texto_ocr"]:
        document.texto_ocr = classified["texto_ocr"][:100000]
        update_fields.append("texto_ocr")
    if doc_type is not None:
        document.document_type = doc_type
        update_fields.append("document_type")
        if _titulo_looks_generic(document.titulo):
            document.titulo = doc_type.nome[:255]
            update_fields.append("titulo")
    if update_fields:
        document.save(update_fields=update_fields + ["updated_at"])

    return {
        "document_type_id": doc_type.id if doc_type else None,
        "document_type_codigo": meta.get("document_type_codigo") or "",
        "classificacao": meta,
        "applied": doc_type is not None,
    }


def ler_dados_documento(document: DepartmentDocument) -> dict:
    """Relê a ficha da CTPS (local se pendente, Wasabi se verificado). Grava so a ficha."""
    if not is_ctps_document_type(document.document_type):
        raise ValueError("Leitura de dados disponivel apenas para CTPS nesta versao.")
    tmp_path = None
    try:
        if is_pending_document(document):
            if not document.arquivo_local:
                raise ValueError("Documento pendente sem arquivo local.")
            source = Path(document.arquivo_local.path)
        else:
            key = (document.arquivo or "").strip()
            if not key or not is_probable_wasabi_key(key):
                raise ValueError("Documento sem arquivo no Wasabi para ler.")
            data = download_object(key)
            with tempfile.NamedTemporaryFile(delete=False, suffix=_suffix_from_key_or_name(key)) as tmp:
                tmp.write(data)
                tmp_path = Path(tmp.name)
            source = tmp_path
        dados = extract_ctps_fields(source)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    document.dados_extraidos = dados
    document.dados_lidos_em = timezone.now()
    document.save(update_fields=["dados_extraidos", "dados_lidos_em", "updated_at"])
    return dados


def attach_document_to_folder(
    *,
    folder: SubjectFolder,
    local_path: Path,
    document_type: DocumentType | None,
    user,
    titulo: str = "",
    data_emissao: date | None = None,
    data_validade: date | None = None,
    texto_ocr: str = "",
    auto_classify: bool = False,
    force_llm: bool = True,
    filename: str = "",
    require_pending: bool = False,
) -> tuple[DepartmentDocument, dict]:
    """Anexa arquivo direto ao prontuario (sem passar pelo lote de digitalizacao).

    Se auto_classify=True e document_type nao vier preenchido, roda OCR+LLM.
    Retorna (documento, meta_classificacao).
    """
    if document_type is not None and document_type.department_id != folder.department_id:
        raise ValueError("Tipo de documento nao pertence ao departamento da pasta.")

    wasabi = get_wasabi_settings()
    if require_pending and wasabi is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado; o documento nao foi anexado.")

    classification_meta = {
        "document_type_codigo": "",
        "document_type_id": None,
        "type_confidence": 0.0,
        "confidence": 0.0,
        "engine": "",
        "applied_type": False,
        "revisao_humana": False,
        "error": "",
        "auto_classify": bool(auto_classify),
    }

    if document_type is None and auto_classify:
        classified = classify_local_attachment(
            local_path,
            department_id=folder.department_id,
            filename=filename or local_path.name,
            force_llm=force_llm,
        )
        texto_ocr = classified["texto_ocr"] or texto_ocr
        document_type = classified["document_type"]
        classification_meta.update(classified["meta"])
        classification_meta["auto_classify"] = True
    elif document_type is not None:
        classification_meta["document_type_codigo"] = document_type.codigo or ""
        classification_meta["document_type_id"] = document_type.id
        classification_meta["applied_type"] = True
        classification_meta["engine"] = "manual"

    dados_extraidos: dict = {}
    dados_lidos_em = None
    if is_ctps_document_type(document_type) and leitura_automatica_ctps_ligada():
        # Opcional (REDGED_CTPS_LEITURA_AUTO=1): le a ficha enquanto o arquivo esta no disco.
        dados_extraidos = extract_ctps_fields(local_path)
        dados_lidos_em = timezone.now()

    resolved_titulo = (
        (titulo or "").strip()
        or (document_type.nome if document_type else "")
        or filename
        or local_path.name
        or "Documento"
    )
    if data_validade is None and data_emissao is not None:
        data_validade = _default_validade(document_type, data_emissao)

    original_name = _original_name(filename or local_path.name)
    created_by = user if getattr(user, "is_authenticated", False) else None

    if wasabi is not None:
        # Verificacao pendente: o arquivo fica local ate o usuario aceitar (verificar).
        with transaction.atomic():
            archived = DepartmentDocument.objects.create(
                department_id=folder.department_id,
                folder_id=folder.id,
                document_type_id=document_type.id if document_type else None,
                titulo=resolved_titulo[:255],
                arquivo=original_name,
                status=DepartmentDocument.Verificacao.PENDENTE,
                texto_ocr=(texto_ocr or "")[:100000],
                dados_extraidos=dados_extraidos,
                dados_lidos_em=dados_lidos_em,
                data_emissao=data_emissao,
                data_validade=data_validade,
                created_by=created_by,
            )
            archived.arquivo_local.save(
                original_name, ContentFile(local_path.read_bytes()), save=True
            )
        return archived, classification_meta

    with transaction.atomic():
        archived = DepartmentDocument.objects.create(
            department_id=folder.department_id,
            folder_id=folder.id,
            document_type_id=document_type.id if document_type else None,
            titulo=resolved_titulo[:255],
            arquivo=local_path.name,
            texto_ocr=(texto_ocr or "")[:100000],
            dados_extraidos=dados_extraidos,
            dados_lidos_em=dados_lidos_em,
            data_emissao=data_emissao,
            data_validade=data_validade,
            created_by=created_by,
        )
    return archived, classification_meta


def is_pending_document(document: DepartmentDocument) -> bool:
    return document.status == DepartmentDocument.Verificacao.PENDENTE


def _original_name(name: str) -> str:
    base = Path((name or "").replace("\\", "/")).name.strip()
    return base[:255] or "documento.pdf"


def _unique_department_key(
    *,
    department_slug: str,
    matricula: str,
    folder_id: int | None,
    filename: str,
    settings: WasabiSettings,
) -> str:
    """Chave {prefix}{departamento}/{matricula}/{nome}; se ja existir, usa nome-2, nome-3..."""
    base = build_department_object_key(
        department_slug=department_slug,
        matricula=matricula,
        folder_id=folder_id,
        filename=filename,
        settings=settings,
    )
    if not object_exists(base, settings):
        return base
    head, _, name = base.rpartition("/")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    else:
        ext = "." + ext
    for number in range(2, _MAX_KEY_COLLISIONS + 1):
        candidate = "%s/%s-%d%s" % (head, stem, number, ext)
        if not object_exists(candidate, settings):
            return candidate
    raise WasabiUploadError("Nome de arquivo ja usado no Wasabi para este colaborador: %s" % name)


def _upload_department_file(
    local_path: Path,
    *,
    department_slug: str,
    folder: SubjectFolder,
    filename: str,
    settings: WasabiSettings,
) -> str:
    key = _unique_department_key(
        department_slug=department_slug,
        matricula=folder.matricula or "",
        folder_id=folder.id,
        filename=_original_name(filename),
        settings=settings,
    )
    upload_file(local_path, key, settings=settings)
    return key


def verify_department_document(
    document: DepartmentDocument,
    user,
    *,
    settings: WasabiSettings | None = None,
) -> DepartmentDocument:
    """Aceita o documento pendente: sobe ao Wasabi com o nome original e remove a copia local."""
    if not is_pending_document(document):
        return document
    if not document.arquivo_local:
        raise ValueError("Documento pendente sem arquivo local.")
    if not document.document_type_id:
        raise ValueError("Defina o tipo do documento antes de verificar.")
    settings = settings or get_wasabi_settings()
    if settings is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado.")

    local_file = document.arquivo_local
    original = _original_name(document.arquivo or document.titulo or "documento.pdf")
    key = _upload_department_file(
        Path(local_file.path),
        department_slug=document.department.slug,
        folder=document.folder,
        filename=original,
        settings=settings,
    )
    document.arquivo = key
    document.status = DepartmentDocument.Verificacao.VERIFICADO
    document.verificado_em = timezone.now()
    document.verificado_por = user if getattr(user, "is_authenticated", False) else None
    document.arquivo_local = None
    with transaction.atomic():
        document.save(
            update_fields=[
                "arquivo",
                "status",
                "verificado_em",
                "verificado_por",
                "arquivo_local",
                "updated_at",
            ]
        )
    try:
        local_file.delete(save=False)
    except OSError:
        pass
    return document


def send_department_documents_lote(lote: Lote, user) -> dict:
    summary = {
        "enviados": 0,
        "ignorados": 0,
        "erros": [],
        "wasabi": False,
    }
    if not is_department_document_lote(lote):
        summary["erros"].append({"detail": "Lote nao e do tipo Documento."})
        return summary
    if not lote.department_id:
        summary["erros"].append({"detail": "Lote sem departamento."})
        return summary

    wasabi = None
    try:
        wasabi = get_wasabi_settings()
        summary["wasabi"] = wasabi is not None
    except WasabiConfigurationError as error:
        summary["erros"].append({"detail": str(error)})
        return summary

    documents = (
        ScanDocument.objects.filter(lote=lote, department_document__isnull=True)
        .select_related("subject_folder", "document_type")
        .order_by("id")
    )
    for document in documents:
        if not document.arquivo:
            summary["ignorados"] += 1
            summary["erros"].append(
                {"documento_id": document.id, "detail": "Documento sem arquivo."}
            )
            continue
        if not document.subject_folder_id:
            summary["ignorados"] += 1
            summary["erros"].append(
                {
                    "documento_id": document.id,
                    "detail": "Selecione o colaborador antes de enviar.",
                }
            )
            continue
        if document.subject_folder.department_id != lote.department_id:
            summary["ignorados"] += 1
            summary["erros"].append(
                {
                    "documento_id": document.id,
                    "detail": "Pasta nao pertence ao departamento do lote.",
                }
            )
            continue

        doc_type = document.document_type
        titulo = (
            (doc_type.nome if doc_type else "")
            or document.suggested_document_type_codigo
            or document.nome_original
            or "Documento"
        )
        local_path = Path(document.arquivo.path)
        object_key = ""
        if wasabi is not None:
            try:
                object_key = _upload_department_file(
                    local_path,
                    department_slug=lote.department.slug,
                    folder=document.subject_folder,
                    filename=document.nome_original or local_path.name,
                    settings=wasabi,
                )
            except (WasabiUploadError, WasabiConfigurationError, OSError) as error:
                summary["erros"].append(
                    {"documento_id": document.id, "detail": str(error)}
                )
                continue

        now = timezone.now()
        with transaction.atomic():
            archived = DepartmentDocument.objects.create(
                department_id=lote.department_id,
                folder_id=document.subject_folder_id,
                document_type_id=document.document_type_id,
                titulo=titulo[:255],
                arquivo=object_key or local_path.name,
                texto_ocr=(document.texto_extraido or "")[:100000],
                lote=lote,
                scan_document=document,
                status=DepartmentDocument.Verificacao.VERIFICADO,
                verificado_em=now,
                verificado_por=user if getattr(user, "is_authenticated", False) else None,
                created_by=user if getattr(user, "is_authenticated", False) else None,
            )
            document.department_document = archived
            document.save(update_fields=["department_document"])
        summary["enviados"] += 1

    return summary
