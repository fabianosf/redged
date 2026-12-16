"""Leitura dos PDFs legados do ged-openrio no OpenStack Swift (somente GET).

Ponte temporaria enquanto os PDFs antigos nao forem migrados para o Wasabi.
Desligada por padrao: ative com REDGED_SWIFT_ENABLED=1. Nada aqui grava ou
apaga no Swift.
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import quote, urlencode

# Nomes gravados pelo ged-openrio: guia-195-sVVM6.pdf (sem pastas).
_SAFE_OBJECT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
MAX_OBJECT_BYTES = 50 * 1024 * 1024


class SwiftUnavailable(RuntimeError):
    pass


class SwiftObjectNotFound(LookupError):
    pass


@dataclass(frozen=True)
class SwiftSettings:
    auth_url: str
    user: str
    key: str
    storage_url: str
    container: str
    timeout: int


def _env_bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def get_swift_settings() -> SwiftSettings | None:
    if not _env_bool("REDGED_SWIFT_ENABLED"):
        return None
    try:
        timeout = int(os.environ.get("REDGED_SWIFT_TIMEOUT", "30") or "30")
    except ValueError:
        timeout = 30
    settings = SwiftSettings(
        auth_url=os.environ.get("REDGED_SWIFT_AUTH_URL", "").strip(),
        user=os.environ.get("REDGED_SWIFT_USER", "").strip(),
        key=os.environ.get("REDGED_SWIFT_KEY", "").strip(),
        storage_url=os.environ.get("REDGED_SWIFT_STORAGE_URL", "").strip().rstrip("/"),
        container=os.environ.get("REDGED_SWIFT_CONTAINER", "redentor").strip() or "redentor",
        timeout=max(5, min(timeout, 120)),
    )
    has_login = all([settings.auth_url, settings.user, settings.key])
    if not has_login and not settings.storage_url:
        raise SwiftUnavailable(
            "Swift habilitado, mas faltam REDGED_SWIFT_AUTH_URL/USER/KEY "
            "(ou REDGED_SWIFT_STORAGE_URL para leitura publica)."
        )
    return settings


def is_swift_enabled() -> bool:
    try:
        return get_swift_settings() is not None
    except SwiftUnavailable:
        return False


def is_legacy_object_name(arquivo: str) -> bool:
    """True para nomes do ged-openrio (sem pastas), que vivem no Swift."""
    name = (arquivo or "").strip()
    return bool(_SAFE_OBJECT_NAME.match(name)) and ".." not in name


_token_lock = threading.Lock()
_token_cache: dict[str, str] = {}


def _authenticate(settings: SwiftSettings) -> tuple[str, str]:
    request = urllib.request.Request(
        settings.auth_url,
        headers={"X-Auth-User": settings.user, "X-Auth-Key": settings.key},
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.timeout) as response:
            storage_url = response.headers.get("X-Storage-Url", "").rstrip("/")
            token = response.headers.get("X-Auth-Token", "")
    except urllib.error.HTTPError as error:
        raise SwiftUnavailable("Swift recusou o login (HTTP %s)." % error.code) from error
    except (urllib.error.URLError, OSError) as error:
        raise SwiftUnavailable("Swift indisponivel: %s" % getattr(error, "reason", error)) from error
    if not token:
        raise SwiftUnavailable("Swift nao devolveu token de acesso.")
    return settings.storage_url or storage_url, token


def _session(settings: SwiftSettings, refresh: bool = False) -> tuple[str, str]:
    if not settings.auth_url:
        return settings.storage_url, ""
    with _token_lock:
        if refresh or not _token_cache.get("token"):
            storage_url, token = _authenticate(settings)
            _token_cache.update(storage_url=storage_url, token=token)
        return _token_cache["storage_url"], _token_cache["token"]


def fetch_object(name: str, settings: SwiftSettings | None = None) -> bytes:
    """Baixa um PDF legado do container configurado."""
    settings = settings or get_swift_settings()
    if settings is None:
        raise SwiftUnavailable("Leitura do Swift desativada (REDGED_SWIFT_ENABLED=0).")
    if not is_legacy_object_name(name):
        raise SwiftObjectNotFound("Nome de arquivo invalido para o Swift.")

    for attempt in (0, 1):
        storage_url, token = _session(settings, refresh=attempt == 1)
        url = "%s/%s/%s" % (storage_url, quote(settings.container), quote(name))
        headers = {"X-Auth-Token": token} if token else {}
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=settings.timeout
            ) as response:
                data = response.read(MAX_OBJECT_BYTES + 1)
        except urllib.error.HTTPError as error:
            if error.code == 401 and token and attempt == 0:
                continue
            if error.code == 404:
                raise SwiftObjectNotFound("Arquivo %s nao existe no Swift." % name) from error
            raise SwiftUnavailable("Swift respondeu HTTP %s." % error.code) from error
        except (urllib.error.URLError, OSError) as error:
            raise SwiftUnavailable("Swift indisponivel: %s" % getattr(error, "reason", error)) from error
        if len(data) > MAX_OBJECT_BYTES:
            raise SwiftUnavailable("Arquivo %s maior que o limite de 50 MB." % name)
        return data
    raise SwiftUnavailable("Swift recusou o token de acesso.")


LIST_PAGE_SIZE = 10000


def _list_page(settings: SwiftSettings, marker: str) -> list[dict]:
    query = {"format": "json", "limit": str(LIST_PAGE_SIZE)}
    if marker:
        query["marker"] = marker
    for attempt in (0, 1):
        storage_url, token = _session(settings, refresh=attempt == 1)
        url = "%s/%s?%s" % (storage_url, quote(settings.container), urlencode(query))
        headers = {"X-Auth-Token": token} if token else {}
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=settings.timeout
            ) as response:
                if response.status == 204:
                    return []
                body = response.read()
        except urllib.error.HTTPError as error:
            if error.code == 401 and token and attempt == 0:
                continue
            raise SwiftUnavailable("Swift respondeu HTTP %s ao listar." % error.code) from error
        except (urllib.error.URLError, OSError) as error:
            raise SwiftUnavailable("Swift indisponivel: %s" % getattr(error, "reason", error)) from error
        if not body:
            return []
        return json.loads(body.decode("utf-8"))
    raise SwiftUnavailable("Swift recusou o token de acesso.")


def list_objects(settings: SwiftSettings | None = None):
    """Gera {"name", "bytes"} de todos os objetos do container (somente leitura)."""
    settings = settings or get_swift_settings()
    if settings is None:
        raise SwiftUnavailable("Leitura do Swift desativada (REDGED_SWIFT_ENABLED=0).")
    marker = ""
    while True:
        page = _list_page(settings, marker)
        if not page:
            return
        for row in page:
            name = row.get("name") or ""
            if name:
                yield {"name": name, "bytes": row.get("bytes")}
        if len(page) < LIST_PAGE_SIZE:
            return
        marker = page[-1].get("name") or ""
        if not marker:
            return


def swift_status_for_api() -> dict:
    try:
        settings = get_swift_settings()
    except SwiftUnavailable as error:
        return {"enabled": True, "configured": False, "detail": str(error)}
    if settings is None:
        return {"enabled": False, "configured": False}
    return {"enabled": True, "configured": True, "container": settings.container}
