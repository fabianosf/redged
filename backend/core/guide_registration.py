from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from django.db import transaction
from django.utils.dateparse import parse_date

from .integration_service import is_oracle_configured
from .integrations.wasabi_storage import (
    WasabiConfigurationError,
    WasabiUploadError,
    build_object_key,
    get_wasabi_settings,
    is_probable_wasabi_key,
    is_wasabi_configured,
    upload_file,
)
from .integrations.oracle_globus import (
    OracleUnavailable,
    fetch_guia_by_codigo,
    map_guia_row,
)
from .department_archive import is_department_document_lote
from .models import Guia, LoteDeGuia, ScanDocument, Status

REQUIRED_GUIDE_FIELDS = (
    "guia",
    "data_guia",
    "nome_motorista",
    "placa",
    "linha",
)

STATUS_REGISTRADA = "Registrada"
STATUS_AGUARDANDO = "Aguardando conferencia"


def _normalize_date(value: Any):
    if value is None or value == "":
        return None
    if hasattr(value, "date"):
        return value.date()
    if isinstance(value, str):
        return parse_date(value[:10])
    return value


def fetch_oracle_guide(guide_code: str) -> tuple[dict, bool, str]:
    """Return (field_dict, oracle_found, oracle_status)."""
    if not is_oracle_configured():
        return {}, False, "disabled"
    try:
        rows = fetch_guia_by_codigo(guide_code)
    except ValueError as error:
        return {}, False, "error:%s" % error
    except OracleUnavailable:
        return {}, False, "unavailable"
    if not rows:
        return {}, False, "not_found"
    mapped = map_guia_row(rows[0])
    return {
        "guia": mapped.get("guia") or guide_code,
        "data_guia": _normalize_date(mapped.get("data_guia")),
        "empresa": mapped.get("empresa") or "",
        "linha": mapped.get("linha") or "",
        "carro": mapped.get("carro") or "",
        "placa": mapped.get("placa") or "",
        "matricula_motorista": mapped.get("matricula_motorista") or "",
        "nome_motorista": mapped.get("nome_motorista") or "",
    }, True, "found"


def build_guide_payload(
    *,
    guide_code: str,
    document: ScanDocument,
    oracle_fields: dict | None = None,
    existing: LoteDeGuia | None = None,
    overrides: dict | None = None,
) -> dict:
    payload = {
        "guia": guide_code,
        "data_guia": None,
        "empresa": "",
        "linha": "",
        "carro": "",
        "placa": "",
        "matricula_motorista": "",
        "nome_motorista": "",
        "arquivo": document.arquivo.name if document.arquivo else "",
        "lote": document.lote,
    }
    if existing:
        payload.update(
            {
                "guia": existing.guia or guide_code,
                "data_guia": existing.data_guia,
                "empresa": existing.empresa or "",
                "linha": existing.linha or "",
                "carro": existing.carro or "",
                "placa": existing.placa or "",
                "matricula_motorista": existing.matricula_motorista or "",
                "nome_motorista": existing.nome_motorista or "",
                "arquivo": existing.arquivo or payload["arquivo"],
            }
        )
    if oracle_fields:
        for key, value in oracle_fields.items():
            if key == "data_guia":
                payload["data_guia"] = _normalize_date(value)
            elif key in payload and value not in (None, ""):
                payload[key] = value
    if overrides:
        for key, value in overrides.items():
            if key not in payload:
                continue
            if key == "data_guia":
                payload["data_guia"] = _normalize_date(value)
            elif value is not None:
                payload[key] = value
    return payload


def _serialize_preview_field(key: str, value):
    if key == "data_guia":
        normalized = _normalize_date(value)
        return normalized.isoformat() if normalized else ""
    if key == "lote":
        return getattr(value, "id", None)
    return value


def missing_fields(payload: dict) -> list[str]:
    missing: list[str] = []
    for field in REQUIRED_GUIDE_FIELDS:
        value = payload.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(field)
    return missing


def _status_record(name: str, color: str) -> Status:
    """Usa um status pelo nome. Se o cadastro tiver o mesmo nome repetido, fica o mais antigo.

    O modelo nao impede nome duplicado. ``get_or_create`` quebrava o registro da guia
    com "returned more than one Status" e a tela mostrava esse texto em ingles.
    """
    record = Status.objects.filter(name=name).order_by("id").first()
    if record is not None:
        return record
    return Status.objects.create(name=name, highlight_color=color)


