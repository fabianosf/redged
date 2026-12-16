"""Deteccao e impressao em impressoras locais (Windows / Linux-CUPS).

`detect_printing()` devolve tudo o que o posto enxerga:
  * printers  - filas/impressoras instaladas no sistema (com padrao, status, tipo de conexao);
  * hardware  - dispositivos fisicos ligados (USB/Bluetooth) mesmo SEM driver/fila instalada;
  * warnings  - avisos em portugues (ex.: impressora USB conectada sem driver, CUPS parado).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote


def stable_device_id(kind: str, name: str, driver: str = "") -> str:
    raw = "%s|%s|%s" % (kind, name, driver)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


_VIRTUAL_RE = re.compile(
    r"(print to pdf|\bpdf\b|\bxps\b|onenote|\bfax\b|send to|enviar para|cups-pdf|"
    r"microsoft print|document writer|snagit|virtual)",
    re.IGNORECASE,
)


def _connection_from_port(port: str) -> str:
    upper = (port or "").upper()
    if upper.startswith("USB") or upper.startswith("COM") or upper.startswith("/DEV/USB"):
        return "usb"
    if not port or upper in ("LPT1:", "FILE:", "PORTPROMPT:"):
        return "unknown"
    if upper.startswith("IP_") or upper.startswith("WSD") or "." in port:
        return "network"
    return "local"


def _connection_from_uri(uri: str) -> str:
    lowered = (uri or "").lower()
    if lowered.startswith("usb:") or lowered.startswith("hp:/usb") or "/dev/usb" in lowered:
        return "usb"
    if lowered.startswith(("ipp:", "ipps:", "http:", "https:", "socket:", "lpd:", "dnssd:", "smb:")):
        return "network"
    if lowered.startswith(("cups-pdf:", "file:", "implicitclass:")):
        return "virtual"
    if lowered.startswith(("parallel:", "serial:", "hal:")):
        return "local"
    return "unknown"


def _is_virtual(name: str, driver: str = "", port: str = "", connection: str = "") -> bool:
    if connection == "virtual":
        return True
    upper_port = (port or "").upper()
    if upper_port in ("PORTPROMPT:", "FILE:", "NUL:") or upper_port.startswith("XPSPORT"):
        return True
    return bool(_VIRTUAL_RE.search("%s %s" % (name, driver)))


def _printer_record(
    name: str,
    *,
    driver: str = "",
    port: str = "",
    connection: str = "",
    is_default: bool = False,
    status: str = "unknown",
    uri: str = "",
) -> dict[str, Any]:
    conn = connection or _connection_from_port(port)
    return {
        "kind": "printer",
        "device_id": stable_device_id("printer", name, driver),
        "device": name,
        "description": name,
        "label": name,
        "driver": driver or "system",
        "port": port,
        "uri": uri,
        "connection": conn,
        "is_default": is_default,
        "status": status,
        "virtual": _is_virtual(name, driver, port, conn),
        "location": "workstation",
        "source": "local",
    }


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _hardware_has_queue(label: str, printers: list[dict[str, Any]], uri_hint: str = "") -> bool:
    keys = [key for key in (_norm(label), _norm(uri_hint)) if len(key) >= 4]
    if not keys:
        return False
    haystacks = []
    for item in printers:
        haystacks.append(_norm(item.get("device", "")))
        haystacks.append(_norm(item.get("driver", "")))
        haystacks.append(_norm(unquote(item.get("uri", ""))))
    return any(
        key in hay or hay in key
        for key in keys
        for hay in haystacks
        if len(hay) >= 4
    )


def _run(args: list[str], timeout: int = 20) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=False,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _powershell_exe() -> str:
    """powershell.exe (Windows PowerShell 5) ou pwsh (PowerShell 7+)."""
    for name in ("powershell", "powershell.exe", "pwsh", "pwsh.exe"):
        path = shutil.which(name)
        if path:
            return path
    return "powershell"


# --------------------------------------------------------------------------- #
# API publica
# --------------------------------------------------------------------------- #


def detect_printing() -> dict[str, Any]:
    """Impressoras instaladas + hardware ligado + avisos (Windows ou Linux/CUPS)."""
    if sys.platform == "win32":
        result = _detect_windows()
    else:
        result = _detect_linux()
    printers = result["printers"]
    hardware = result["hardware"]
    warnings = result["warnings"]
    for item in hardware:
        if item.get("kind") != "printer":
            continue
        item["has_queue"] = _hardware_has_queue(
            item.get("label", ""), printers, item.get("uri_hint", "")
        )
        if item.get("needs_driver") or (not item["has_queue"] and not item.get("driver_ok", False)):
            item["needs_driver"] = True
            warnings.append(
                "Impressora %s detectada, mas sem driver/fila instalada neste computador. "
                "Instale o driver do fabricante." % item.get("label", "USB")
            )
    default = next((p["device"] for p in printers if p.get("is_default")), "")
    return {
        "printers": printers,
        "printer_count": len(printers),
        "physical_count": len([item for item in printers if not item.get("virtual")]),
        "default_printer": default,
        "hardware": hardware,
        "warnings": list(dict.fromkeys(warnings)),
        "platform": "windows" if sys.platform == "win32" else "linux",
    }


def list_printers(*, local_usb_only: bool = False) -> list[dict[str, Any]]:
    items = detect_printing()["printers"]
    if local_usb_only:
        return [item for item in items if item.get("connection") == "usb"]
    return items


# --------------------------------------------------------------------------- #
# Windows
# --------------------------------------------------------------------------- #

# Cadeia multi-versao: CIM (Win8+) -> WMI legado -> Get-Printer (PrintManagement).
# Get-PnpDevice so se o cmdlet existir (Win8+); filas nao dependem disso.
_WIN_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

function Convert-RedgedPrinterRow {
  param($Obj, [string]$Source)
  $name = [string]$Obj.Name
  if (-not $name) { return $null }
  $port = [string]($Obj.PortName)
  $driver = [string]($Obj.DriverName)
  $default = $false
  if ($null -ne $Obj.Default) { $default = [bool]$Obj.Default }
  $offline = $false
  if ($null -ne $Obj.WorkOffline) { $offline = [bool]$Obj.WorkOffline }
  $status = 0
  if ($null -ne $Obj.PrinterStatus) {
    try { $status = [int]$Obj.PrinterStatus } catch {
      $ps = [string]$Obj.PrinterStatus
      if ($ps -match 'Offline|Error') { $offline = $true }
      elseif ($ps -match 'Printing') { $status = 4 }
      elseif ($ps -match 'Idle|Normal|Ready') { $status = 3 }
    }
  }
  [pscustomobject]@{
    Name = $name; PortName = $port; DriverName = $driver;
    Default = $default; Offline = $offline; Status = $status; Source = $Source
  }
}

$printers = @()
$cim = @(Get-CimInstance -ClassName Win32_Printer -ErrorAction SilentlyContinue)
if ($cim.Count -gt 0) {
  $printers = @($cim | ForEach-Object { Convert-RedgedPrinterRow $_ 'cim' } | Where-Object { $_ })
}
if ($printers.Count -eq 0) {
  $wmi = @(Get-WmiObject -Class Win32_Printer -ErrorAction SilentlyContinue)
  if ($wmi.Count -gt 0) {
    $printers = @($wmi | ForEach-Object { Convert-RedgedPrinterRow $_ 'wmi' } | Where-Object { $_ })
  }
}
if ($printers.Count -eq 0 -and (Get-Command Get-Printer -ErrorAction SilentlyContinue)) {
  $gp = @(Get-Printer -ErrorAction SilentlyContinue)
  if ($gp.Count -gt 0) {
    $printers = @($gp | ForEach-Object { Convert-RedgedPrinterRow $_ 'get-printer' } | Where-Object { $_ })
  }
}

$hardware = @()
$pnpAvailable = $false
if (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue) {
  $pnpAvailable = $true
  $hardware = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
    ($_.Class -in 'Printer', 'Image', 'Scanner') -and ($_.InstanceId -match '^(USB|USBPRINT|BTH|LPTENUM|1394)')
  } | ForEach-Object {
    [pscustomobject]@{ Name = $_.FriendlyName; Class = [string]$_.Class; Status = [string]$_.Status;
      InstanceId = $_.InstanceId; Manufacturer = $_.Manufacturer }
  })
}

[pscustomobject]@{
  printers = $printers
  hardware = $hardware
  pnp_available = $pnpAvailable
} | ConvertTo-Json -Compress -Depth 4
"""

