"""Registro de atividades (CRUD e sessao) para auditoria.

Fuso padrao de negocio: America/Sao_Paulo (settings.TIME_ZONE).
created_at e gravado em UTC (USE_TZ=True); filtros e exibicao usam o fuso local.
Nao use lookups created_at__date no MySQL/MariaDB sem tabelas de CONVERT_TZ.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date

from core.models import ActivityLog

DETAIL_MAX = 2000


def audit_tz() -> ZoneInfo:
    return ZoneInfo(getattr(settings, "TIME_ZONE", "America/Sao_Paulo") or "America/Sao_Paulo")


def client_ip(request) -> str:
    if request is None:
        return ""
    forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    if forwarded:
        return forwarded[:64]
    return (request.META.get("REMOTE_ADDR") or "")[:64]


def parse_inclusive_day_bounds(
    data_inicial: str | None = None,
    data_final: str | None = None,
    data: str | None = None,
) -> tuple[datetime | None, datetime | None, list[tuple[str, str]]]:
    """Converte datas de calendario (YYYY-MM-DD) em intervalo aware inclusivo.

    Retorna (inicio_inclusive, fim_exclusivo, erros).
    Inicio = 00:00:00 do dia De; fim exclusivo = 00:00:00 do dia seguinte a Ate,
    ambos em America/Sao_Paulo (TIME_ZONE).
    """
    errors: list[tuple[str, str]] = []
    raw_start = (data_inicial or "").strip()
    raw_end = (data_final or "").strip()
    raw_day = (data or "").strip()

    start = parse_date(raw_start) if raw_start else None
    end = parse_date(raw_end) if raw_end else None
    day = parse_date(raw_day) if raw_day else None

    if raw_start and start is None:
        errors.append(("data_inicial", "Data invalida. Use AAAA-MM-DD."))
    if raw_end and end is None:
        errors.append(("data_final", "Data invalida. Use AAAA-MM-DD."))
    if raw_day and day is None:
        errors.append(("data", "Data invalida. Use AAAA-MM-DD."))

    if day is not None and start is None and end is None:
        start = end = day

    if start and end and end < start:
        errors.append(("data_final", "A data final nao pode ser anterior a inicial."))

    if errors:
        return None, None, errors

    tz = audit_tz()
    start_dt = None
    end_dt = None
    if start is not None:
        start_dt = timezone.make_aware(datetime.combine(start, time.min), tz)
    if end is not None:
        end_dt = timezone.make_aware(
            datetime.combine(end + timedelta(days=1), time.min), tz
        )
    return start_dt, end_dt, []


def filter_created_at_range(queryset, *, data_inicial="", data_final="", data=""):
    """Aplica intervalo inclusivo em created_at sem usar __date (MySQL CONVERT_TZ)."""
    start_dt, end_dt, errors = parse_inclusive_day_bounds(
        data_inicial=data_inicial,
        data_final=data_final,
        data=data,
    )
    if errors:
        return queryset, errors
    if start_dt is not None:
        queryset = queryset.filter(created_at__gte=start_dt)
    if end_dt is not None:
        queryset = queryset.filter(created_at__lt=end_dt)
    return queryset, []


def log_activity(
    actor,
    action: str,
    entity_type: str,
    *,
    entity_id: str | int | None = "",
    entity_label: str = "",
    detail: str = "",
) -> None:
    """Grava ActivityLog. Nunca propaga falha de gravacao."""
    try:
        ActivityLog.objects.create(
            actor=actor if getattr(actor, "is_authenticated", False) else None,
            action=action,
            entity_type=(entity_type or "registro")[:32],
            entity_id=str(entity_id or "")[:64],
            entity_label=(entity_label or "")[:255],
            detail=(detail or "")[:DETAIL_MAX],
        )
    except Exception:  # noqa: BLE001
        try:
            from core.app_logging import log_app_error

            log_app_error(
                source="auditoria",
                message="Falha ao gravar ActivityLog",
                level="warning",
                username=getattr(actor, "username", "") or "",
                detail="%s %s %s" % (action, entity_type, entity_id),
            )
        except Exception:  # noqa: BLE001
            pass


def log_session_event(request, action: str, username: str, *, actor=None, detail: str = "") -> None:
    """Registra login / login_fail / logout com IP."""
    ip = client_ip(request)
    parts = []
    if ip:
        parts.append("ip=%s" % ip)
    ua = ""
    if request is not None:
        ua = (request.META.get("HTTP_USER_AGENT") or "")[:120]
    if ua:
        parts.append("ua=%s" % ua)
    if detail:
        parts.append(detail)
    log_activity(
        actor,
        action,
        "sessao",
        entity_id=username or "",
        entity_label=(username or "")[:255],
        detail=" | ".join(parts),
    )


def label_for_instance(instance) -> str:
    if instance is None:
        return ""
    for attr in ("guia", "nome_do_lote", "caixa", "name", "username", "nome_original", "nome"):
        value = getattr(instance, attr, None)
        if value:
            return str(value)[:255]
    return str(instance)[:255]


def format_activity_line(row: ActivityLog) -> str:
    """Uma linha de texto para export .txt (horario em America/Sao_Paulo)."""
    when = ""
    if row.created_at:
        local = timezone.localtime(row.created_at, audit_tz())
        when = local.strftime("%Y-%m-%d %H:%M:%S %Z")
    actor = ""
    if row.actor_id and getattr(row, "actor", None) is not None:
        actor = row.actor.username
    elif row.entity_type == "sessao":
        actor = row.entity_label or row.entity_id
    bits = [when, row.action]
    if row.entity_type == "sessao":
        bits.append("usuario=%s" % (row.entity_label or row.entity_id or actor or "-"))
    else:
        bits.append("tipo=%s" % row.entity_type)
        bits.append("registro=%s" % (row.entity_label or row.entity_id or "-"))
        bits.append("por=%s" % (actor or "-"))
    bits.append("resultado=ok")
    if row.detail:
        bits.append(row.detail)
    return " | ".join(bits)


# Mapeia AccessLog (departamentos/vinculos) → ActivityLog na timeline unificada.
_ACCESS_TO_ACTIVITY = {
    "departamento.criado": (ActivityLog.Action.CREATE, "departamento"),
    "departamento.atualizado": (ActivityLog.Action.UPDATE, "departamento"),
    "departamento.arquivado": (ActivityLog.Action.UPDATE, "departamento"),
    "departamento.apagado": (ActivityLog.Action.DELETE, "departamento"),
    "vinculo.criado": (ActivityLog.Action.CREATE, "vinculo"),
    "vinculo.atualizado": (ActivityLog.Action.UPDATE, "vinculo"),
    "vinculo.removido": (ActivityLog.Action.DELETE, "vinculo"),
}


def mirror_access_to_activity(actor, action: str, detail: str = "") -> None:
    """Espelha log_access na ActivityLog (tela Auditoria)."""
    mapped = _ACCESS_TO_ACTIVITY.get(action)
    if not mapped:
        log_activity(
            actor,
            ActivityLog.Action.UPDATE,
            "acesso",
            entity_label=action[:255],
            detail=detail,
        )
        return
    act, entity_type = mapped
    label = (detail or action)[:255]
    log_activity(
        actor,
        act,
        entity_type,
        entity_label=label,
        detail="%s | %s" % (action, detail) if detail else action,
    )