def preview_registration(
    document: ScanDocument,
    guide_code: str,
    *,
    overrides: dict | None = None,
) -> dict:
    guide_code = str(guide_code or document.codigo_detectado or "").strip()
    existing = document.guia_vinculada
    oracle_fields, oracle_found, oracle_status = (
        fetch_oracle_guide(guide_code) if guide_code else ({}, False, "disabled")
    )
    payload = build_guide_payload(
        guide_code=guide_code,
        document=document,
        oracle_fields=oracle_fields,
        existing=existing,
        overrides=overrides,
    )
    missing = missing_fields(payload)
    return {
        "guia": guide_code,
        "payload": {
            key: _serialize_preview_field(key, payload.get(key))
            for key in (
                "guia",
                "data_guia",
                "empresa",
                "linha",
                "carro",
                "placa",
                "matricula_motorista",
                "nome_motorista",
                "arquivo",
                "lote",
            )
        },
        "missing_fields": missing,
        "oracle_found": oracle_found,
        "oracle_status": oracle_status,
        "ready_to_register": _can_register(
            missing, oracle_found, mode="auto", manual=False
        ),
    }


def _can_register(
    missing: list[str],
    oracle_found: bool,
    *,
    mode: str,
    manual: bool,
) -> bool:
    if missing:
        return False
    if mode == "manual" or manual:
        return True
    if mode == "auto":
        return oracle_found
    return not missing


def apply_reading_correction(document: ScanDocument, guide_code: str) -> ScanDocument:
    guide_code = str(guide_code or "").strip()
    if not guide_code or len(guide_code) > 255:
        return document
    update_fields = ["codigo_detectado"]
    document.codigo_detectado = guide_code[:255]
    if document.erro_processamento:
        document.erro_processamento = ""
        update_fields.append("erro_processamento")
        document.status_processamento = ScanDocument.ProcessingStatus.REVIEW
        update_fields.append("status_processamento")
    document.save(update_fields=update_fields)
    return document


def register_document_guide(
    document: ScanDocument,
    guide_code: str,
    user,
    *,
    mode: str = "auto",
    manual: bool = False,
    overrides: dict | None = None,
    prefer_existing: bool = True,
    persist_reading: bool = True,
) -> dict:
    raw_code = str(guide_code or document.codigo_detectado or "").strip()
    if persist_reading and guide_code:
        apply_reading_correction(document, raw_code)
    guide_code = raw_code
    if not guide_code or len(guide_code) > 255:
        return {
            "ok": False,
            "status": "revisao",
            "missing_fields": ["guia"],
            "oracle_found": False,
            "oracle_status": "invalid_code",
            "guia_id": document.guia_vinculada_id,
        }

    existing = document.guia_vinculada
    if prefer_existing and not existing:
        existing = LoteDeGuia.objects.filter(
            lote=document.lote, guia=guide_code
        ).first()
        if existing and existing.documentos.exclude(pk=document.pk).exists():
            return {
                "ok": False,
                "status": "revisao",
                "missing_fields": ["guia"],
                "oracle_found": False,
                "oracle_status": "duplicate",
                "guia_id": existing.id,
            }

    oracle_fields, oracle_found, oracle_status = fetch_oracle_guide(guide_code)
    payload = build_guide_payload(
        guide_code=guide_code,
        document=document,
        oracle_fields=oracle_fields,
        existing=existing,
        overrides=overrides,
    )
    missing = missing_fields(payload)
    ready = _can_register(missing, oracle_found, mode=mode, manual=manual)
    status_name = STATUS_REGISTRADA if ready else STATUS_AGUARDANDO
    status_record = _status_record(
        status_name,
        "#10b981" if ready else "#f59e0b",
    )

    if existing:
        guide = existing
        guide.guia = payload["guia"]
        guide.data_guia = payload["data_guia"]
        guide.empresa = payload["empresa"]
        guide.linha = payload["linha"]
        guide.carro = payload["carro"]
        guide.placa = payload["placa"]
        guide.matricula_motorista = payload["matricula_motorista"]
        guide.nome_motorista = payload["nome_motorista"]
        guide.arquivo = payload["arquivo"] or guide.arquivo
        guide.status = status_record
        guide.oracle_status = str(oracle_status or "")[:255]
        guide.save()
    else:
        guide = LoteDeGuia.objects.create(
            guia=payload["guia"],
            data_guia=payload["data_guia"],
            empresa=payload["empresa"],
            linha=payload["linha"],
            carro=payload["carro"],
            placa=payload["placa"],
            matricula_motorista=payload["matricula_motorista"],
            nome_motorista=payload["nome_motorista"],
            arquivo=payload["arquivo"],
            lote=document.lote,
            status=status_record,
            oracle_status=str(oracle_status or "")[:255],
            created_by=user,
        )

    if document.guia_vinculada_id != guide.id:
        document.guia_vinculada = guide
        document.save(update_fields=["guia_vinculada"])

    return {
        "ok": ready,
        "status": "registrada" if ready else "revisao",
        "missing_fields": missing,
        "oracle_found": oracle_found,
        "oracle_status": oracle_status,
        "guia_id": guide.id,
        "guide": guide,
    }


