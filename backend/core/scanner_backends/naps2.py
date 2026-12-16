from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from core.integration_service import get_escl_manual_urls, get_escl_network_hosts
from core.subprocess_win import subprocess_run_kwargs

from .base import ScannerDevice, infer_device_source, local_driver_failure_warnings
from .escl_probe import (
    discover_on_subnets,
    escl_mdns_enabled,
    escl_mdns_timeout,
    escl_subnet_probe_enabled,
    hosts_to_escl_urls,
    normalize_escl_url,
    should_probe_subnet,
)

DEFAULT_NAPS2_DRIVERS = ("twain", "wia", "escl")
ALLOWED_NAPS2_DRIVERS = frozenset(DEFAULT_NAPS2_DRIVERS)
DEVICE_SEP = "|"

ESCL_TIMEOUT_DEEP = 120

_MDNS_TIMEOUT_HINT = (
    "tempo limite",
    "excedeu o tempo",
    "timeout",
)


def configured_naps2_drivers() -> tuple[str, ...]:
    raw = os.environ.get("REDGED_NAPS2_DRIVERS", "twain,wia,escl").strip()
    drivers: list[str] = []
    for part in raw.replace(";", ",").split(","):
        name = part.strip().lower()
        if name in ALLOWED_NAPS2_DRIVERS and name not in drivers:
            drivers.append(name)
    return tuple(drivers or DEFAULT_NAPS2_DRIVERS)


def resolve_naps2_console(explicit: str = "") -> Path | None:
    if explicit.strip():
        path = Path(explicit.strip())
        if path.is_file():
            return path
    env_path = os.environ.get("REDGED_NAPS2_CONSOLE", "").strip()
    if env_path:
        path = Path(env_path)
        if path.is_file():
            return path
    candidates = [
        Path(r"C:\Program Files\NAPS2\NAPS2.Console.exe"),
        Path(r"C:\Program Files (x86)\NAPS2\NAPS2.Console.exe"),
    ]
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.extend(
            [
                Path(local_app) / "Programs" / "NAPS2" / "NAPS2.Console.exe",
                Path(local_app) / "Microsoft" / "WindowsApps" / "NAPS2.Console.exe",
            ]
        )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def encode_device(driver: str, device_name: str) -> str:
    return "%s%s%s" % (driver, DEVICE_SEP, device_name)


def decode_device(device: str) -> tuple[str, str]:
    stripped = (device or "").strip()
    if stripped.lower().startswith(("http://", "https://")):
        return "escl", stripped
    if DEVICE_SEP in stripped:
        driver, name = stripped.split(DEVICE_SEP, 1)
        return driver.strip().lower(), name.strip()
    return "twain", stripped


def _manual_escl_label(url: str) -> str:
    match = re.search(r"https?://([^/]+)", url, re.IGNORECASE)
    host = match.group(1) if match else url
    return "eSCL %s (REDE)" % host


_STACK_TRACE_PREFIXES = ("em ", "at ")
_EXCEPTION_HINTS = ("exception", "exceção", "excecao", "--->", "sem tratamento", "unhandled")


def _is_error_line(line: str) -> bool:
    lowered = line.strip().lower()
    return lowered.startswith(_STACK_TRACE_PREFIXES) or any(hint in lowered for hint in _EXCEPTION_HINTS)


def _naps2_error_summary(output: str, returncode: int) -> str:
    """Primeira linha util de uma falha do NAPS2 (a excecao mais interna, sem o stack trace)."""
    for line in output.splitlines():
        stripped = line.strip()
        lowered = stripped.lower()
        if not stripped or lowered.startswith(_STACK_TRACE_PREFIXES):
            continue
        if "exception" in lowered or "exceção" in lowered:
            return stripped.rsplit("--->", 1)[-1].strip()[:300]
    for line in output.splitlines():
        stripped = line.strip()
        if stripped and not stripped.lower().startswith(_STACK_TRACE_PREFIXES):
            return stripped[:300]
    return "NAPS2 retornou codigo %s" % returncode


def _parse_listdevices_output(output: str, driver: str) -> list[ScannerDevice]:
    devices: list[ScannerDevice] = []
    for line in output.splitlines():
        name = line.strip()
        if (
            not name
            or name.startswith("-")
            or ("device" in name.lower() and ":" in name)
        ):
            continue
        if name.lower().startswith("using") or _is_error_line(name):
            continue
        source = infer_device_source(name, driver)
        label = driver.upper()
        if driver == "escl":
            label = "REDE/eSCL"
        devices.append(
            ScannerDevice(
                device=encode_device(driver, name),
                description="%s (%s)" % (name, label),
                backend="naps2",
                driver=driver,
                source=source,
            )
        )
    return devices


