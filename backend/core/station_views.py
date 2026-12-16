"""Dispositivos locais por estacao (scanner/impressora) e pacote de instalacao do agente."""

from __future__ import annotations

import hashlib
import io
import os
import re
import tempfile
import time
import zipfile
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.http import FileResponse, StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .models import StationDevice
from .permissions import GEDGroupPermission
from .serializers import StationDeviceSerializer


def _clean_origin_param(value: str) -> str | None:
    """Origem enviada pelo navegador (window.location.origin): so esquema://host[:porta]."""
    from urllib.parse import urlsplit

    raw = (value or "").strip().rstrip("/")
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        port = parts.port  # valida a porta
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    if parts.path or parts.query or parts.fragment or parts.username or parts.password:
        return None
    host = parts.hostname
    if ":" in host:
        host = "[%s]" % host
    return "%s://%s%s" % (parts.scheme, host, (":%d" % port) if port else "")


def _request_origin(request) -> str:
    origin = (request.headers.get("Origin") or "").strip().rstrip("/")
    if origin:
        return origin
    forwarded = (request.headers.get("X-Forwarded-Proto") or "").strip()
    scheme = forwarded or ("https" if request.is_secure() else "http")
    host = (request.headers.get("X-Forwarded-Host") or request.get_host() or "").strip()
    if host:
        return "%s://%s" % (scheme, host.rstrip("/"))
    return ""


def _agent_root() -> Path:
    return Path(settings.BASE_DIR).parent / "agent"


_AGENT_PACKAGE_FILES = (
    "redged_scan_agent.py",
    "backends_shim.py",
    "printing.py",
    "requirements.txt",
    "install-windows.ps1",
    "redged-scan-agent.service",
)


def _personalized_linux_install_script(root: Path, origins: str) -> str:
    script = (root / "install-linux.sh").read_text(encoding="utf-8")
    return script.replace('ORIGINS="http://localhost:5173"', 'ORIGINS="%s"' % origins)


def _populate_agent_zip(archive: zipfile.ZipFile, root: Path, origins: str) -> None:
    for rel in _AGENT_PACKAGE_FILES:
        path = root / rel
        if path.is_file():
            archive.write(path, arcname="redged-agent/%s" % rel)
    archive.writestr(
        "redged-agent/install-linux.sh",
        _personalized_linux_install_script(root, origins),
    )
    backend_src = root.parent / "backend" / "core" / "scanner_backends"
    if backend_src.is_dir():
        for file_path in backend_src.rglob("*"):
            if file_path.is_file() and "__pycache__" not in file_path.parts:
                archive.write(
                    file_path,
                    arcname="redged-agent/vendor/core/scanner_backends/%s"
                    % file_path.relative_to(backend_src).as_posix(),
                )


def _build_agent_install_zip(root: Path, origins: str, platform: str) -> io.BytesIO:
    buffer = io.BytesIO()
    safe_origins = origins.replace("%", "%%")
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        _populate_agent_zip(archive, root, origins)
        if platform == "windows":
            cmd = (
                "@echo off\r\n"
                "cd /d \"%%~dp0\"\r\n"
                "powershell -NoProfile -ExecutionPolicy Bypass -File "
                "install-windows.ps1 -Origins \"%s\"\r\n"
                "pause\r\n"
            ) % safe_origins
            archive.writestr("redged-agent/Instalar-RedGED-Agente.cmd", cmd)
        elif platform == "linux":
            shell_origins = origins.replace("\\", "\\\\").replace('"', '\\"')
            wrapper = (
                "#!/usr/bin/env bash\n"
                'cd "$(dirname "$0")"\n'
                "chmod +x install-linux.sh\n"
                'exec ./install-linux.sh --origins "%s"\n'
            ) % shell_origins
            archive.writestr("redged-agent/Instalar-RedGED-Agente.sh", wrapper)
    buffer.seek(0)
    return buffer


WINDOWS_SETUP_NAME = "RedGED-Agent-Setup.exe"
_WINDOWS_ZIP_CACHE_TTL_SEC = 24 * 3600


def _windows_setup_exe(root: Path) -> Path | None:
    """Instalador .exe autocontido (gerado por agent/build/build-agent-windows.ps1)."""
    candidate = root / "installer" / WINDOWS_SETUP_NAME
    return candidate if candidate.is_file() else None


LINUX_SETUP_NAME = "Instalar-RedGED-Agente.sh"
_LINUX_ORIGINS_PLACEHOLDER = b"@@REDGED_ORIGINS@@"
_LINUX_HEADER_SCAN_BYTES = 64 * 1024
_SAFE_ORIGINS_RE = re.compile(r"^[A-Za-z0-9:/.\-_\[\],]+$")


def _linux_setup_script(root: Path) -> Path | None:
    """Instalador Linux de um arquivo (gerado por agent/build/build-agent-linux.sh)."""
    candidate = root / "installer" / LINUX_SETUP_NAME
    return candidate if candidate.is_file() else None


