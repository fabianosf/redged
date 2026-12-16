"""Gravacao de erros/avisos do aplicativo para a tela de Logs (admin)."""

from __future__ import annotations

import logging
import traceback

logger = logging.getLogger("redged.app")

DETAIL_MAX = 4000
MESSAGE_MAX = 512


def _truncate(value: str, limit: int) -> str:
    text = (value or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _scrub_secrets(text: str) -> str:
    """Evita gravar senhas/tokens obvios no detalhe (padroes key=value / JSON)."""
    if not text:
        return ""
    import re

    scrubbed = re.sub(
        r'(?i)(password|senha|ldap_password|bind_password|secret|token)\s*([:=])\s*([^\s,;\'"]+|"[^"]*"|\'[^\']*\')',
        r"\1\2***",
        text,
    )
    return scrubbed


def log_app_error(
    *,
    source: str,
    message: str,
    level: str = "error",
    username: str = "",
    path: str = "",
    status_code: int | None = None,
    detail: str = "",
    exc: BaseException | None = None,
) -> None:
    """Persiste um registro em AppErrorLog. Nunca propaga falha de gravacao."""
    try:
        from core.models import AppErrorLog

        detail_text = detail or ""
        if exc is not None:
            detail_text = (
                "%s\n%s" % (detail_text, "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
            ).strip()
        detail_text = _scrub_secrets(_truncate(detail_text, DETAIL_MAX))
        level_value = level if level in {"error", "warning", "info"} else "error"
        AppErrorLog.objects.create(
            level=level_value,
            source=(source or "app")[:64],
            message=_truncate(message, MESSAGE_MAX) or "Erro sem mensagem",
            username=(username or "")[:150],
            path=(path or "")[:512],
            status_code=status_code,
            detail=detail_text,
        )
        log_fn = logger.warning if level_value == "warning" else logger.info if level_value == "info" else logger.error
        log_fn("%s | %s | user=%s | %s", source, message, username or "-", detail_text[:200])
    except Exception:  # noqa: BLE001 — logging never breaks the request
        logger.exception("Falha ao gravar AppErrorLog")
