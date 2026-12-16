"""Confere se um scanner local esta realmente conectado (Windows).

O driver TWAIN e um "data source" registrado no sistema: o NAPS2 lista o
driver mesmo com o equipamento desligado ou sem cabo USB. Ja o WIA e o
Plug and Play do Windows so enumeram hardware presente. Este modulo cruza as
duas visoes para esconder drivers TWAIN sem equipamento correspondente.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from typing import Any, Iterable

from core.subprocess_win import subprocess_run_kwargs

from .base import ScannerDevice, discovery_entry

PNP_PROBE_TIMEOUT_SEC = 20

# Camera/webcam tambem entra na classe PnP "Image"; nao conta como scanner.
_CAMERA_HINT = re.compile(r"camera|webcam|\bcam\b|video|\birv?\b", re.IGNORECASE)
# Palavras que nao ajudam a identificar o modelo.
_GENERIC_TOKENS = frozenset(
    {"twain", "wia", "scanner", "scan", "usb", "driver", "device", "image", "imaging"}
)

_PNP_COMMAND = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$items=@(Get-CimInstance Win32_PnPEntity -Filter \"PNPClass='Image'\" | "
    "Where-Object { $_.Present -eq $true -or $_.Status -eq 'OK' } | "
    "Select-Object Name,Status,PNPDeviceID);"
    "ConvertTo-Json -Compress -InputObject $items"
)


def presence_check_supported() -> bool:
    return sys.platform == "win32"


def _run_pnp_probe() -> str:
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            _PNP_COMMAND,
        ],
        capture_output=True,
        text=True,
        timeout=PNP_PROBE_TIMEOUT_SEC,
        check=False,
        **subprocess_run_kwargs(),
    )
    if result.returncode != 0 and not (result.stdout or "").strip():
        raise RuntimeError((result.stderr or "PowerShell retornou %s" % result.returncode).strip())
    return result.stdout or ""


def parse_pnp_output(raw: str) -> list[dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    items: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("Name") or "").strip()
        if not name:
            continue
        items.append(
            {
                "name": name,
                "status": str(entry.get("Status") or "").strip(),
                "pnp_id": str(entry.get("PNPDeviceID") or "").strip(),
            }
        )
    return items


def list_present_imaging_devices() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Dispositivos de imagem (scanner/camera) presentes agora no Windows."""
    started = time.monotonic()
    try:
        raw = _run_pnp_probe()
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as error:
        return [], discovery_entry(
            "pnp_presence",
            count=0,
            duration_ms=int((time.monotonic() - started) * 1000),
            status="error",
            detail=str(error),
        )
    items = parse_pnp_output(raw)
    return items, discovery_entry(
        "pnp_presence",
        count=len(items),
        duration_ms=int((time.monotonic() - started) * 1000),
        status="ok",
    )


def model_tokens(name: str) -> frozenset[str]:
    cleaned = re.sub(r"\([^)]*\)", " ", str(name or "").lower())
    tokens = {tok for tok in re.split(r"[^a-z0-9]+", cleaned) if tok}
    return frozenset(tokens - _GENERIC_TOKENS)


def names_match(twain_name: str, present_name: str) -> bool:
    left = model_tokens(twain_name)
    right = model_tokens(present_name)
    if not left or not right:
        return False
    return left <= right or right <= left


def _is_camera(name: str) -> bool:
    return bool(_CAMERA_HINT.search(name or ""))


def _device_label(device: ScannerDevice) -> str:
    label = device.model or device.description or device.device
    # "EPSON ES-400 (TWAIN)" -> "EPSON ES-400"
    return re.sub(r"\s*\([^)]*\)", "", str(label)).strip() or str(label)


def verify_twain_presence(
    devices: Iterable[ScannerDevice],
    present_names: Iterable[str],
    wia_names: Iterable[str],
) -> tuple[list[ScannerDevice], list[ScannerDevice], dict[str, bool | None]]:
    """Separa os TWAIN com hardware presente dos que sao apenas driver instalado.

    Devolve (mantidos, removidos, mapa device->connected). ``connected`` fica
    ``True`` quando um dispositivo presente bate com o nome, ``None`` quando ha
    hardware presente mas o nome nao bate (nao da para afirmar) e ``False`` quando
    nenhum scanner esta presente no sistema.
    """
    hardware = [name for name in present_names if name and not _is_camera(name)]
    hardware.extend(name for name in wia_names if name)
    kept: list[ScannerDevice] = []
    removed: list[ScannerDevice] = []
    connected: dict[str, bool | None] = {}
    for device in devices:
        driver = (device.driver or "").lower()
        if driver != "twain" or device.source == "network":
            kept.append(device)
            continue
        label = _device_label(device)
        if any(names_match(label, name) for name in hardware):
            connected[device.device] = True
            kept.append(device)
        elif hardware:
            connected[device.device] = None
            kept.append(device)
        else:
            connected[device.device] = False
            removed.append(device)
    return kept, removed, connected


def unplugged_warning(removed: Iterable[ScannerDevice]) -> str:
    labels = sorted({_device_label(item) for item in removed})
    if not labels:
        return ""
    if len(labels) == 1:
        head = "Driver TWAIN instalado para %s" % labels[0]
    else:
        head = "Drivers TWAIN instalados (%s)" % ", ".join(labels)
    return (
        "%s, mas nenhum scanner esta conectado a este computador. "
        "Ligue o equipamento, confira o cabo USB e clique em Atualizar scanner." % head
    )
