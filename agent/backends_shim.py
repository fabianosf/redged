"""Carrega o pacote `core.scanner_backends` do RedGED SEM Django.

O agente reutiliza exatamente o mesmo codigo de scanner do servidor
(SANE, eSCL nativo, NAPS2). Os backends dependem apenas de funcoes de
configuracao em `core.integration_service`; aqui elas sao substituidas por
leituras de variaveis de ambiente.

Onde o codigo e procurado (nesta ordem):
  1. $AGENT_BACKEND_DIR   (pasta que contem core/scanner_backends)
  2. <PyInstaller>/vendor (executavel congelado: sys._MEIPASS/vendor)
  3. <agente>/vendor      (copia criada pelos instaladores .zip)
  4. <repo>/backend       (execucao direta a partir do repositorio)
"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_backend_dir() -> Path:
    candidates = []
    explicit = os.environ.get("AGENT_BACKEND_DIR", "").strip()
    if explicit:
        candidates.append(Path(explicit))
    frozen_root = getattr(sys, "_MEIPASS", "")
    if frozen_root:
        candidates.append(Path(frozen_root) / "vendor")
    candidates.extend([HERE / "vendor", HERE.parent / "backend"])
    for candidate in candidates:
        if (candidate / "core" / "scanner_backends" / "registry.py").is_file():
            return candidate
    raise RuntimeError(
        "Codigo dos scanners nao encontrado. Rode o instalador (copia para "
        "agent/vendor) ou defina AGENT_BACKEND_DIR."
    )


def _split_list(raw: str) -> list[str]:
    items: list[str] = []
    for part in raw.replace("\n", ",").replace(";", ",").split(","):
        value = part.strip()
        if value and value not in items:
            items.append(value)
    return items


class _EnvConfig:
    """Substitui IntegrationConfig: tudo vem do ambiente do agente."""

    scanner_backend = ""
    naps2_console_path = ""
    scanimage_bin = ""
    default_scanner_device = ""
    escl_manual_urls = ""
    escl_network_hosts = ""

    def __init__(self) -> None:
        self.scanner_backend = os.environ.get("REDGED_SCANNER_BACKEND", "auto")
        self.naps2_console_path = os.environ.get("REDGED_NAPS2_CONSOLE", "")
        self.scanimage_bin = os.environ.get("REDGED_SCANIMAGE_BIN", "")
        self.escl_manual_urls = os.environ.get("REDGED_ESCL_MANUAL_URLS", "")
        self.escl_network_hosts = os.environ.get("REDGED_ESCL_NETWORK_HOSTS", "")


def _build_integration_stub() -> types.ModuleType:
    stub = types.ModuleType("core.integration_service")
    stub.get_integration_config = lambda: _EnvConfig()  # type: ignore[attr-defined]
    stub.get_scanimage_bin = (  # type: ignore[attr-defined]
        lambda: os.environ.get("REDGED_SCANIMAGE_BIN", "scanimage").strip() or "scanimage"
    )
    stub.get_escl_manual_urls = (  # type: ignore[attr-defined]
        lambda: _split_list(os.environ.get("REDGED_ESCL_MANUAL_URLS", ""))
    )
    stub.get_escl_network_hosts = (  # type: ignore[attr-defined]
        lambda: _split_list(os.environ.get("REDGED_ESCL_NETWORK_HOSTS", ""))
    )
    stub.get_default_scanner_device = (  # type: ignore[attr-defined]
        lambda: os.environ.get("REDGED_DEFAULT_SCANNER_DEVICE", "").strip()
    )
    return stub


def _build_subprocess_win_stub() -> types.ModuleType:
    """Equivalente a core.subprocess_win (nem todo pacote vendor inclui esse modulo)."""
    import subprocess

    stub = types.ModuleType("core.subprocess_win")

    def subprocess_run_kwargs() -> dict:
        if sys.platform == "win32":
            return {"creationflags": subprocess.CREATE_NO_WINDOW}
        return {}

    stub.subprocess_run_kwargs = subprocess_run_kwargs  # type: ignore[attr-defined]
    return stub


def load_registry():
    """Devolve o modulo `core.scanner_backends.registry` pronto para uso."""
    if "core.scanner_backends.registry" in sys.modules:
        # Ja carregado (ex.: dentro do Django ou em testes): reutiliza.
        return sys.modules["core.scanner_backends.registry"]
    backend_dir = find_backend_dir()
    core_pkg = types.ModuleType("core")
    core_pkg.__path__ = [str(backend_dir / "core")]  # type: ignore[attr-defined]
    sys.modules.setdefault("core", core_pkg)
    sys.modules.setdefault("core.integration_service", _build_integration_stub())
    if not (backend_dir / "core" / "subprocess_win.py").is_file():
        sys.modules.setdefault("core.subprocess_win", _build_subprocess_win_stub())
    from core.scanner_backends import registry  # noqa: WPS433

    return registry