def _linux_script_response(script: Path, origins: str):
    """Serve o script gravando a origem no cabecalho; o payload binario segue intacto."""
    size = script.stat().st_size
    with script.open("rb") as handle:
        head = handle.read(_LINUX_HEADER_SCAN_BYTES)
    patched_head = head.replace(_LINUX_ORIGINS_PLACEHOLDER, origins.encode("ascii"), 1)
    length = size - len(head) + len(patched_head)

    def stream():
        with script.open("rb") as handle:
            handle.seek(len(head))
            yield patched_head
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                yield chunk

    response = StreamingHttpResponse(stream(), content_type="application/x-sh")
    response["Content-Length"] = str(length)
    response["Content-Disposition"] = 'attachment; filename="%s"' % LINUX_SETUP_NAME
    return response


def _windows_setup_readme(origins: str) -> str:
    return (
        "RedGED - Agente de posto (Windows)\r\n"
        "\r\n"
        "1. Extraia TODO o conteudo deste .zip (nao execute de dentro do zip).\r\n"
        "2. De duplo clique em RedGED-Agent-Setup.exe (nao precisa de administrador,\r\n"
        "   Python ou internet). Mantenha origins.txt na mesma pasta.\r\n"
        "3. No Chrome/Edge: permita Acesso a rede local para o endereco do RedGED.\r\n"
        "4. Abra o RedGED neste computador e pressione Ctrl+F5.\r\n"
        "\r\n"
        "Windows 8.1 / postos legados:\r\n"
        "  - Aplique as atualizacoes do Windows (Universal CRT / KB2999226).\r\n"
        "  - Instale VC++ 2015-2022 Redistributable (x64).\r\n"
        "  - Se o SmartScreen bloquear, use Mais informacoes -> Executar mesmo assim\r\n"
        "    ou peca ao TI uma excecao em %%LOCALAPPDATA%%\\RedGEDAgent.\r\n"
        "\r\n"
        "Origens permitidas (origins.txt): %s\r\n"
        "\r\n"
        "Falha apos instalar: %%USERPROFILE%%\\.redged-agent\\agent.log\r\n"
    ) % origins


def _windows_setup_zip_path(setup_exe: Path, origins: str) -> Path:
    """Zip do Setup.exe + origins.txt (em cache: o .exe tem >50 MB e nao deve ir para a memoria)."""
    stat = setup_exe.stat()
    key = hashlib.sha1(
        ("%s|%s|%s" % (stat.st_mtime_ns, stat.st_size, origins)).encode("utf-8")
    ).hexdigest()[:16]
    cache_dir = Path(tempfile.gettempdir()) / "redged-agent-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / ("redged-agent-windows-%s.zip" % key)
    if target.is_file():
        return target

    now = time.time()
    for stale in cache_dir.glob("redged-agent-windows-*.zip"):
        try:
            if now - stale.stat().st_mtime > _WINDOWS_ZIP_CACHE_TTL_SEC:
                stale.unlink()
        except OSError:
            pass

    partial = cache_dir / ("%s.%s.part" % (target.name, os.getpid()))
    try:
        # ZIP_STORED: o .exe ja e comprimido (LZMA); evita CPU/tempo a cada download.
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as archive:
            archive.write(setup_exe, arcname="redged-agent/%s" % WINDOWS_SETUP_NAME)
            archive.writestr("redged-agent/origins.txt", origins.replace(",", "\r\n") + "\r\n")
            archive.writestr("redged-agent/LEIA-ME.txt", _windows_setup_readme(origins))
        os.replace(partial, target)
    finally:
        if partial.exists():
            partial.unlink()
    return target


def _merge_origins(*parts: str) -> str:
    seen: dict[str, None] = {}
    for part in parts:
        for item in (part or "").split(","):
            value = item.strip().rstrip("/")
            if value:
                seen[value] = None
    dev = "http://localhost:5173,http://127.0.0.1:5173"
    for item in dev.split(","):
        seen[item.strip()] = None
    return ",".join(seen.keys())