def link_document_to_guia(document, guide_code, user, *, prefer_existing=True) -> bool:
    if document.guia_vinculada_id:
        return True
    result = register_document_guide(
        document,
        guide_code,
        user,
        mode="auto",
        manual=False,
        prefer_existing=prefer_existing,
    )
    if result.get("oracle_status") == "duplicate":
        return False
    return bool(result.get("guia_id"))


STATUS_CONCLUIDA = "Concluida"
STATUS_DUPLICADA = "Duplicada"

SYSTEM_STATUS_NAMES = frozenset(
    {
        STATUS_AGUARDANDO,
        STATUS_REGISTRADA,
        STATUS_CONCLUIDA,
        STATUS_DUPLICADA,
    }
)

SYSTEM_STATUS_ROLES = {
    STATUS_AGUARDANDO: (
        "Conferencia incompleta, dados do Oracle ou campos obrigatorios faltando."
    ),
    STATUS_REGISTRADA: (
        "Guia conferida e pronta para Enviar lote (com PDF e campos obrigatorios)."
    ),
    STATUS_CONCLUIDA: (
        "Ja gravada no cadastro definitivo; ignorada em novo envio do lote."
    ),
    STATUS_DUPLICADA: (
        "Conflito no cadastro definitivo; ignorada em novo envio do lote."
    ),
}


def is_system_status(name: str) -> bool:
    return (name or "").strip() in SYSTEM_STATUS_NAMES


def _wasabi_enabled_flag() -> bool:
    return os.environ.get("REDGED_WASABI_ENABLED", "0").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def resolve_scan_document_for_guide(guide: LoteDeGuia) -> ScanDocument | None:
    return (
        ScanDocument.objects.filter(guia_vinculada=guide)
        .exclude(arquivo="")
        .order_by("-id")
        .first()
    )


def _arquivo_for_wasabi_upload(guide: LoteDeGuia, lote_id: int, settings) -> str:
    document = resolve_scan_document_for_guide(guide)
    if not document or not document.arquivo:
        raise WasabiUploadError(
            "Guia %s sem PDF vinculado; digitalize ou envie o arquivo antes de Enviar lote."
            % guide.guia
        )
    local_path = Path(document.arquivo.path)
    if not local_path.is_file():
        raise WasabiUploadError(
            "Arquivo local ausente para a guia %s (%s)." % (guide.guia, document.arquivo.name)
        )
    filename = document.nome_original or Path(document.arquivo.name).name
    key = build_object_key(lote_id=lote_id, filename=filename, settings=settings)
    return upload_file(local_path, key, settings)


def _new_send_lote_summary() -> dict:
    return {
        "enviadas": 0,
        "duplicadas": 0,
        "pendentes": 0,
        "ignoradas": 0,
        "wasabi_enviados": 0,
        "wasabi_detalhe": [],
        "erros": [],
        "pendentes_detalhe": [],
    }


