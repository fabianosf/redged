from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

_WIA_NETWORK_HINTS = ("wsd", "network", "\\\\", "http://", "https://")

# Valores de ScannerDevice.source usados pela API/frontend:
#   "local"   -> USB/driver local da maquina que executa o backend (servidor)
#   "network" -> multifuncional/scanner de rede (eSCL, WSD, saned net:)
SOURCE_LOCAL = "local"
SOURCE_NETWORK = "network"


def local_driver_failure_warnings(discovery: list[dict[str, Any]], *, device_count: int) -> list[str]:
    """Avisos quando o NAPS2 falha ao listar TWAIN/WIA e nenhum scanner local apareceu."""
    if device_count > 0:
        return []
    warnings: list[str] = []
    for entry in discovery:
        step = (entry.get("step") or "").lower()
        if step not in ("twain", "wia") or entry.get("status") != "error":
            continue
        detail = (entry.get("detail") or "").strip() or "erro desconhecido"
        warnings.append(
            "O NAPS2 falhou ao listar scanners locais (%s): %s. "
            "Reinstale o agente ou verifique a pasta Data do NAPS2." % (step.upper(), detail)
        )
    return warnings


def infer_device_source(device_name: str, driver: str) -> str:
    driver_key = (driver or "").strip().lower()
    name = (device_name or "").strip().lower()
    if driver_key == "escl":
        return "network"
    if driver_key == "wia" and any(hint in name for hint in _WIA_NETWORK_HINTS):
        return "network"
    return "local"


@dataclass(frozen=True)
class ScannerDevice:
    device: str
    description: str
    backend: str
    driver: str = ""
    source: str = "local"
    model: str = ""
    capabilities: dict[str, Any] | None = field(default=None, compare=False)

    def as_dict(self) -> dict:
        payload = {
            "device": self.device,
            "description": self.description,
            "backend": self.backend,
            "source": self.source or infer_device_source(self.device, self.driver),
        }
        if self.driver:
            payload["driver"] = self.driver
            payload["interface"] = self.driver
        if self.model:
            payload["model"] = self.model
        if self.capabilities:
            payload["capabilities"] = self.capabilities
        return payload


class ScannerBackend(Protocol):
    name: str

    def list_devices(self) -> list[ScannerDevice]:
        ...

    def scan_to_pdf(self, device: str, output_path: str) -> None:
        ...


def discovery_entry(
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
