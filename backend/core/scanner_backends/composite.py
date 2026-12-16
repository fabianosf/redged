"""Backend composto: agrega SANE + eSCL nativo (+ NAPS2) numa unica lista.

Identificadores de dispositivo (roteamento):
  sane:<nome-sane>      -> SaneScannerBackend (USB, sane-airscan, saned net:)
  escl:<url>            -> EsclNativeScannerBackend (HTTP direto)
  naps2:<driver|nome>   -> Naps2ScannerBackend (Windows; o prefixo e opcional,
                           ids legados "twain|Nome" continuam validos)
  URL http(s)://...     -> eSCL
  sem prefixo           -> SANE (ids legados do scanimage)
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .base import ScannerDevice, discovery_entry, local_driver_failure_warnings

PRIORITY = ("escl", "sane", "naps2")  # em duplicidade, o primeiro vence
NAPS2_PREFIX = "naps2:"
SANE_PREFIX = "sane:"
ESCL_PREFIX = "escl:"
MAX_SCANNER_DEVICE_ID_LEN = 512
_WELL_FORMED_DEVICE = re.compile(
    r"^(?:"
    r"naps2:"
    r"|sane:"
    r"|escl:"
    r"|https?://"
    r"|(?:twain|wia)\|"
    r").+",
    re.IGNORECASE,
)

_IP_RE = re.compile(r"ip=([\w.\-:\[\]]+)", re.IGNORECASE)
_HOST_RE = re.compile(r"https?://\[?([^/\]:]+)", re.IGNORECASE)
_NOISE = ("escl", "wsd", "airscan", "rede", "network", "scanner", "multifunction")


def device_location(device: ScannerDevice) -> str:
    """server_usb | network | workstation (estacao: preenchido pelo agente)."""
    return "network" if device.source == "network" else "server_usb"


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _model_key(device: ScannerDevice) -> str:
    text = device.model or device.description or ""
    if device.backend == "sane":
        name = device.device
        if name.lower().startswith("sane:"):
            name = name[5:]
        parts = name.split(":", 2)
        if parts[0].lower() in ("airscan", "escl") and len(parts) == 3:
            text = parts[2]
        else:
            text = _IP_RE.sub("", text)
    text = re.sub(r"\((rede|network|sane|twain|wia)[^)]*\)", "", text, flags=re.IGNORECASE)
    text = _IP_RE.sub("", text)
    text = re.sub(r"^(escl|wsd)\s+", "", text.strip(), flags=re.IGNORECASE)
    return _normalize(text)


def _host_key(device: ScannerDevice) -> str:
    raw = device.device
    match = _HOST_RE.search(raw)
    if match:
        return match.group(1).lower()
    match = _IP_RE.search(device.description or "")
    if match:
        return match.group(1).strip("[]").lower()
    match = _IP_RE.search(raw)
    return match.group(1).strip("[]").lower() if match else ""


def is_duplicate(candidate: ScannerDevice, kept: list[ScannerDevice]) -> bool:
    for other in kept:
        if candidate.device == other.device:
            return True
        if candidate.source != "network" or other.source != "network":
            continue
        host_a, host_b = _host_key(candidate), _host_key(other)
        if host_a and host_b and host_a == host_b:
            return True
        key_a, key_b = _model_key(candidate), _model_key(other)
        if len(key_a) >= 6 and len(key_b) >= 6 and (
            key_a == key_b or key_a in key_b or key_b in key_a
        ):
            # mesmo modelo anunciado por dois caminhos (ex.: eSCL nativo + airscan)
            if not (host_a and host_b and host_a != host_b):
                return True
    return False


def _prefixed(device: ScannerDevice, prefix: str) -> ScannerDevice:
    if device.device.lower().startswith(prefix):
        return device
    return ScannerDevice(
        device=prefix + device.device,
        description=device.description,
        backend=device.backend,
        driver=device.driver,
        source=device.source,
        model=device.model,
        capabilities=device.capabilities,
    )


class CompositeScannerBackend:
    name = "composite"

    def __init__(self, members: dict[str, Any]):
        self.members = members

    @property
    def member_names(self) -> list[str]:
        return [name for name in PRIORITY if name in self.members]

    @property
    def console_path(self):
        naps2 = self.members.get("naps2")
        return getattr(naps2, "console_path", None)

    # --- listagem --------------------------------------------------------- #

    def _list_member(
        self,
        key: str,
        deep_network: bool,
        force_mdns: bool,
        refresh_network: bool,
        local_only: bool = False,
    ) -> tuple[str, list[ScannerDevice], list[dict[str, Any]]]:
        backend = self.members[key]
        started = time.monotonic()
        list_kwargs = {
            "deep_network": deep_network,
            "force_mdns": force_mdns,
            "refresh_network": refresh_network,
        }
        try:
            if key in ("escl", "naps2"):
                if key == "naps2" and (local_only or "escl" in self.members):
                    list_kwargs["skip_network"] = True
                devices, discovery = backend.list_devices(**list_kwargs)
            else:
                result = backend.list_devices(
                    deep_network=deep_network, force_mdns=force_mdns
                )
                devices, discovery = (
                    (result[0], list(result[1])) if isinstance(result, tuple) else (result, [])
                )
                discovery = discovery + [
                    discovery_entry(
                        key,
                        count=len(devices),
                        duration_ms=int((time.monotonic() - started) * 1000),
                        status="ok",
                    )
                ]
        except (RuntimeError, OSError, ValueError) as error:
            return (
                key,
                [],
                [
                    discovery_entry(
                        key,
                        count=0,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        status="error",
                        detail=str(error),
                    )
                ],
            )
        if local_only:
            devices = [item for item in devices if item.source != "network"]
        prefix = {"sane": SANE_PREFIX, "escl": ESCL_PREFIX}.get(key)
        if prefix:
            devices = [_prefixed(item, prefix) for item in devices]
        return key, list(devices), list(discovery)

    def list_devices(
        self,
        deep_network: bool = False,
        force_mdns: bool = False,
        refresh_network: bool = False,
        local_only: bool = False,
    ) -> tuple[list[ScannerDevice], list[dict[str, Any]]]:
        keys = self.member_names
        if local_only:
            # Fase rapida: so USB/local (sem mDNS nem varredura de sub-rede).
            keys = [key for key in keys if key != "escl"]
            if not keys:
                return [], []
        if not keys:
            raise RuntimeError("Nenhum backend de scanner habilitado.")
        with ThreadPoolExecutor(max_workers=len(keys)) as pool:
            results = list(
                pool.map(
                    lambda k: self._list_member(
                        k, deep_network, force_mdns, refresh_network, local_only
                    ),
                    keys,
                )
            )
        by_key = {key: (devices, discovery) for key, devices, discovery in results}

        devices: list[ScannerDevice] = []
        discovery: list[dict[str, Any]] = []
        for key in keys:  # ordem de prioridade para o dedup
            batch, entries = by_key[key]
            discovery.extend(entries)
            for item in batch:
                if not is_duplicate(item, devices):
                    devices.append(item)

        errors = [
            entry
            for _key, _devices, entries in results
            for entry in entries
            if entry.get("status") == "error"
        ]
        if not devices and errors and len(errors) == len(keys):
            raise RuntimeError(errors[0].get("detail") or "Falha ao listar scanners.")
        return devices, discovery

    # --- roteamento -------------------------------------------------------- #

    def resolve(self, device: str) -> tuple[str, Any, str]:
        """Devolve (membro, backend, id_interno) para um id de dispositivo."""
        value = (device or "").strip()
        lowered = value.lower()
        if lowered.startswith(ESCL_PREFIX):
            key, inner = "escl", value
        elif lowered.startswith(SANE_PREFIX):
            key, inner = "sane", value[len(SANE_PREFIX):]
        elif lowered.startswith(NAPS2_PREFIX):
            key, inner = "naps2", value[len(NAPS2_PREFIX):]
        elif lowered.startswith(("http://", "https://")):
            key = "escl" if "escl" in self.members else "naps2"
            inner = value
        elif "|" in value and "naps2" in self.members:
            key, inner = "naps2", value
        else:
            key, inner = "sane", value
        backend = self.members.get(key)
        if backend is None:
            raise RuntimeError(
                "Backend '%s' nao esta habilitado para o scanner informado." % key
            )
        return key, backend, inner

    def scan_to_pdf(self, device: str, output_path: str) -> None:
        _key, backend, inner = self.resolve(device)
        backend.scan_to_pdf(inner, output_path)

    def scan_batch_split_pdf(
        self,
        device: str,
        output_dir: str,
        *,
        source: str = "feeder",
        dpi: int = 200,
    ) -> list[str]:
        key, backend, inner = self.resolve(device)
        scan_batch = getattr(backend, "scan_batch_split_pdf", None)
        if scan_batch is None:
            raise RuntimeError(
                "O backend '%s' nao suporta digitalizacao em lote (ADF)." % key
            )
        return scan_batch(inner, output_dir, source=source, dpi=dpi)


def is_well_formed_scanner_device(device: str) -> bool:
    """Ids ja escolhidos na UI; dispensa nova varredura de scanners na digitalizacao."""
    value = (device or "").strip()
    if not value or len(value) > MAX_SCANNER_DEVICE_ID_LEN:
        return False
    if "\x00" in value or "\n" in value or "\r" in value:
        return False
    return bool(_WELL_FORMED_DEVICE.match(value))


def canonical_device_id(device: str, known_ids: list[str]) -> str | None:
    """Aceita ids legados (sem prefixo) e devolve o id atual da lista, se existir."""
    value = (device or "").strip()
    if not value:
        return None
    if value in known_ids:
        return value
    for prefix in (SANE_PREFIX, ESCL_PREFIX, NAPS2_PREFIX):
        if prefix + value in known_ids:
            return prefix + value
        if value.lower().startswith(prefix) and value[len(prefix):] in known_ids:
            return value[len(prefix):]
    return None


def build_composite_warnings(
    discovery: list[dict[str, Any]],
    *,
    deep_network: bool,
    network_device_count: int,
    device_count: int,
    local_only: bool = False,
) -> list[str]:
    warnings: list[str] = []
    for entry in discovery:
        if entry.get("status") != "error":
            continue
        step = entry.get("step")
        detail = (entry.get("detail") or "").strip()
        if step == "sane" and detail:
            warnings.append("SANE: %s" % detail)
        elif step == "escl_mdns" and detail:
            warnings.append("Descoberta mDNS indisponivel: %s" % detail)
        elif step == "naps2" and detail:
            warnings.append("NAPS2: %s" % detail)
    warnings.extend(local_driver_failure_warnings(discovery, device_count=device_count))
    # Em busca somente local a rede nao foi consultada; a dica nao se aplica.
    if network_device_count == 0 and not local_only:
        hint = (
            "Nenhum multifuncional de rede encontrado. Cadastre o IP/hostname em "
            "Integracao > Scanners, habilite REDGED_ESCL_ENABLE_MDNS=1 ou "
            "REDGED_ESCL_SUBNET_PROBE=1."
        )
        if deep_network or device_count == 0:
            warnings.append(hint)
    return warnings