def iter_send_lot_to_database(lote, user):
    """Gera eventos de progresso (NDJSON) e termina com type=complete + summary."""
    summary = _new_send_lote_summary()
    wasabi_settings = None
    if _wasabi_enabled_flag():
        try:
            wasabi_settings = get_wasabi_settings()
        except WasabiConfigurationError as error:
            summary["erros"].append({"guia_id": None, "detail": str(error)})
            yield {"type": "complete", "summary": summary}
            return

    concluida = _status_record(STATUS_CONCLUIDA, "#2563eb")
    duplicada = _status_record(STATUS_DUPLICADA, "#dc2626")
    guides = list(
        LoteDeGuia.objects.filter(lote=lote).select_related("status").order_by("id")
    )
    total = len(guides)
    yield {
        "type": "start",
        "total": total,
        "wasabi_enabled": wasabi_settings is not None,
        "lote_id": lote.id,
    }

    for index, guide in enumerate(guides, start=1):
        guia_num = guide.guia or ""
        status_name = guide.status.name if guide.status_id else ""

        def step(phase: str, detail: str, **extra: Any):
            payload = {
                "type": "step",
                "index": index,
                "total": total,
                "guia": guia_num,
                "phase": phase,
                "detail": detail,
            }
            payload.update(extra)
            return payload

        if status_name in (STATUS_CONCLUIDA, STATUS_DUPLICADA):
            summary["ignoradas"] += 1
            yield step("ignorada", "Ja enviada ou duplicada; nao reenviada.")
            continue

        missing = missing_fields(
            {
                "guia": guide.guia,
                "data_guia": guide.data_guia,
                "nome_motorista": guide.nome_motorista,
                "placa": guide.placa,
                "linha": guide.linha,
            }
        )
        if status_name != STATUS_REGISTRADA or missing:
            summary["pendentes"] += 1
            summary["pendentes_detalhe"].append(
                {
                    "guia_id": guide.id,
                    "guia": guide.guia,
                    "status": status_name,
                    "missing_fields": missing,
                }
            )
            yield step(
                "pendente",
                "Pendente de conferencia ou dados faltando; nao enviada.",
            )
            continue

        try:
            if wasabi_settings is not None:
                yield step("wasabi", "Enviando PDF ao Wasabi...")
            else:
                yield step("banco", "Gravando na base definitiva...")

            with transaction.atomic():
                if Guia.objects.filter(guia=guide.guia).exists():
                    guide.status = duplicada
                    guide.save(update_fields=["status", "updated_at"])
                    summary["duplicadas"] += 1
                    yield step("duplicada", "Numero ja existe na base definitiva.")
                    continue
                arquivo_final = guide.arquivo
                if wasabi_settings is not None:
                    lote_id = guide.lote_id or lote.id
                    arquivo_final = _arquivo_for_wasabi_upload(
                        guide, lote_id, wasabi_settings
                    )
                    guide.arquivo = arquivo_final
                    guide.save(update_fields=["arquivo", "updated_at"])
                Guia.objects.create(
                    guia=guide.guia,
                    arquivo=arquivo_final,
                    data_guia=guide.data_guia,
                    empresa=guide.empresa,
                    linha=guide.linha,
                    carro=guide.carro,
                    placa=guide.placa,
                    matricula_motorista=guide.matricula_motorista,
                    nome_motorista=guide.nome_motorista,
                    caixa=guide.caixa,
                    lote_id=guide.lote_id,
                    status_id=concluida.id,
                    created_by=user,
                )
                guide.status = concluida
                guide.save(update_fields=["status", "updated_at"])
                summary["enviadas"] += 1
                if wasabi_settings is not None:
                    summary["wasabi_enviados"] += 1
                    summary["wasabi_detalhe"].append(
                        {"guia": guide.guia, "chave": arquivo_final}
                    )
                    yield step(
                        "concluida",
                        "Enviada ao banco e Wasabi.",
                        wasabi_key=arquivo_final,
                    )
                else:
                    yield step("concluida", "Enviada ao banco.")
        except Exception as error:  # noqa: BLE001 - uma guia nao derruba o envio
            document = resolve_scan_document_for_guide(guide)
            summary["erros"].append(
                {
                    "guia_id": guide.id,
                    "guia": guide.guia,
                    "documento_id": document.id if document else None,
                    "detail": str(error),
                }
            )
            yield step("erro", str(error))

    yield {"type": "complete", "summary": summary}


def send_lot_to_database(lote, user) -> dict:
    """Passo 4 do legado: envia as guias Registradas do lote para a tabela definitiva."""
    summary = _new_send_lote_summary()
    for event in iter_send_lot_to_database(lote, user):
        if event.get("type") == "complete":
            summary = event["summary"]
    return summary


_FIELD_LABELS = {
    "guia": "numero da guia",
    "data_guia": "data",
    "nome_motorista": "motorista",
    "placa": "placa",
    "linha": "linha",
}
_GUIDE_NUMBER_RE = re.compile(r"\d{8,12}")


def suggest_guide_number(code: str) -> str:
    """Sugere somente os digitos da guia quando o texto lido traz letras/sufixos."""
    code = str(code or "").strip()
    if not code or (code.isdigit() and 8 <= len(code) <= 12):
        return ""
    match = _GUIDE_NUMBER_RE.search(code)
    return match.group(0) if match and match.group(0) != code else ""


