"""Backend SANE (Linux): USB, sane-airscan (eSCL/WSD), saned (`net:`), drivers vendor.

Requer `sane-utils` (scanimage). Para multifuncionais de rede instale tambem
`sane-airscan`; para scanners USB confira as regras udev (grupo scanner/lp).
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from core.integration_service import get_scanimage_bin

from .base import ScannerDevice
from .pdf_utils import image_file_to_pdf, write_numbered_pdfs

LIST_TIMEOUT = 20
LIST_TIMEOUT_DEEP = 40
HELP_TIMEOUT = 15
BATCH_TIMEOUT = 900
SCAN_TIMEOUT = 180
CAPS_CACHE_SECONDS = 300
BATCH_FORMATS = ("tiff", "png", "jpeg")
SANE_NO_DOCS_EXIT = 7  # SANE_STATUS_NO_DOCS: alimentador esvaziou (fim normal do lote)

# "device `name' is a Vendor Model type" (en) / "dispositivo `name' e um ..." (pt)
_DEVICE_LINE = re.compile(
    r"^\s*(?:device|dispositivo)\s+[`'\"](?P<device>.+?)['\"]\s+"
    r"(?:is a|is an|e um|e uma|es un|es una)\s+(?P<description>.+?)\s*$",
    re.IGNORECASE,
)
_NETWORK_PREFIXES = ("net:", "airscan:", "escl:", "wsd", "dsseries:net")
_NETWORK_HINTS = ("ip=", "/net/", "network", "wsd", "airscan", "escl")

_caps_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}


def _scanimage_command(*args: str) -> list[str]:
    return [get_scanimage_bin(), *args]


def strip_device_prefix(device: str) -> str:
    value = (device or "").strip()
    if value.lower().startswith("sane:"):
        value = value[len("sane:"):]
    return value


def infer_sane_source(device: str, description: str = "") -> str:
    name = (device or "").strip().lower()
    desc = (description or "").lower()
    if name.startswith(_NETWORK_PREFIXES):
        return "network"
    if name.startswith("hpaio:") and "/net/" in name:
        return "network"
    if any(hint in desc for hint in ("ip=", "network", "wsd")):
        return "network"
    return "local"


def _parse_scanner_output(output: str) -> list[ScannerDevice]:
    scanners: list[ScannerDevice] = []
    seen: set[str] = set()
    for line in (output or "").splitlines():
        match = _DEVICE_LINE.match(line)
        if not match:
            continue
        device = match.group("device").strip()
        description = match.group("description").strip()
        if not device or device in seen:
            continue
        seen.add(device)
        scanners.append(
            ScannerDevice(
                device=device,
                description=description,
                backend="sane",
                driver="sane",
                source=infer_sane_source(device, description),
                model=description,
            )
        )
    return scanners


def _parse_option_values(help_text: str, option: str) -> list[str]:
    """Extrai valores de `--source ADF|Flatbed [Flatbed]` do --help do scanimage."""
    match = re.search(
        r"^\s*--%s(?:=|\s+)([^\[\n]+?)(?:\s*\[[^\]\n]*\])?\s*$" % re.escape(option),
        help_text or "",
        re.MULTILINE,
    )
    if not match:
        return []
    raw = match.group(1).strip()
    return [item.strip() for item in raw.split("|") if item.strip()]


def _parse_resolutions(values: list[str]) -> list[int]:
    resolutions: list[int] = []
    for value in values:
        cleaned = value.lower().replace("dpi", "").strip()
        if ".." in cleaned:
            low_raw, high_raw = cleaned.split("..", 1)
            digits_low = re.sub(r"[^\d]", "", low_raw)
            digits_high = re.sub(r"[^\d]", "", high_raw.split("(")[0])
            if digits_low and digits_high:
                low, high = int(digits_low), int(digits_high)
                for standard in (75, 100, 150, 200, 300, 400, 600, 1200):
                    if low <= standard <= high and standard not in resolutions:
                        resolutions.append(standard)
            continue
        digits = re.sub(r"[^\d]", "", cleaned)
        if digits and int(digits) not in resolutions:
            resolutions.append(int(digits))
    return sorted(resolutions)


def parse_help_capabilities(help_text: str) -> dict[str, Any]:
    sources = _parse_option_values(help_text, "source")
    lowered = [item.lower() for item in sources]
    has_adf = any(("adf" in item or "feeder" in item) for item in lowered)
    has_duplex = any("duplex" in item for item in lowered)
    has_flatbed = any(
        ("flat" in item or "platen" in item or "glass" in item) for item in lowered
    )
    return {
        "adf": has_adf,
        "duplex": has_duplex,
        "platen": has_flatbed or not sources,
        "sources": sources,
        "resolutions": _parse_resolutions(_parse_option_values(help_text, "resolution")),
    }


def map_source_option(sources: list[str], source: str) -> str | None:
    """Traduz feeder/duplex/glass para o valor de --source do driver."""
    if not sources:
        return None
    lowered = [(item, item.lower()) for item in sources]

    def first(predicate) -> str | None:
        for original, low in lowered:
            if predicate(low):
                return original
        return None

    if source == "glass":
        return first(lambda v: "flat" in v or "platen" in v or "glass" in v)
    if source == "duplex":
        return first(lambda v: "duplex" in v and ("adf" in v or "feeder" in v)) or first(
            lambda v: "duplex" in v
        )
    return first(
        lambda v: ("adf" in v or "feeder" in v) and "duplex" not in v
    ) or first(lambda v: "adf" in v or "feeder" in v)


def _run(args: list[str], *, timeout: float) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            "O comando scanimage (SANE) nao esta instalado ou nao esta no PATH. "
            "No Linux: sudo apt install sane-utils sane-airscan. "
            "No Windows, instale NAPS2 e use REDGED_SCANNER_BACKEND=naps2 ou auto."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("A operacao com o scanner excedeu o tempo limite.") from error


def _validate_device(device: str) -> str:
    value = strip_device_prefix(device)
    if not value or len(value) > 512 or "\x00" in value or value.startswith("-"):
        raise ValueError("Scanner invalido.")
    return value


def _help_text(device: str) -> str:
    result = _run(
        _scanimage_command("--device-name=%s" % device, "--help"),
        timeout=HELP_TIMEOUT,
    )
    return "%s\n%s" % (result.stdout, result.stderr)


def device_capabilities(device: str, *, use_cache: bool = True) -> dict[str, Any] | None:
    value = strip_device_prefix(device)
    now = time.monotonic()
    cached = _caps_cache.get(value)
    if use_cache and cached and now - cached[0] < CAPS_CACHE_SECONDS:
        return cached[1]
    try:
        caps = parse_help_capabilities(_help_text(value))
    except (RuntimeError, ValueError):
        caps = None
    _caps_cache[value] = (now, caps)
    return caps


def _batch_format() -> str:
    value = os.environ.get("REDGED_SANE_BATCH_FORMAT", "tiff").strip().lower()
    return value if value in BATCH_FORMATS else "tiff"


_EXTENSIONS = {"tiff": "tif", "png": "png", "jpeg": "jpg"}


class SaneScannerBackend:
    name = "sane"

    def _attach_capabilities(self, devices: list[ScannerDevice]) -> list[ScannerDevice]:
        if os.environ.get("REDGED_SANE_PROBE_CAPS", "1").strip() in ("0", "false", "no"):
            return devices
        if not devices:
            return devices
        with ThreadPoolExecutor(max_workers=min(6, len(devices))) as pool:
            caps_list = list(pool.map(lambda item: device_capabilities(item.device), devices))
        enriched: list[ScannerDevice] = []
        for item, caps in zip(devices, caps_list):
            if caps:
                public = {
                    key: caps[key]
                    for key in ("adf", "duplex", "platen", "resolutions")
                    if key in caps
                }
                item = ScannerDevice(
                    device=item.device,
                    description=item.description,
                    backend=item.backend,
                    driver=item.driver,
                    source=item.source,
                    model=item.model,
                    capabilities=public,
                )
            enriched.append(item)
        return enriched

    def list_devices(
        self, deep_network: bool = False, force_mdns: bool = False
    ) -> list[ScannerDevice]:
        timeout = LIST_TIMEOUT_DEEP if deep_network else LIST_TIMEOUT
        # -L (= --list-devices) e a forma mais portavel entre versoes do sane-utils.
        result = _run(_scanimage_command("-L"), timeout=timeout)
        output = "%s\n%s" % (result.stdout, result.stderr)
        return self._attach_capabilities(_parse_scanner_output(output))

    def scan_to_pdf(self, device: str, output_path: str) -> None:
        name = _validate_device(device)
        fmt = _batch_format()
        with tempfile.TemporaryDirectory(prefix="redged-sane-") as tmp:
            image_path = Path(tmp) / ("page.%s" % _EXTENSIONS[fmt])
            result = _run(
                _scanimage_command(
                    "--device-name=%s" % name,
                    "--format=%s" % fmt,
                    "--output-file=%s" % image_path,
                ),
                timeout=SCAN_TIMEOUT,
            )
            if result.returncode or not image_path.is_file():
                raise RuntimeError(
                    (result.stderr or "O scanner nao concluiu a digitalizacao.").strip()[:1000]
                )
            Path(output_path).write_bytes(image_file_to_pdf(image_path))

    def scan_batch_split_pdf(
        self,
        device: str,
        output_dir: str,
        *,
        source: str = "feeder",
        dpi: int = 200,
    ) -> list[str]:
        name = _validate_device(device)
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

        caps = parse_help_capabilities(_help_text(name))
        sources = caps.get("sources") or []
        source_value = map_source_option(sources, source_key)
        if sources and source_value is None:
            labels = {
                "feeder": "alimentador automatico (ADF)",
                "duplex": "ADF frente e verso",
                "glass": "vidro (flatbed)",
            }
            raise RuntimeError(
                "Este scanner nao oferece %s. Fontes disponiveis: %s."
                % (labels[source_key], ", ".join(sources))
            )

        fmt = _batch_format()
        extension = _EXTENSIONS[fmt]
        with tempfile.TemporaryDirectory(prefix="redged-sane-batch-") as tmp:
            pattern = str(Path(tmp) / ("page-%03d." + extension))
            args = ["--device-name=%s" % name]
            if source_value:
                args.append("--source=%s" % source_value)
            if caps.get("resolutions") or not sources:
                args.append("--resolution=%d" % dpi_value)
            args.extend(
                [
                    "--format=%s" % fmt,
                    "--batch=%s" % pattern,
                    "--batch-start=1",
                ]
            )
            if source_key == "glass":
                # vidro: uma unica pagina por acionamento
                args.append("--batch-count=1")
            result = _run(_scanimage_command(*args), timeout=BATCH_TIMEOUT)

            images = sorted(Path(tmp).glob("page-*.%s" % extension))
            # exit 7 (NO_DOCS) e o fim normal do ADF; so e erro se nada foi gerado
            if not images:
                message = (
                    result.stderr or result.stdout or "Nenhuma pagina digitalizada."
                ).strip()
                raise RuntimeError(message[:1000] or "Nenhuma pagina digitalizada.")

            documents = [
                image_file_to_pdf(image, dpi=dpi_value)
                for image in images
                if image.stat().st_size > 0
            ]
        if not documents:
            raise RuntimeError("Nenhuma pagina digitalizada.")
        return write_numbered_pdfs(documents, out_dir)