def _escl_dedup_key(device_name: str) -> str | None:
    name = (device_name or "").strip()
    if name.lower().startswith(("http://", "https://")):
        return normalize_escl_url(name)
    return None


def _manual_escl_devices(urls: list[str]) -> list[ScannerDevice]:
    devices: list[ScannerDevice] = []
    for url in urls:
        normalized = url.strip()
        if not normalized.lower().startswith(("http://", "https://")):
            continue
        canonical = normalize_escl_url(normalized)
        devices.append(
            ScannerDevice(
                device=encode_device("escl", canonical),
                description=_manual_escl_label(canonical),
                backend="naps2",
                driver="escl",
                source="network",
            )
        )
    return devices


def _discovery_entry(
    step: str,
    *,
    count: int,
    duration_ms: int,
    status: str,
    detail: str = "",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "step": step,
        "count": count,
        "duration_ms": duration_ms,
        "status": status,
    }
    if detail:
        payload["detail"] = detail[:500]
    return payload


def _network_found_via_probe(discovery: list[dict[str, Any]]) -> int:
    total = 0
    for step in ("escl_probe_hosts", "escl_probe_subnet"):
        for item in discovery:
            if item.get("step") == step and item.get("status") == "ok":
                total += int(item.get("count") or 0)
    return total


def _mdns_error_is_timeout(detail: str) -> bool:
    lowered = (detail or "").lower()
    return any(hint in lowered for hint in _MDNS_TIMEOUT_HINT)


def build_scanner_warnings(
    discovery: list[dict[str, Any]],
    *,
    deep_network: bool,
    network_device_count: int,
    device_count: int | None = None,
) -> list[str]:
    warnings: list[str] = []
    if device_count is not None:
        warnings.extend(local_driver_failure_warnings(discovery, device_count=device_count))
    if network_device_count > 0:
        return warnings
    escl_steps = [item for item in discovery if item.get("step") == "escl"]
    if escl_steps:
        escl = escl_steps[-1]
        if escl.get("status") == "skipped":
            if deep_network:
                warnings.append(
                    "Descoberta mDNS desligada (padrao para rede corporativa). "
                    "Cadastre IPs dos multifuncionais em Integracao ou use sonda de sub-rede."
                )
        elif escl.get("status") == "error":
            detail = escl.get("detail") or ""
            if _mdns_error_is_timeout(detail):
                warnings.append(
                    "Descoberta automatica (mDNS) indisponivel nesta rede. "
                    "Cadastre IPs dos multifuncionais em Integracao."
                )
            elif detail:
                warnings.append(
                    "Descoberta mDNS falhou. Cadastre IPs dos multifuncionais em Integracao."
                )
        elif escl.get("count", 0) == 0 and deep_network:
            warnings.append(
                "Nenhum multifuncional via mDNS. Cadastre IPs em Integracao "
                "ou habilite REDGED_ESCL_SUBNET_PROBE=1."
            )
    if deep_network and network_device_count == 0:
        if not escl_subnet_probe_enabled() and not get_escl_network_hosts():
            warnings.append(
                "Nenhum MFP na rede detectado. Cadastre IPs/hostnames em Integracao "
                "ou habilite REDGED_ESCL_SUBNET_PROBE=1 no .env."
            )
        elif not escl_subnet_probe_enabled():
            warnings.append(
                "Busca na sub-rede desligada (REDGED_ESCL_SUBNET_PROBE=0). "
                "Confira os IPs cadastrados ou habilite a sonda de sub-rede."
            )
    return warnings


def build_discovery_summary(
    *,
    device_count: int,
    network_device_count: int,
    warnings: list[str],
) -> str:
    if network_device_count > 0:
        return "%s multifuncional(is) na rede; %s dispositivo(s) no total." % (
            network_device_count,
            device_count,
        )
    if device_count > 0:
        return "%s dispositivo(s) local(is) (USB/TWAIN/WIA)." % device_count
    if warnings:
        return warnings[0]
    return "Nenhum scanner listado."