def _is_valid_guide_number(code: str) -> bool:
    return code.isdigit() and 8 <= len(code) <= 12


def _guide_summary(guide: LoteDeGuia | None) -> dict:
    if not guide:
        return {}
    return {
        "nome_motorista": guide.nome_motorista or "",
        "placa": guide.placa or "",
        "linha": guide.linha or "",
        "empresa": guide.empresa or "",
        "data_guia": (
            guide.data_guia.isoformat()
            if hasattr(guide.data_guia, "isoformat")
            else str(guide.data_guia or "")
        ),
    }


def _state_result(
    situacao,
    tom,
    titulo,
    detalhe,
    acao,
    *,
    campos_faltando=None,
    sugestao_numero="",
    resumo=None,
    wasabi_chave="",
):
    return {
        "situacao": situacao,
        "tom": tom,
        "titulo": titulo,
        "detalhe": detalhe,
        "proxima_acao": acao,
        "campos_faltando": list(campos_faltando or []),
        "sugestao_numero": sugestao_numero or "",
        "resumo": resumo or {},
        "wasabi_chave": wasabi_chave,
        "wasabi_no_bucket": bool(wasabi_chave),
    }


def describe_archive_document_state(document: ScanDocument) -> dict:
    """Situacao de lote Documento (arquivo / DP): sem fluxo de guia.

    Colaborador (pasta) e obrigatorio para enviar; tipo e opcional.
    """
    if document.department_document_id:
        return _state_result(
            "enviada",
            "info",
            "No arquivo",
            "Documento enviado ao arquivo do departamento.",
            "nenhuma",
        )
    if document.status_processamento == ScanDocument.ProcessingStatus.PENDING:
        return _state_result(
            "aguardando_leitura",
            "neutral",
            "Processando",
            "Aguarde o processamento do arquivo.",
            "ocr",
        )
    if document.status_processamento == ScanDocument.ProcessingStatus.FAILED:
        return _state_result(
            "falha_leitura",
            "danger",
            "Falha no processamento",
            document.erro_processamento
            or "Nao foi possivel processar o documento. Tente Executar OCR.",
            "ocr",
        )
    if not document.subject_folder_id:
        return _state_result(
            "classificar",
            "warning",
            "Sem colaborador",
            "Defina o colaborador antes de enviar ao arquivo.",
            "classificar",
            campos_faltando=["colaborador"],
        )
    return _state_result(
        "pronta",
        "success",
        "Pronto",
        "Pronto para enviar ao arquivo.",
        "nenhuma",
    )


