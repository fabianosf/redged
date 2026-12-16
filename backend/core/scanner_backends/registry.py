from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass

from core.integration_service import get_integration_config, get_scanimage_bin

from .base import ScannerBackend, ScannerDevice
from .composite import CompositeScannerBackend, build_composite_warnings
from .escl_native import EsclNativeScannerBackend
from .discovery_network_cache import discovery_cache_ttl_sec
from .escl_probe import (
    escl_mdns_enabled,
    escl_subnet_probe_enabled,
    scanner_auto_discovery,
)
from .naps2 import (
    ESCL_TIMEOUT_DEEP,
    Naps2ScannerBackend,
    build_discovery_summary,
    build_scanner_warnings,
    configured_naps2_drivers,
    resolve_naps2_console,
)
from .presence_win import (
    list_present_imaging_devices,
    presence_check_supported,
    unplugged_warning,
    verify_twain_presence,
)
from .sane import SaneScannerBackend

_sane = SaneScannerBackend()
_escl = EsclNativeScannerBackend()

VALID_MEMBERS = ("sane", "escl", "naps2")


@dataclass
class ScannerDiscoveryResult:
    devices: list[dict]
    discovery: list[dict]
    warnings: list[str]
    discovery_summary: str = ""

    @property
    def network_device_count(self) -> int:
        return sum(1 for item in self.devices if item.get("source") == "network")


def _configured_backend_name() -> str:
    config = get_integration_config()
    stored = (getattr(config, "scanner_backend", None) or "").strip()
    if stored:
        return stored.lower()
    return os.environ.get("REDGED_SCANNER_BACKEND", "auto").strip().lower() or "auto"


def _naps2_console_override() -> str:
    config = get_integration_config()
    stored = (getattr(config, "naps2_console_path", None) or "").strip()
    if stored:
        return stored
    return os.environ.get("REDGED_NAPS2_CONSOLE", "").strip()


def configured_member_names() -> list[str] | None:
    """Membros explicitos de REDGED_SCANNER_BACKENDS (ex.: sane,escl) ou None."""
    raw = os.environ.get("REDGED_SCANNER_BACKENDS", "").strip().lower()
    if not raw:
        return None
    names: list[str] = []
    for part in raw.replace(";", ",").split(","):
        name = part.strip()
        if name in VALID_MEMBERS and name not in names:
            names.append(name)
    return names or None


def _sane_available() -> bool:
    if sys.platform != "win32":
        return True  # Linux/macOS: sempre tenta, e avisa se scanimage faltar
    return shutil.which(get_scanimage_bin()) is not None


def build_composite_backend(naps2: Naps2ScannerBackend) -> CompositeScannerBackend:
    explicit = configured_member_names()
    members: dict[str, ScannerBackend] = {}
    wanted = explicit if explicit is not None else ["escl", "sane", "naps2"]
    for name in wanted:
        if name == "escl":
            members["escl"] = _escl
        elif name == "sane":
            if explicit is not None or _sane_available():
                members["sane"] = _sane
        elif name == "naps2":
            if naps2.console_path is not None:
                members["naps2"] = naps2
    if not members:
        members["escl"] = _escl
    return CompositeScannerBackend(members)


def get_active_scanner_backend() -> ScannerBackend:
    mode = _configured_backend_name()
    naps2_path = resolve_naps2_console(_naps2_console_override())
    naps2 = Naps2ScannerBackend(naps2_path)

    if mode == "naps2":
        if naps2.console_path is None:
            raise RuntimeError(
                "REDGED_SCANNER_BACKEND=naps2 mas NAPS2.Console.exe nao foi encontrado."
            )
        return naps2
    if mode == "sane":
        return _sane
    if mode == "escl":
        return _escl
    return build_composite_backend(naps2)


def scanner_capabilities() -> dict:
    backend = get_active_scanner_backend()
    members = (
        backend.member_names
        if isinstance(backend, CompositeScannerBackend)
        else [backend.name]
    )
    uses_naps2 = "naps2" in members
    uses_escl = "escl" in members or uses_naps2
    network_discovery = []
    if uses_naps2:
        network_discovery.append("twain_wia_os")
    if "sane" in members:
        network_discovery.append("sane_airscan")
    if uses_escl:
        if escl_mdns_enabled():
            network_discovery.append("escl_mdns")
        network_discovery.append("escl_host_probe")
        if escl_subnet_probe_enabled():
            network_discovery.append("escl_subnet_probe")
    protocols = [
        {
            "id": "escl",
            "label": "eSCL (AirScan / Mopria)",
            "note": "Multifuncional na rede; cadastre IP ou habilite mDNS.",
        },
        {
            "id": "sane",
            "label": "SANE (scanimage)",
            "note": "Linux: USB, sane-airscan (eSCL/WSD) e saned.",
        },
        {
            "id": "wia",
            "label": "WIA / TWAIN",
            "note": "USB e scanners WSD do Windows (via NAPS2 ou agente local).",
        },
    ]
    payload = {
        "platform": sys.platform,
        "requires_local_backend": True,
        "local_agent": "django",
        "backend": backend.name,
        "members": members,
        "protocols": protocols,
        "naps2_console": getattr(backend, "console_path", None)
        and str(backend.console_path),
        "network_discovery": network_discovery,
        "naps2_drivers": list(configured_naps2_drivers()) if uses_naps2 else [],
        "supports_adf_batch": True,
        "auto_discovery": scanner_auto_discovery(),
        "discovery_cache_sec": discovery_cache_ttl_sec(),
    }
    if uses_escl:
        payload["escl_subnet_probe"] = escl_subnet_probe_enabled()
        payload["escl_mdns_enabled"] = escl_mdns_enabled()
        payload["escl_deep_timeout"] = ESCL_TIMEOUT_DEEP
    return payload