class Naps2ScannerBackend:
    name = "naps2"

    def __init__(self, console_path: Path | None = None):
        self._console = console_path or resolve_naps2_console()

    @property
    def console_path(self) -> Path | None:
        return self._console

    def _run(self, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
        if self._console is None:
            raise RuntimeError(
                "NAPS2.Console.exe nao encontrado. Instale o NAPS2 "
                "(https://www.naps2.com/) ou defina REDGED_NAPS2_CONSOLE no .env."
            )
        try:
            return subprocess.run(
                [str(self._console), *args],
                capture_output=True,
                text=True,
                # O console do NAPS2 escreve na pagina de codigo OEM (cp850 no Windows pt-BR).
                encoding="oem" if sys.platform == "win32" else None,
                errors="replace",
                timeout=timeout,
                check=False,
                **subprocess_run_kwargs(),
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("A operacao com o NAPS2 excedeu o tempo limite.") from error

    def _list_driver_devices(
        self,
        driver: str,
        *,
        timeout: float,
    ) -> tuple[list[ScannerDevice], dict[str, Any]]:
        started = time.monotonic()
        try:
            result = self._run("--listdevices", "--driver", driver, timeout=timeout)
        except RuntimeError as error:
            duration_ms = int((time.monotonic() - started) * 1000)
            return [], _discovery_entry(
                driver,
                count=0,
                duration_ms=duration_ms,
                status="error",
                detail=str(error),
            )
        output = "%s\n%s" % (result.stdout or "", result.stderr or "")
        duration_ms = int((time.monotonic() - started) * 1000)
        if result.returncode != 0:
            # Com falha a saida e o stack trace do NAPS2, nunca nomes de scanner.
            return [], _discovery_entry(
                driver,
                count=0,
                duration_ms=duration_ms,
                status="error",
                detail=_naps2_error_summary(output, result.returncode),
            )
        items = _parse_listdevices_output(output, driver)
        status = "ok"
        detail = ""
        return items, _discovery_entry(
            driver,
            count=len(items),
            duration_ms=duration_ms,
            status=status,
            detail=detail,
        )

    def _merge_device(
        self,
        item: ScannerDevice,
        seen_devices: set[str],
        seen_escl: set[str],
    ) -> bool:
        escl_key = _escl_dedup_key(
            item.device.split(DEVICE_SEP, 1)[-1]
            if DEVICE_SEP in item.device
            else item.device
        )
        if escl_key is not None:
            if escl_key in seen_escl:
                return False
            seen_escl.add(escl_key)
        if item.device in seen_devices:
            return False
        seen_devices.add(item.device)
        return True

    def _probe_network_hosts(self) -> tuple[list[ScannerDevice], dict[str, Any]]:
        started = time.monotonic()
        hosts = get_escl_network_hosts()
        urls = hosts_to_escl_urls(hosts)
        devices = _manual_escl_devices(urls)
        duration_ms = int((time.monotonic() - started) * 1000)
        return devices, _discovery_entry(
            "escl_probe_hosts",
            count=len(devices),
            duration_ms=duration_ms,
            status="ok",
            detail="hosts: %s" % len(hosts) if hosts else "",
        )

    def _probe_subnets(self) -> tuple[list[ScannerDevice], dict[str, Any]]:
        started = time.monotonic()
        if not escl_subnet_probe_enabled():
            duration_ms = int((time.monotonic() - started) * 1000)
            return [], _discovery_entry(
                "escl_probe_subnet",
                count=0,
                duration_ms=duration_ms,
                status="skipped",
                detail="REDGED_ESCL_SUBNET_PROBE desligado",
            )
        urls = discover_on_subnets()
        devices = _manual_escl_devices(urls)
        duration_ms = int((time.monotonic() - started) * 1000)
        return devices, _discovery_entry(
            "escl_probe_subnet",
            count=len(devices),
            duration_ms=duration_ms,
            status="ok",
        )

    def _run_parallel_network_steps(
        self,
        *,
        drivers: tuple[str, ...],
        deep_network: bool,
        force_mdns: bool,
    ) -> list[tuple[list[ScannerDevice], dict[str, Any]]]:
        jobs: list[tuple[str, Callable[[], tuple[list[ScannerDevice], dict[str, Any]]]]] = []
        run_mdns = "escl" in drivers and (force_mdns or escl_mdns_enabled())
        mdns_wait = escl_mdns_timeout()

        if run_mdns:
            jobs.append(
                (
                    "escl",
                    lambda: self._list_driver_devices("escl", timeout=mdns_wait),
                )
            )
        elif "escl" in drivers:
            jobs.append(
                (
                    "escl",
                    lambda: (
                        [],
                        _discovery_entry(
                            "escl",
                            count=0,
                            duration_ms=0,
                            status="skipped",
                            detail="REDGED_ESCL_ENABLE_MDNS=0",
                        ),
                    ),
                )
            )
        jobs.append(("escl_probe_hosts", self._probe_network_hosts))
        if should_probe_subnet(deep_network=deep_network):
            jobs.append(("escl_probe_subnet", self._probe_subnets))

        results: list[tuple[list[ScannerDevice], dict[str, Any]]] = []
        if len(jobs) == 1:
            results.append(jobs[0][1]())
            return results

        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            future_map = {pool.submit(fn): name for name, fn in jobs}
            for future in future_map:
                results.append(future.result())
        return results

    def list_devices(
        self,
        deep_network: bool = False,
        force_mdns: bool = False,
        refresh_network: bool = False,
        skip_network: bool = False,
    ) -> tuple[list[ScannerDevice], list[dict[str, Any]]]:
        del refresh_network  # NAPS2 nao usa cache de rede (eSCL nativo cobre mDNS/subnet)
        devices: list[ScannerDevice] = []
        seen_devices: set[str] = set()
        seen_escl: set[str] = set()
        discovery: list[dict[str, Any]] = []
        drivers = configured_naps2_drivers()

        def add_batch(batch: list[ScannerDevice]) -> None:
            for item in batch:
                if self._merge_device(item, seen_devices, seen_escl):
                    devices.append(item)

        if skip_network:
            network_steps = []
            discovery.append(
                _discovery_entry(
                    "naps2_network",
                    count=0,
                    duration_ms=0,
                    status="skipped",
                    detail="somente scanner local da impressora",
                )
            )
        else:
            network_steps = self._run_parallel_network_steps(
                drivers=drivers,
                deep_network=deep_network,
                force_mdns=force_mdns,
            )
        for batch, entry in network_steps:
            discovery.append(entry)
            add_batch(batch)

        if deep_network:
            local_drivers = [d for d in drivers if d != "escl"]
        else:
            local_drivers = [d for d in drivers if d not in ("escl",)]

        for driver in local_drivers:
            batch, entry = self._list_driver_devices(driver, timeout=45)
            discovery.append(entry)
            add_batch(batch)

        if not skip_network:
            for item in _manual_escl_devices(get_escl_manual_urls()):
                if self._merge_device(item, seen_devices, seen_escl):
                    devices.append(item)

        return devices, discovery

    def scan_to_pdf(self, device: str, output_path: str) -> None:
        driver, device_name = decode_device(device)
        if not device_name:
            raise ValueError("Scanner invalido.")
        result = self._run(
            "-o",
            output_path,
            "--noprofile",
            "--driver",
            driver,
            "--device",
            device_name,
            timeout=180,
        )
        if result.returncode or not Path(output_path).is_file():
            message = (result.stderr or result.stdout or "NAPS2 nao gerou o PDF.").strip()
            raise RuntimeError(message[:1000])

    def scan_batch_split_pdf(
        self,
        device: str,
        output_dir: str,
        *,
        source: str = "feeder",
        dpi: int = 200,
    ) -> list[str]:
        driver, device_name = decode_device(device)
        if not device_name:
            raise ValueError("Scanner invalido.")
        source_key = (source or "feeder").strip().lower()
        if source_key not in ("feeder", "glass", "duplex"):
            raise ValueError("Fonte de digitalizacao invalida.")
        try:
            dpi_value = int(dpi)
        except (TypeError, ValueError):
            dpi_value = 200
        if dpi_value < 75 or dpi_value > 1200:
            raise ValueError("DPI invalido.")

        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for existing in out_dir.glob("*.pdf"):
            existing.unlink(missing_ok=True)

        output_stem = out_dir / "guia.pdf"
        result = self._run(
            "-o",
            str(output_stem),
            "--noprofile",
            "--driver",
            driver,
            "--device",
            device_name,
            "--source",
            source_key,
            "--dpi",
            str(dpi_value),
            "--split",
            timeout=600,
        )
        pdfs = sorted(out_dir.glob("*.pdf"), key=lambda path: path.name.lower())
        if not pdfs:
            message = (
                result.stderr or result.stdout or "Nenhuma pagina digitalizada."
            ).strip()
            raise RuntimeError(message[:1000] or "Nenhuma pagina digitalizada.")
        return [str(path) for path in pdfs]


WARMUP_TIMEOUT_SEC = 8.0


def naps2_warmup(*, timeout: float = WARMUP_TIMEOUT_SEC) -> dict[str, Any]:
    """Lista TWAIN uma vez para carregar NAPS2 e drivers antes do primeiro scan."""
    backend = Naps2ScannerBackend()
    if backend.console_path is None:
        return {"status": "skipped", "detail": "NAPS2.Console.exe nao encontrado."}
    started = time.monotonic()
    try:
        _items, _entry = backend._list_driver_devices("twain", timeout=timeout)
        duration_ms = int((time.monotonic() - started) * 1000)
        return {"status": "ok", "duration_ms": duration_ms}
    except Exception as error:  # noqa: BLE001 - warmup e best-effort
        duration_ms = int((time.monotonic() - started) * 1000)
        return {"status": "error", "duration_ms": duration_ms, "detail": str(error)}