_WIN_STATUS = {3: "ready", 4: "printing", 5: "ready", 6: "error", 7: "offline"}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _parse_windows_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Converte JSON do script PowerShell em printers/hardware/warnings (testavel)."""
    result: dict[str, Any] = {"printers": [], "hardware": [], "warnings": []}
    for row in _as_list(payload.get("printers")):
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        if not name:
            continue
        port = str(row.get("PortName") or "").strip()
        driver = str(row.get("DriverName") or "").strip()
        try:
            status_code = int(row.get("Status") or 0)
        except (TypeError, ValueError):
            status_code = 0
        status = _WIN_STATUS.get(status_code, "unknown")
        if row.get("Offline"):
            status = "offline"
        result["printers"].append(
            _printer_record(
                name,
                driver=driver,
                port=port,
                is_default=bool(row.get("Default")),
                status=status,
            )
        )

    for row in _as_list(payload.get("hardware")):
        if not isinstance(row, dict):
            continue
        label = str(row.get("Name") or "").strip()
        if not label:
            continue
        klass = str(row.get("Class") or "").lower()
        instance = str(row.get("InstanceId") or "")
        connection = "bluetooth" if instance.upper().startswith("BTH") else "usb"
        driver_ok = str(row.get("Status") or "").upper() == "OK"
        result["hardware"].append(
            {
                "kind": "printer" if klass == "printer" else "scanner",
                "label": label,
                "manufacturer": str(row.get("Manufacturer") or ""),
                "connection": connection,
                "driver_ok": driver_ok,
                "needs_driver": not driver_ok,
                "instance_id": instance,
            }
        )

    if payload.get("pnp_available") is False and not result["warnings"]:
        result["warnings"].append(
            "Enumeracao PnP de hardware USB indisponivel neste Windows; "
            "as filas de impressao instaladas continuam listadas."
        )
    return result


def _detect_windows() -> dict[str, Any]:
    result: dict[str, Any] = {"printers": [], "hardware": [], "warnings": []}
    ps = _powershell_exe()
    completed = _run(
        [ps, "-NoProfile", "-NonInteractive", "-Command", _WIN_SCRIPT], timeout=45
    )
    if completed is None or not (completed.stdout or "").strip():
        result["warnings"].append(
            "Nao foi possivel consultar impressoras (PowerShell/Spooler indisponivel?)."
        )
        return result
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        result["warnings"].append("Resposta invalida ao listar impressoras do Windows.")
        return result
    if not isinstance(payload, dict):
        result["warnings"].append("Resposta invalida ao listar impressoras do Windows.")
        return result
    return _parse_windows_payload(payload)


# --------------------------------------------------------------------------- #
# Linux (CUPS + /sys/bus/usb)
# --------------------------------------------------------------------------- #


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _linux_usb_hardware() -> list[dict[str, Any]]:
    """Dispositivos USB de impressao (classe 07) e imagem (classe 06) via sysfs (sem processos)."""
    root = Path("/sys/bus/usb/devices")
    found: dict[str, dict[str, Any]] = {}
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    for iface in entries:
        if ":" not in iface.name:
            continue
        klass = _read_text(iface / "bInterfaceClass")
        if klass not in ("07", "06"):
            continue
        device_dir = root / iface.name.split(":", 1)[0]
        if str(device_dir) in found:
            continue
        manufacturer = _read_text(device_dir / "manufacturer")
        product = _read_text(device_dir / "product")
        vid = _read_text(device_dir / "idVendor")
        pid = _read_text(device_dir / "idProduct")
        label = " ".join(part for part in (manufacturer, product) if part) or "USB %s:%s" % (vid, pid)
        found[str(device_dir)] = {
            "kind": "printer" if klass == "07" else "scanner",
            "label": label,
            "manufacturer": manufacturer,
            "connection": "usb",
            "driver_ok": False,
            "needs_driver": False,
            "uri_hint": product,
            "instance_id": "%s:%s" % (vid, pid),
        }
    return list(found.values())


def _detect_linux() -> dict[str, Any]:
    result: dict[str, Any] = {"printers": [], "hardware": _linux_usb_hardware(), "warnings": []}
    printers: list[dict[str, Any]] = result["printers"]

    if shutil.which("lpstat") is None:
        if any(item["kind"] == "printer" for item in result["hardware"]):
            result["warnings"].append(
                "Impressora USB conectada, mas o CUPS nao esta instalado. "
                "Instale com: sudo apt install cups cups-client"
            )
        else:
            result["warnings"].append(
                "CUPS nao encontrado neste computador (comando lpstat ausente). "
                "Instale com: sudo apt install cups cups-client"
            )
        return result

    uris: dict[str, str] = {}
    devices = _run(["lpstat", "-v"], timeout=10)
    if devices is not None:
        for line in (devices.stdout or "").splitlines():
            match = re.match(r"^(?:device for|dispositivo para)\s+(\S+):\s*(.+)$", line.strip(), re.I)
            if match:
                uris[match.group(1)] = match.group(2).strip()

    states: dict[str, str] = {}
    listing = _run(["lpstat", "-p"], timeout=10)
    if listing is None or (listing.returncode != 0 and not (listing.stdout or "").strip()):
        detail = ((listing.stderr if listing else "") or "").strip()
        # Sem filas ainda nao e erro fatal se -v listou dispositivos.
        if detail and "No destinations" not in detail and "nenhum destino" not in detail.lower():
            if not uris:
                result["warnings"].append(
                    "Servico de impressao (CUPS) indisponivel: %s" % detail.splitlines()[0]
                )
    else:
        for line in (listing.stdout or "").splitlines():
            match = re.match(r"^(?:printer|impressora)\s+(\S+)\s+(.*)$", line.strip(), re.I)
            if not match:
                continue
            rest = match.group(2).lower()
            if "disabled" in rest or "desativad" in rest:
                states[match.group(1)] = "offline"
            elif "printing" in rest or "imprimindo" in rest:
                states[match.group(1)] = "printing"
            else:
                states[match.group(1)] = "ready"

    # Fallback: lpstat -a (aceitas) quando -p veio vazio mas ha filas.
    if not states and not uris:
        accepted = _run(["lpstat", "-a"], timeout=10)
        if accepted is not None:
            for line in (accepted.stdout or "").splitlines():
                match = re.match(r"^(\S+)\s+", line.strip())
                if match and match.group(1).lower() not in ("destination", "destino"):
                    states[match.group(1)] = "ready"

    default_name = ""
    default = _run(["lpstat", "-d"], timeout=10)
    if default is not None:
        text = (default.stdout or "").strip()
        lowered = text.lower()
        if "no system default" not in lowered and "nenhuma" not in lowered:
            match = re.search(r":\s*(\S+)\s*$", text)
            if match:
                default_name = match.group(1)

    for name in sorted(set(states) | set(uris)):
        uri = uris.get(name, "")
        conn = _connection_from_uri(uri)
        printers.append(
            _printer_record(
                name,
                driver="cups",
                port=uri or "cups",
                connection=conn,
                is_default=(name == default_name),
                status=states.get(name, "unknown" if not uri else "ready"),
                uri=uri,
            )
        )

    if not printers and result["hardware"]:
        if any(item["kind"] == "printer" for item in result["hardware"]):
            result["warnings"].append(
                "Hardware de impressao USB visto, mas nenhuma fila CUPS. "
                "Configure a impressora em Configuracoes do sistema ou: sudo system-config-printer"
            )
    return result


# --------------------------------------------------------------------------- #
# Impressao
# --------------------------------------------------------------------------- #


def print_pdf(printer: str, pdf_bytes: bytes, *, copies: int = 1) -> None:
    name = (printer or "").strip()
    if not name:
        raise ValueError("Informe a impressora.")
    if not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("Arquivo nao parece ser um PDF valido.")
    count = max(1, min(int(copies or 1), 99))
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
        handle.write(pdf_bytes)
        path = Path(handle.name)
    try:
        if sys.platform == "win32":
            _print_pdf_windows(name, path, copies=count)
        else:
            _print_pdf_cups(name, path, copies=count)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _sumatra_path() -> Path | None:
    override = os.environ.get("REDGED_SUMATRA", "").strip()
    candidates = [
        override,
        r"C:\Program Files\SumatraPDF\SumatraPDF.exe",
        r"C:\Program Files (x86)\SumatraPDF\SumatraPDF.exe",
    ]
    for item in candidates:
        if item and Path(item).is_file():
            return Path(item)
    return None


def _print_pdf_windows(printer: str, pdf_path: Path, *, copies: int) -> None:
    sumatra = _sumatra_path()
    if sumatra:
        for _index in range(copies):
            completed = subprocess.run(
                [
                    str(sumatra),
                    "-print-to",
                    printer,
                    "-silent",
                    str(pdf_path),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "").strip()
                raise RuntimeError(detail or "Falha ao imprimir com SumatraPDF.")
        return
    ps = (
        "$printer = %s; $file = %s; "
        "Start-Process -FilePath $file -Verb PrintTo -ArgumentList $printer -Wait"
    ) % (json.dumps(printer), json.dumps(str(pdf_path)))
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(
            detail
            or "Falha ao imprimir. Instale SumatraPDF ou defina REDGED_SUMATRA."
        )
    if copies > 1:
        for _extra in range(copies - 1):
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )


def _print_pdf_cups(printer: str, pdf_path: Path, *, copies: int) -> None:
    if shutil.which("lp") is None:
        raise RuntimeError("Comando lp nao encontrado (instale CUPS).")
    args = ["lp", "-d", printer, "-n", str(copies), str(pdf_path)]
    completed = subprocess.run(
        args, capture_output=True, text=True, timeout=180, check=False
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(detail or "Falha ao imprimir via CUPS.")