def _backend_list_devices(
    backend: ScannerBackend,
    *,
    deep_network: bool,
    force_mdns: bool,
    refresh_network: bool,
    local_only: bool = False,
) -> tuple[list[ScannerDevice], list[dict]]:
    list_devices = backend.list_devices
    if local_only and backend.name == "escl":
        return [], [
            {
                "step": "escl",
                "count": 0,
                "duration_ms": 0,
                "status": "skipped",
                "detail": "busca local (sem rede)",
            }
        ]
    if backend.name in ("naps2", "composite", "escl"):
        extra: dict = {}
        if local_only and backend.name == "composite":
            extra["local_only"] = True
        elif local_only and backend.name == "naps2":
            extra["skip_network"] = True
        return list_devices(
            deep_network=deep_network,
            force_mdns=force_mdns,
            refresh_network=refresh_network,
            **extra,
        )  # type: ignore[call-arg]
    devices = list_devices()
    if isinstance(devices, tuple):
        return devices  # type: ignore[return-value]
    return devices, []


def _verify_local_presence(
    raw_devices: list[ScannerDevice],
    discovery: list[dict],
) -> tuple[list[ScannerDevice], dict[str, bool | None], str]:
    """No Windows, esconde drivers TWAIN cujo equipamento nao esta conectado."""
    connected: dict[str, bool | None] = {
        device.device: True
        for device in raw_devices
        if (device.driver or "").lower() == "wia" and device.source != "network"
    }
    has_twain = any(
        (device.driver or "").lower() == "twain" and device.source != "network"
        for device in raw_devices
    )
    if not has_twain or not presence_check_supported():
        return raw_devices, connected, ""
    present, entry = list_present_imaging_devices()
    discovery.append(entry)
    if entry.get("status") != "ok":
        # Sem como conferir o hardware: mantem a lista como veio do driver.
        return raw_devices, connected, ""
    wia_names = [
        device.model or device.description or device.device
        for device in raw_devices
        if (device.driver or "").lower() == "wia" and device.source != "network"
    ]
    kept, removed, twain_connected = verify_twain_presence(
        raw_devices,
        [item["name"] for item in present],
        wia_names,
    )
    connected.update(twain_connected)
    return kept, connected, unplugged_warning(removed)


def list_scanners(
    deep_network: bool = False,
    force_mdns: bool = False,
    refresh_network: bool = False,
    local_only: bool = False,
) -> ScannerDiscoveryResult:
    backend = get_active_scanner_backend()
    if local_only and getattr(backend, "name", "") == "escl":
        naps2 = Naps2ScannerBackend(resolve_naps2_console(_naps2_console_override()))
        backend = naps2 if naps2.console_path is not None else _sane
    auto = scanner_auto_discovery()
    if local_only:
        deep_network = False
        force_mdns = False
    elif auto:
        deep_network = True
        force_mdns = True
    raw_devices, discovery = _backend_list_devices(
        backend,
        deep_network=deep_network,
        force_mdns=force_mdns,
        refresh_network=refresh_network,
        local_only=local_only,
    )
    if local_only:
        raw_devices = [
            device
            for device in raw_devices
            if device.source != "network" and (device.driver or "").lower() != "escl"
        ]
    connected: dict[str, bool | None] = {}
    presence_warning = ""
    if local_only:
        raw_devices, connected, presence_warning = _verify_local_presence(
            raw_devices, discovery
        )
    devices = []
    for device in raw_devices:
        payload = device.as_dict()
        payload.setdefault(
            "location",
            "network" if payload.get("source") == "network" else "server_usb",
        )
        if device.device in connected:
            payload["connected"] = connected[device.device]
        devices.append(payload)
    devices.sort(key=lambda item: (item.get("description") or "").lower())
    network_count = sum(1 for item in devices if item.get("source") == "network")
    warnings: list[str] = []
    if backend.name == "naps2":
        warnings = build_scanner_warnings(
            discovery,
            deep_network=deep_network,
            network_device_count=network_count,
            device_count=len(devices),
        )
    elif backend.name in ("composite", "escl", "sane"):
        warnings = build_composite_warnings(
            discovery,
            deep_network=deep_network,
            network_device_count=network_count,
            device_count=len(devices),
            local_only=local_only,
        )
    if presence_warning:
        warnings.insert(0, presence_warning)
    summary = build_discovery_summary(
        device_count=len(devices),
        network_device_count=network_count,
        warnings=warnings,
    )
    return ScannerDiscoveryResult(
        devices=devices,
        discovery=discovery,
        warnings=warnings,
        discovery_summary=summary,
    )


def scan_pdf(device: str, output_path: str) -> None:
    backend = get_active_scanner_backend()
    backend.scan_to_pdf(device, output_path)


def scan_batch_split_pdf(
    device: str,
    output_dir: str,
    *,
    source: str = "feeder",
    dpi: int = 200,
) -> list[str]:
    backend = get_active_scanner_backend()
    scan_batch = getattr(backend, "scan_batch_split_pdf", None)
    if scan_batch is None:
        raise RuntimeError(
            "O backend de scanner ativo nao suporta digitalizacao em lote (ADF)."
        )
    return scan_batch(device, output_dir, source=source, dpi=dpi)