@api_view(["GET", "POST"])
@permission_classes([GEDGroupPermission])
def station_devices(request):
    if request.method == "GET":
        station_id = (request.query_params.get("station_id") or "").strip()
        queryset = StationDevice.objects.filter(user=request.user)
        if station_id:
            queryset = queryset.filter(station_id=station_id)
        queryset = queryset.order_by("kind", "-is_default", "label")
        return Response(StationDeviceSerializer(queryset, many=True).data)

    serializer = StationDeviceSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    station_id = data["station_id"]
    kind = data["kind"]
    device_id = data["device_id"]

    with transaction.atomic():
        if data.get("is_default"):
            StationDevice.objects.filter(
                user=request.user, station_id=station_id, kind=kind
            ).update(is_default=False)
        obj, _created = StationDevice.objects.update_or_create(
            user=request.user,
            station_id=station_id,
            kind=kind,
            device_id=device_id,
            defaults={
                "station_name": data.get("station_name", ""),
                "label": data.get("label", ""),
                "driver": data.get("driver", ""),
                "connection": data.get("connection", ""),
                "agent_device": data.get("agent_device", ""),
                "is_default": bool(data.get("is_default")),
                "dismissed": bool(data.get("dismissed")),
                "last_seen": timezone.now(),
            },
        )
    return Response(StationDeviceSerializer(obj).data, status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@permission_classes([GEDGroupPermission])
def station_device_detail(request, pk: int):
    obj = StationDevice.objects.filter(pk=pk, user=request.user).first()
    if not obj:
        return Response({"detail": "Dispositivo nao encontrado."}, status=404)
    if request.method == "DELETE":
        obj.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    serializer = StationDeviceSerializer(obj, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    with transaction.atomic():
        if data.get("is_default"):
            StationDevice.objects.filter(
                user=request.user, station_id=obj.station_id, kind=obj.kind
            ).exclude(pk=obj.pk).update(is_default=False)
        for key, value in data.items():
            setattr(obj, key, value)
        obj.last_seen = timezone.now()
        obj.save()
    return Response(StationDeviceSerializer(obj).data)


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def station_agent_config(request):
    return Response(scanner_agent_info(request))


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def agent_installer(request):
    platform = (request.query_params.get("platform") or "").strip().lower()
    explicit = _clean_origin_param(request.query_params.get("origin") or "")
    if explicit is None:
        return Response(
            {"detail": "Parametro origin invalido (use http(s)://host[:porta])."},
            status=400,
        )
    origin = explicit or _request_origin(request)
    if not origin:
        return Response(
            {"detail": "Nao foi possivel determinar a origem do RedGED."},
            status=400,
        )
    origins = _merge_origins(origin, os.environ.get("REDGED_AGENT_EXTRA_ORIGINS", ""))
    root = _agent_root()
    if platform not in ("windows", "linux"):
        return Response(
            {"detail": "Informe platform=windows ou platform=linux."},
            status=400,
        )

    if platform == "linux":
        # A origem entra em um script de shell: aceita apenas caracteres de URL/lista.
        if not _SAFE_ORIGINS_RE.match(origins):
            return Response({"detail": "Origem invalida para o instalador."}, status=400)
        linux_script = _linux_setup_script(root)
        if linux_script is not None:
            return _linux_script_response(linux_script, origins)

    if platform == "windows":
        setup_exe = _windows_setup_exe(root)
        if setup_exe is not None:
            zip_path = _windows_setup_zip_path(setup_exe, origins)
            return FileResponse(
                zip_path.open("rb"),
                as_attachment=True,
                filename="redged-agent-windows.zip",
                content_type="application/zip",
            )

    # Pacote legado (.cmd + PowerShell) e Linux: dependem dos scripts do agente.
    if not (root / "redged_scan_agent.py").is_file():
        return Response({"detail": "Pacote do agente indisponivel no servidor."}, status=503)

    buffer = _build_agent_install_zip(root, origins, platform)
    filename = (
        "redged-agent-linux.zip"
        if platform == "linux"
        else "redged-agent-windows.zip"
    )
    return FileResponse(
        buffer,
        as_attachment=True,
        filename=filename,
        content_type="application/zip",
    )


def scanner_agent_info(request=None) -> dict:
    """Dados do agente local repassados ao frontend."""
    origin = _request_origin(request) if request is not None else ""
    install_linux = "/api/estacao/agente/instalador/?platform=linux"
    install_windows = "/api/estacao/agente/instalador/?platform=windows"
    legacy = os.environ.get("REDGED_AGENT_DOWNLOAD_URL", "").strip()
    enabled = os.environ.get("REDGED_AGENT_ENABLED", "0").strip().lower() not in (
        "0",
        "false",
        "no",
    )
    install_windows_setup = _windows_setup_exe(_agent_root()) is not None
    warnings: list[str] = []
    if enabled and not install_windows_setup:
        warnings.append(
            "Servidor sem RedGED-Agent-Setup.exe: o download Windows usa o pacote "
            "legado (Instalar-RedGED-Agente.cmd) e exige Python 3.10+ no posto — "
            "inadequado para Windows 8.1. Gere o instalador com "
            "agent/build/build-agent-windows.ps1 e republicue o deploy."
        )
    return {
        "url": os.environ.get("REDGED_AGENT_URL", "http://127.0.0.1:8765").strip()
        or "http://127.0.0.1:8765",
        "download_url": legacy or install_windows,
        "install_windows_url": install_windows,
        "install_windows_setup": install_windows_setup,
        "install_linux_url": install_linux,
        "install_linux_script": _linux_setup_script(_agent_root()) is not None,
        "server_origin": origin,
        "enabled": enabled,
        "warnings": warnings,
    }