def describe_document_state(document: ScanDocument) -> dict:
    """Situacao unica do documento para a tela de digitalizacao.

    situacao: aguardando_leitura, falha_leitura, sem_numero, numero_invalido,
    nao_registrada, oracle_indisponivel, oracle_desligado, oracle_erro,
    nao_encontrada, dados_incompletos, pronta, duplicada, enviada,
    classificar (lote Documento / acervo).
    tom: success, info, warning, danger, neutral.
    proxima_acao: nenhuma, ocr, digitar, usar_sugestao, registrar,
    tentar_novamente, corrigir_manual, conferir, classificar.
    """
    lote = getattr(document, "lote", None)
    if lote is not None and is_department_document_lote(lote):
        return describe_archive_document_state(document)

    guide = document.guia_vinculada
    status_name = guide.status.name if guide is not None and guide.status_id else ""
    code = (document.codigo_detectado or "").strip()
    suggestion = suggest_guide_number(code)
    summary = _guide_summary(guide)
    missing: list[str] = []
    if guide is not None:
        missing = missing_fields(
            {
                "guia": guide.guia,
                "data_guia": guide.data_guia,
                "nome_motorista": guide.nome_motorista,
                "placa": guide.placa,
                "linha": guide.linha,
            }
        )
    missing_labels = [_FIELD_LABELS.get(item, item) for item in missing]

    def result(situacao, tom, titulo, detalhe, acao, wasabi_chave=""):
        return _state_result(
            situacao,
            tom,
            titulo,
            detalhe,
            acao,
            campos_faltando=missing_labels,
            sugestao_numero=suggestion,
            resumo=summary,
            wasabi_chave=wasabi_chave,
        )

    if document.status_processamento == ScanDocument.ProcessingStatus.PENDING:
        return result(
            "aguardando_leitura",
            "neutral",
            "Lendo documento",
            "O sistema esta lendo o PDF. Se demorar, use Executar OCR.",
            "ocr",
        )
    if status_name == STATUS_CONCLUIDA:
        wasabi_key = ""
        detalhe = "Guia %s gravada na base definitiva do RedGED." % (
            guide.guia if guide else code
        )
        if guide:
            definitive = Guia.objects.filter(guia=guide.guia).first()
            if definitive and is_probable_wasabi_key(definitive.arquivo):
                wasabi_key = definitive.arquivo.strip()
                detalhe += " PDF no Wasabi (chave: %s)." % wasabi_key
            elif definitive and definitive.arquivo:
                detalhe += " PDF apenas local (%s), nao no Wasabi." % definitive.arquivo
        return result("enviada", "info", "Enviada ao banco", detalhe, "nenhuma", wasabi_key)
    if status_name == STATUS_DUPLICADA:
        guia_num = guide.guia if guide else code
        detalhe = (
            "A guia %s ja existe na base definitiva (menu Guias). "
            "Este documento nao sera reenviado ao Wasabi."
        ) % guia_num
        wasabi_key = ""
        existing = Guia.objects.filter(guia=guia_num).first()
        if existing:
            if is_probable_wasabi_key(existing.arquivo):
                wasabi_key = existing.arquivo.strip()
                detalhe += " Envio anterior: Wasabi sim (chave: %s)." % wasabi_key
            elif existing.arquivo:
                detalhe += " Envio anterior: Wasabi nao (arquivo local: %s)." % existing.arquivo
            if existing.lote_id:
                detalhe += " Lote definitivo: %s." % existing.lote_id
        return result("duplicada", "danger", "Ja existe no banco", detalhe, "conferir", wasabi_key)
    if document.status_processamento == ScanDocument.ProcessingStatus.FAILED:
        erro = document.erro_processamento or "Falha na leitura do documento."
        acao = "reenviar_arquivo" if "ausente" in erro.lower() else "ocr"
        return result(
            "falha_leitura",
            "danger",
            "Nao foi possivel ler",
            erro,
            acao,
        )
    if status_name == STATUS_REGISTRADA:
        detalhe = "Dados conferidos. Clique em Enviar lote quando todas estiverem prontas."
        if is_wasabi_configured():
            detalhe += " O PDF sera enviado ao Wasabi neste passo."
        return result("pronta", "success", "Pronta para enviar", detalhe, "nenhuma")
    if not code:
        return result(
            "sem_numero",
            "warning",
            "Numero nao encontrado",
            "Nao foi possivel ler o numero da guia. Digite o numero e registre.",
            "digitar",
        )
    if not _is_valid_guide_number(code):
        detalhe = "O numero lido (%s) deve ter somente digitos (8 a 12)." % code
        if suggestion:
            detalhe += " Sugestao: %s." % suggestion
        return result(
            "numero_invalido",
            "warning",
            "Numero com letras ou tamanho errado",
            detalhe,
            "usar_sugestao" if suggestion else "digitar",
        )
    if guide is None:
        return result(
            "nao_registrada",
            "warning",
            "Falta registrar",
            "Numero %s lido. Clique em Registrar guia para consultar o Oracle." % code,
            "registrar",
        )

    oracle = (guide.oracle_status or "").strip()
    if oracle == "unavailable":
        return result(
            "oracle_indisponivel",
            "warning",
            "Oracle fora do ar",
            "Nao foi possivel consultar o Oracle agora. Tente novamente mais tarde.",
            "tentar_novamente",
        )
    if oracle == "disabled":
        return result(
            "oracle_desligado",
            "warning",
            "Oracle desligado",
            "A consulta ao Oracle esta desligada. Preencha os dados manualmente.",
            "corrigir_manual",
        )
    if oracle.startswith("error:"):
        return result(
            "oracle_erro",
            "warning",
            "Erro ao consultar Oracle",
            oracle[6:] or "Verifique o numero da guia.",
            "digitar",
        )
    nothing_filled = len([item for item in missing if item != "guia"]) >= 4
    if oracle == "not_found" or not missing or (not oracle and nothing_filled):
        return result(
            "nao_encontrada",
            "warning",
            "Guia nao encontrada no Oracle",
            "O numero %s nao existe no Oracle. Corrija o numero ou preencha manualmente."
            % guide.guia,
            "digitar",
        )
    return result(
        "dados_incompletos",
        "warning",
        "Faltam dados",
        "Faltam: %s." % ", ".join(missing_labels),
        "corrigir_manual",
    )
