#!/usr/bin/env python3
"""RedGED Scan Agent - ponte entre o navegador e scanners da estacao (USB/TWAIN/WIA/SANE).

Roda em 127.0.0.1:8765 no PC do operador. O navegador (RedGED web) chama o agente,
recebe os PDFs digitalizados e os envia ao servidor por POST /api/documentos/.

Seguranca:
  * escuta somente em loopback;
  * CORS restrito a AGENT_ALLOWED_ORIGINS (tambem bloqueia Origin nao listada);
  * valida o cabecalho Host (defesa contra DNS rebinding);
  * responde ao preflight do Chrome Private Network Access;
  * exige token de pareamento (Authorization: Bearer ...) em /devices, /scan, /scan-batch, /warmup.

Sem dependencias externas alem das dos backends (Pillow, pypdfium2, zeroconf).
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hmac
import json
import logging
import os
import secrets
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backends_shim import load_registry  # noqa: E402
from printing import detect_printing, print_pdf, stable_device_id  # noqa: E402

VERSION = "1.5.0"
LOG = logging.getLogger("redged-agent")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
MAX_BODY = 64 * 1024
MAX_PRINT_BODY = 50 * 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}

_scan_lock = threading.Lock()

# A pagina consulta /devices e /printers a cada foco/visita; cada consulta
# dispara processos filhos (Get-Printer, NAPS2). Reaproveita o resultado por
# alguns segundos para nao reexecutar tudo a cada requisicao.
LIST_CACHE_TTL_SEC = 600.0
_list_cache: dict[str, tuple[float, Any]] = {}
_list_cache_lock = threading.Lock()
_list_load_locks: dict[str, threading.Lock] = {}
_list_refreshing: set[str] = set()


def _load_and_store(key: str, loader: Any) -> Any:
    with _list_cache_lock:
        load_lock = _list_load_locks.setdefault(key, threading.Lock())
    with load_lock:  # evita varreduras duplicadas da mesma lista em paralelo
        value = loader()
        with _list_cache_lock:
            _list_cache[key] = (time.monotonic(), value)
        return value


def _refresh_in_background(key: str, loader: Any) -> None:
    with _list_cache_lock:
        if key in _list_refreshing:
            return
        _list_refreshing.add(key)

    def run() -> None:
        try:
            _load_and_store(key, loader)
        except Exception:  # noqa: BLE001 - mantem o resultado antigo
            LOG.warning("Falha ao atualizar a lista '%s' em segundo plano", key, exc_info=True)
        finally:
            with _list_cache_lock:
                _list_refreshing.discard(key)

    threading.Thread(target=run, name="list-refresh-%s" % key, daemon=True).start()


def cached_listing(key: str, loader: Any, *, fresh: bool = False) -> Any:
    """Lista em cache; vencida (> TTL) e devolvida na hora e renovada em segundo plano.

    ``fresh`` ignora o cache e varre de novo (botao Atualizar scanner).
    """
    if not fresh:
        with _list_cache_lock:
            entry = _list_cache.get(key)
        if entry:
            if time.monotonic() - entry[0] >= LIST_CACHE_TTL_SEC:
                _refresh_in_background(key, loader)
            return entry[1]
    return _load_and_store(key, loader)


def _run_naps2_warmup() -> None:
    try:
        from core.scanner_backends.naps2 import naps2_warmup

        naps2_warmup()
    except Exception:  # noqa: BLE001
        LOG.warning("Warmup NAPS2 falhou", exc_info=True)


def prewarm_listings(registry: Any) -> None:
    """Varre scanners e impressoras ao iniciar o agente: a 1a consulta do navegador ja encontra tudo pronto."""

    def run() -> None:
        for key, loader in (
            ("scanners", lambda: registry.list_scanners(local_only=True)),
            ("printing", detect_printing),
        ):
            try:
                _load_and_store(key, loader)
            except Exception:  # noqa: BLE001
                LOG.warning("Pre-varredura '%s' falhou", key, exc_info=True)
        if sys.platform == "win32":
            _run_naps2_warmup()

    threading.Thread(target=run, name="prewarm", daemon=True).start()


# --------------------------------------------------------------------------- #
# Configuracao
# --------------------------------------------------------------------------- #


def _windows_programdata_config() -> Path:
    root = os.environ.get("PROGRAMDATA", r"C:\ProgramData").strip() or r"C:\ProgramData"
    return Path(root) / "RedGED" / ".redged-agent"


def _windows_user_config() -> Path:
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "RedGED" / ".redged-agent"
    return Path.home() / ".redged-agent"


def _read_install_scope_from_json(path: Path) -> str:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        scope = str(payload.get("scope") or "").strip().lower()
        if scope in ("machine", "user"):
            return scope
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return ""


def read_install_scope() -> str:
    """user | machine | '' (desconhecido)."""
    app_scope = app_dir() / "install-scope.json"
    if app_scope.is_file():
        scope = _read_install_scope_from_json(app_scope)
        if scope:
            return scope
    machine = _windows_programdata_config()
    if (machine / "machine.json").is_file():
        scope = _read_install_scope_from_json(machine / "machine.json")
        if scope:
            return scope
    if sys.platform == "win32":
        exe_path = str(app_dir()).lower()
        if "program files" in exe_path or "arquivos de programas" in exe_path:
            return "machine"
        if os.environ.get("LOCALAPPDATA", "").lower() in exe_path:
            return "user"
    return ""


def config_dir() -> Path:
    override = os.environ.get("AGENT_CONFIG_DIR", "").strip()
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        scope = read_install_scope()
        if scope == "machine":
            base = _windows_programdata_config()
        elif scope == "user":
            base = _windows_user_config()
        else:
            machine = _windows_programdata_config()
            if (machine / "agent.env").is_file() or (machine / "machine.json").is_file():
                base = machine
            elif is_frozen():
                base = _windows_user_config()
            else:
                base = Path.home() / ".redged-agent"
    else:
        base = Path.home() / ".redged-agent"
    base.mkdir(parents=True, exist_ok=True)
    return base


def is_frozen() -> bool:
    """True quando rodando como executavel PyInstaller."""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Pasta de instalacao (ao lado do .exe) ou pasta do script."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def hide_child_consoles() -> None:
    """Windows: o agente nao tem console, entao cada filho (powershell, ipconfig, NAPS2...)
    abriria uma janela preta. Forca CREATE_NO_WINDOW em todo subprocess.Popen."""
    if sys.platform != "win32":
        return
    import subprocess

    if getattr(subprocess.Popen, "_redged_no_window", False):
        return
    original = subprocess.Popen

    class _QuietPopen(original):  # type: ignore[misc, valid-type]
        _redged_no_window = True

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = _QuietPopen  # type: ignore[misc]


def setup_logging() -> None:
    """Log rotativo em <config>/agent.log (executavel sem console nao tem stderr)."""
    log_path = config_dir() / "agent.log"
    handler = RotatingFileHandler(log_path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.setLevel(logging.INFO)
    LOG.addHandler(handler)
    if sys.stdout is None or sys.stderr is None:
        sink = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        if sys.stdout is None:
            sys.stdout = sink
        if sys.stderr is None:
            sys.stderr = sink


def apply_default_naps2() -> None:
    """Usa o NAPS2 instalado junto com o agente (<app>/naps2) quando nao ha caminho explicito."""
    if os.environ.get("REDGED_NAPS2_CONSOLE", "").strip():
        return
    bundled = app_dir() / "naps2" / "NAPS2.Console.exe"
    if bundled.is_file():
        os.environ["REDGED_NAPS2_CONSOLE"] = str(bundled)


def load_env_file() -> None:
    """Le KEY=VALUE de <config>/agent.env (nao sobrescreve variaveis ja definidas)."""
    path = config_dir() / "agent.env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_or_create_token() -> str:
    env_token = os.environ.get("AGENT_TOKEN", "").strip()
    if env_token:
        return env_token
    path = config_dir() / "token.txt"
    if path.is_file():
        stored = path.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    token = secrets.token_urlsafe(24)
    path.write_text(token, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return token


def allowed_origins() -> set[str]:
    raw = os.environ.get("AGENT_ALLOWED_ORIGINS", DEFAULT_ORIGINS)
    return {item.strip().rstrip("/") for item in raw.split(",") if item.strip()}


def platform_details() -> dict[str, Any]:
    """SO e arquitetura (suporte / diagnostico em postos Windows legados)."""
    out: dict[str, Any] = {
        "python": sys.version.split()[0],
        "install_scope": read_install_scope() or "unknown",
        "config_dir": str(config_dir()),
    }
    try:
        import platform

        out["machine"] = platform.machine()
        if sys.platform == "win32":
            out["os_family"] = "windows"
            out["os_release"] = platform.release()
            out["os_version"] = platform.version()
            # platform.release() costuma ser "8", "10", "11" no Windows desktop.
            if platform.release() == "8" and "6.3" in platform.version():
                out["os_label"] = "Windows 8.1"
            elif platform.release() == "8":
                out["os_label"] = "Windows 8"
            else:
                out["os_label"] = "Windows %s" % platform.release()
        else:
            out["os_family"] = sys.platform
            out["os_release"] = platform.release()
            out["os_version"] = platform.version()
    except Exception:  # noqa: BLE001
        pass
    return out


def load_or_create_station() -> tuple[str, str]:
    path = config_dir() / "station.json"
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            station_id = str(payload.get("station_id") or "").strip()
            station_name = str(payload.get("station_name") or "").strip()
            if station_id:
                return station_id, station_name or station_id
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    import socket
    import uuid

    station_id = uuid.uuid4().hex
    station_name = (socket.gethostname() or "estacao").strip()
    path.write_text(
        json.dumps({"station_id": station_id, "station_name": station_name}, indent=2),
        encoding="utf-8",
    )
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return station_id, station_name


# --------------------------------------------------------------------------- #
# Servidor
# --------------------------------------------------------------------------- #


class AgentHandler(BaseHTTPRequestHandler):
    server_version = "RedGEDScanAgent/%s" % VERSION
    protocol_version = "HTTP/1.1"

    # preenchidos em make_server()
    token: str = ""
    origins: set[str] = set()
    registry: Any = None

    def log_message(self, fmt: str, *args: Any) -> None:  # silencia o log padrao
        if os.environ.get("AGENT_VERBOSE", "").strip() in ("1", "true"):
            LOG.info("[http] " + (fmt % args))

    # --- helpers ---------------------------------------------------------- #

    def _origin(self) -> str:
        return (self.headers.get("Origin") or "").strip().rstrip("/")

    def _cors_headers(self) -> dict[str, str]:
        origin = self._origin()
        headers: dict[str, str] = {"Vary": "Origin"}
        if origin and origin in self.origins:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "false"
            headers["Access-Control-Expose-Headers"] = "Content-Disposition"
            if self.headers.get("Access-Control-Request-Private-Network", "").lower() == "true":
                headers["Access-Control-Allow-Private-Network"] = "true"
        return headers

    def _send_json(self, status: int, payload: dict[str, Any], extra: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in {**self._cors_headers(), **(extra or {})}.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
        return hostname in LOCAL_HOSTS

    def _origin_ok(self) -> bool:
        origin = self._origin()
        return not origin or origin in self.origins

    def _token_ok(self) -> bool:
        provided = ""
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
        if not provided:
            provided = (self.headers.get("X-RedGED-Agent-Token") or "").strip()
        return bool(provided) and hmac.compare_digest(provided, self.token)

    def _guard(self, *, require_token: bool) -> bool:
        if not self._host_ok():
            self._send_json(403, {"detail": "Host nao permitido."})
            return False
        if not self._origin_ok():
            self._send_json(403, {"detail": "Origem nao permitida (AGENT_ALLOWED_ORIGINS)."})
            return False
        if require_token and not self._token_ok():
            self._send_json(401, {"detail": "Token do agente invalido ou ausente."})
            return False
        return True

    def _read_json(self, *, max_body: int = MAX_BODY) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > max_body:
            raise ValueError("Corpo da requisicao grande demais.")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("JSON invalido.") from error
        if not isinstance(data, dict):
            raise ValueError("JSON invalido.")
        return data

    # --- metodos ---------------------------------------------------------- #

    def do_OPTIONS(self) -> None:  # preflight CORS + Private Network Access
        if not self._host_ok() or not self._origin() or self._origin() not in self.origins:
            self._send_json(403, {"detail": "Origem nao permitida."})
            return
        headers = {
            **self._cors_headers(),
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type, X-RedGED-Agent-Token",
            "Access-Control-Max-Age": "600",
            "Content-Length": "0",
        }
        self.send_response(204)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._health()
        elif parsed.path == "/devices":
            self._devices(parse_qs(parsed.query))
        elif parsed.path == "/printers":
            self._printers(parse_qs(parsed.query))
        else:
            self._send_json(404, {"detail": "Rota nao encontrada."})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/pair":
            self._pair()
        elif path == "/scan":
            self._scan(batch=False)
        elif path == "/scan-batch":
            self._scan(batch=True)
        elif path == "/warmup":
            self._warmup()
        elif path == "/print":
            self._print_job()
        else:
            self._send_json(404, {"detail": "Rota nao encontrada."})

    # --- rotas ------------------------------------------------------------ #

    def _health(self) -> None:
        if not self._guard(require_token=False):
            return
        try:
            caps = self.registry.scanner_capabilities()
            backend = caps.get("backend", "")
            members = caps.get("members", [])
        except RuntimeError as error:
            backend, members = "", []
            caps = {"error": str(error)}
        naps2_found = bool(caps.get("naps2_console"))
        scanner_hint = ""
        if sys.platform == "win32":
            # No Windows, scanner USB local depende do NAPS2 (TWAIN/WIA).
            scanners_ready = naps2_found
            if not naps2_found:
                scanner_hint = (
                    "Instale o NAPS2 (NAPS2.Console.exe) neste PC para detectar scanners "
                    "USB/TWAIN/WIA. Impressoras locais ja funcionam sem o NAPS2."
                )
        else:
            scanners_ready = bool(members)
            if not scanners_ready:
                scanner_hint = (
                    "Instale sane-utils (scanimage) e sane-airscan; o usuario precisa estar "
                    "no grupo scanner. Impressoras locais usam CUPS (lpstat/lp)."
                )
        station_id, station_name = load_or_create_station()
        scanner_error = (caps.get("error", "") or "").strip() or scanner_hint
        self._send_json(
            200,
            {
                "status": "ok",
                "agent": "redged-scan-agent",
                "version": VERSION,
                "platform": sys.platform,
                "platform_details": platform_details(),
                "backend": backend,
                "members": members,
                "naps2_found": naps2_found,
                "scanners_ready": scanners_ready,
                "scanner_error": scanner_error,
                "scanner_hint": scanner_hint,
                "capabilities": ["scan", "print"],
                "station_id": station_id,
                "station_name": station_name,
                "pairing_required": True,
                "authorized": self._token_ok(),
            },
        )

    def _pair(self) -> None:
        if not self._host_ok():
            self._send_json(403, {"detail": "Host nao permitido."})
            return
        origin = self._origin()
        if not origin or origin not in self.origins:
            self._send_json(403, {"detail": "Origem nao permitida (AGENT_ALLOWED_ORIGINS)."})
            return
        station_id, station_name = load_or_create_station()
        self._send_json(
            200,
            {
                "token": self.token,
                "station_id": station_id,
                "station_name": station_name,
                "capabilities": ["scan", "print"],
            },
        )

    def _warmup(self) -> None:
        if not self._guard(require_token=True):
            return
        if sys.platform != "win32":
            self._send_json(200, {"status": "skipped", "detail": "Warmup so aplica ao NAPS2 (Windows)."})
            return
        try:
            from core.scanner_backends.naps2 import naps2_warmup

            self._send_json(200, naps2_warmup())
        except Exception as error:  # noqa: BLE001
            self._send_json(503, {"detail": str(error)})

    def _devices(self, query: dict[str, list[str]]) -> None:
        if not self._guard(require_token=True):
            return
        if bool(query.get("warm")) and sys.platform == "win32":
            threading.Thread(target=_run_naps2_warmup, name="naps2-warmup", daemon=True).start()
        fresh = bool(query.get("fresh"))
        try:
            result = cached_listing(
                "scanners",
                lambda: self.registry.list_scanners(local_only=True),
                fresh=fresh,
            )
        except RuntimeError as error:
            self._send_json(503, {"detail": str(error)})
            return
        devices = []
        warnings = list(result.warnings or [])
        for item in result.devices:
            if item.get("source") == "network":
                continue
            if (item.get("driver") or item.get("interface") or "").lower() == "escl":
                continue
            device = dict(item)
            device["location"] = "workstation"
            device["source"] = "local"
            device["kind"] = "scanner"
            driver = str(device.get("driver") or device.get("interface") or "")
            label = str(device.get("description") or device.get("device") or "")
            device["device_id"] = stable_device_id("scanner", label, driver)
            device["label"] = label
            device["connection"] = str(device.get("connection") or "local")
            devices.append(device)
        if not devices and not warnings:
            if sys.platform == "win32":
                warnings.append(
                    "Nenhum scanner local encontrado. Instale o NAPS2 e o driver TWAIN/WIA do fabricante."
                )
            else:
                warnings.append(
                    "Nenhum scanner local encontrado. Confira scanimage -L e o grupo scanner."
                )
        self._send_json(
            200,
            {
                "devices": devices,
                "device_count": len(devices),
                "warnings": warnings,
                "discovery": result.discovery,
                "discovery_summary": result.discovery_summary,
            },
        )

    def _printers(self, query: dict[str, list[str]] | None = None) -> None:
        if not self._guard(require_token=True):
            return
        fresh = bool((query or {}).get("fresh"))
        try:
            detected = cached_listing("printing", detect_printing, fresh=fresh)
        except OSError as error:
            self._send_json(503, {"detail": str(error)})
            return
        printers = detected["printers"]
        self._send_json(
            200,
            {
                "printers": printers,
                "printer_count": detected.get("printer_count", len(printers)),
                "physical_count": detected.get(
                    "physical_count",
                    len([p for p in printers if not p.get("virtual")]),
                ),
                "default_printer": detected["default_printer"],
                "hardware": detected["hardware"],
                "warnings": detected["warnings"],
                "platform": detected["platform"],
            },
        )

    def _print_job(self) -> None:
        if not self._guard(require_token=True):
            return
        try:
            data = self._read_json(max_body=MAX_PRINT_BODY)
        except ValueError as error:
            self._send_json(400, {"detail": str(error)})
            return
        printer = str(data.get("printer") or "").strip()
        if not printer or len(printer) > 512:
            self._send_json(400, {"detail": "Informe a impressora (printer)."})
            return
        raw_b64 = str(data.get("content_base64") or "").strip()
        if not raw_b64:
            self._send_json(400, {"detail": "Informe o PDF em content_base64."})
            return
        try:
            pdf_bytes = base64.b64decode(raw_b64, validate=True)
        except (ValueError, binascii.Error):
            self._send_json(400, {"detail": "content_base64 invalido."})
            return
        try:
            copies = int(data.get("copies") or 1)
        except (TypeError, ValueError):
            copies = 1
        try:
            print_pdf(printer, pdf_bytes, copies=copies)
        except ValueError as error:
            self._send_json(400, {"detail": str(error)})
            return
        except RuntimeError as error:
            self._send_json(503, {"detail": str(error)})
            return
        self._send_json(200, {"status": "ok", "printer": printer, "copies": max(1, copies)})

    def _scan(self, *, batch: bool) -> None:
        if not self._guard(require_token=True):
            return
        try:
            data = self._read_json()
        except ValueError as error:
            self._send_json(400, {"detail": str(error)})
            return
        device = str(data.get("device") or "").strip()
        if not device or len(device) > 512:
            self._send_json(400, {"detail": "Informe o scanner (device)."})
            return
        try:
            dpi = int(data.get("dpi") or 200)
        except (TypeError, ValueError):
            dpi = 200
        source = str(data.get("source") or "feeder").strip().lower()

        if not _scan_lock.acquire(blocking=False):
            self._send_json(409, {"detail": "Outra digitalizacao esta em andamento neste agente."})
            return
        try:
            with tempfile.TemporaryDirectory(prefix="redged-agent-") as directory:
                if batch:
                    paths = self.registry.scan_batch_split_pdf(
                        device, directory, source=source, dpi=dpi
                    )
                    pages = [_encode_pdf(Path(path)) for path in paths]
                    payload = {"count": len(pages), "pages": pages}
                else:
                    output = Path(directory) / "digitalizacao.pdf"
                    self.registry.scan_pdf(device, str(output))
                    payload = {"count": 1, "pages": [_encode_pdf(output)]}
        except ValueError as error:
            self._send_json(400, {"detail": str(error)})
            return
        except (RuntimeError, OSError) as error:
            self._send_json(503, {"detail": str(error)})
            return
        finally:
            _scan_lock.release()
        self._send_json(200, payload)


def _encode_pdf(path: Path) -> dict[str, str]:
    return {
        "filename": path.name,
        "content_type": "application/pdf",
        "content_base64": base64.b64encode(path.read_bytes()).decode("ascii"),
    }


def make_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    token: str | None = None,
    origins: set[str] | None = None,
    registry: Any = None,
) -> ThreadingHTTPServer:
    handler = type(
        "BoundAgentHandler",
        (AgentHandler,),
        {
            "token": token if token is not None else load_or_create_token(),
            "origins": origins if origins is not None else allowed_origins(),
            "registry": registry if registry is not None else load_registry(),
        },
    )
    return _AgentServer((host, port), handler)


class _AgentServer(ThreadingHTTPServer):
    # No Windows SO_REUSEADDR permite dois processos na mesma porta: desligado para
    # garantir instancia unica (a 2a instancia falha com "address in use" e sai).
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RedGED Scan Agent")
    parser.add_argument("--host", default=os.environ.get("AGENT_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AGENT_PORT", DEFAULT_PORT)))
    parser.add_argument("--show-token", action="store_true", help="Mostra o token de pareamento e sai.")
    load_env_file()
    args = parser.parse_args(argv)
    setup_logging()
    hide_child_consoles()
    apply_default_naps2()

    token = load_or_create_token()
    if args.show_token:
        print(token)
        return 0
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("Aviso: o agente deve escutar apenas em loopback.", file=sys.stderr)
    LOG.info(
        "Iniciando RedGED Scan Agent %s (frozen=%s, app=%s, config=%s)",
        VERSION,
        is_frozen(),
        app_dir(),
        config_dir(),
    )
    try:
        server = make_server(args.host, args.port, token=token)
    except OSError as error:
        # Porta em uso: ja existe um agente rodando neste PC (logon duplicado).
        LOG.warning("Nao foi possivel abrir %s:%s (%s); encerrando.", args.host, args.port, error)
        return 0
    except Exception as error:  # noqa: BLE001 - registra a causa real (antes escondida pelo pythonw)
        LOG.error("FALHA_INICIO: %s: %s", type(error).__name__, error)
        LOG.exception("Falha ao iniciar o agente")
        return 1
    print("RedGED Scan Agent %s em http://%s:%s" % (VERSION, args.host, args.port))
    prewarm_listings(server.RequestHandlerClass.registry)
    print("Token de pareamento (cole no RedGED): %s" % token)
    print("Origens permitidas: %s" % ", ".join(sorted(server.RequestHandlerClass.origins)))
    LOG.info(
        "Escutando em http://%s:%s | origens: %s",
        args.host,
        args.port,
        ", ".join(sorted(server.RequestHandlerClass.origins)),
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
