"""Cliente eSCL (AirScan / Mopria) em Python puro.

Nao depende de NAPS2 nem de SANE: fala HTTP direto com o multifuncional.
Funciona em Linux, Windows e macOS para qualquer equipamento que anuncie
eSCL (a grande maioria dos MFPs de rede desde ~2015).

Fluxo de digitalizacao:
  1. GET  {base}/ScannerCapabilities  -> fontes (Platen/ADF), duplex, DPI, formatos
  2. POST {base}/ScanJobs             -> 201 + Location do job
  3. GET  {job}/NextDocument          -> 200 (uma imagem/PDF por folha)
                                         ate retornar 404 (fim do ADF)
"""

from __future__ import annotations

import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from core.integration_service import get_escl_manual_urls, get_escl_network_hosts

from .base import ScannerDevice, discovery_entry
from .discovery_network_cache import (
    clear_network_cache,
    get_network_cache,
    is_network_scan_running,
    network_scan_lock,
    store_network_cache,
)
from .escl_probe import (
    discover_on_subnets_ex,
    escl_mdns_enabled,
    escl_mdns_timeout,
    escl_subnet_probe_enabled,
    hosts_to_escl_urls,
    normalize_escl_url,
    should_probe_subnet,
)
from .pdf_utils import (
    image_bytes_to_pdf,
    merge_pdf_bytes,
    split_pdf_pages,
    write_numbered_pdfs,
)

DEVICE_PREFIX = "escl:"
MDNS_SERVICE_TYPES = ("_uscan._tcp.local.", "_uscans._tcp.local.", "_scanner._tcp.local.")
MDNS_MAX_WAIT = 8.0
MAX_PAGES = 500

NS_SCAN = "http://schemas.hp.com/imaging/escl/2011/05/03"
NS_PWG = "http://www.pwg.org/schemas/2010/12/sm"


class EsclError(RuntimeError):
    """Erro de comunicacao/operacao eSCL."""


@dataclass
class EsclCapabilities:
    make_and_model: str = ""
    uuid: str = ""
    platen: bool = False
    feeder: bool = False
    duplex: bool = False
    resolutions: list[int] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    color_modes: list[str] = field(default_factory=list)
    max_width: int = 0
    max_height: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "adf": self.feeder,
            "duplex": self.duplex,
            "platen": self.platen,
            "resolutions": self.resolutions,
            "formats": self.formats,
        }


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _http(
    method: str,
    url: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, str], bytes]:
    request_headers = {"User-Agent": "RedGED-eSCL/1.0"}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(
        url, data=body, headers=request_headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as resp:
            return (
                resp.status,
                {key.lower(): value for key, value in resp.headers.items()},
                resp.read(),
            )
    except urllib.error.HTTPError as error:
        data = b""
        try:
            data = error.read()
        except OSError:
            pass
        return (
            error.code,
            {key.lower(): value for key, value in (error.headers or {}).items()},
            data,
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise EsclError("Falha de rede com o scanner eSCL (%s): %s" % (url, error)) from error


def _join(base: str, path: str) -> str:
    return "%s/%s" % (base.rstrip("/"), path.lstrip("/"))


def device_to_url(device: str) -> str:
    value = (device or "").strip()
    if value.lower().startswith(DEVICE_PREFIX):
        value = value[len(DEVICE_PREFIX):]
    if not value.lower().startswith(("http://", "https://")):
        raise ValueError("Scanner eSCL invalido.")
    return normalize_escl_url(value)


def url_to_device(url: str) -> str:
    return DEVICE_PREFIX + normalize_escl_url(url)


# --------------------------------------------------------------------------- #
# Capabilities
# --------------------------------------------------------------------------- #


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_capabilities(xml_text: str | bytes) -> EsclCapabilities:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as error:
        raise EsclError("ScannerCapabilities invalido: %s" % error) from error
    caps = EsclCapabilities()
    for element in root.iter():
        name = _local(element.tag)
        text = (element.text or "").strip()
        if name == "MakeAndModel" and text and not caps.make_and_model:
            caps.make_and_model = text
        elif name == "UUID" and text and not caps.uuid:
            caps.uuid = text
        elif name == "Platen":
            caps.platen = True
        elif name == "Adf":
            caps.feeder = True
        elif name == "AdfDuplexInputCaps":
            caps.feeder = True
            caps.duplex = True
        elif name == "AdfSimplexInputCaps":
            caps.feeder = True
        elif name in ("XResolution",) and text.isdigit():
            value = int(text)
            if value not in caps.resolutions:
                caps.resolutions.append(value)
        elif name in ("DocumentFormat", "DocumentFormatExt") and text:
            if text not in caps.formats:
                caps.formats.append(text)
        elif name == "ColorMode" and text and text not in caps.color_modes:
            caps.color_modes.append(text)
        elif name == "MaxWidth" and text.isdigit() and not caps.max_width:
            caps.max_width = int(text)
        elif name == "MaxHeight" and text.isdigit() and not caps.max_height:
            caps.max_height = int(text)
    caps.resolutions.sort()
    return caps


def fetch_capabilities(base_url: str, *, timeout: float = 6.0) -> EsclCapabilities:
    status, _headers, data = _http(
        "GET", _join(base_url, "ScannerCapabilities"), timeout=timeout
    )
    if status != 200:
        raise EsclError(
            "Scanner respondeu HTTP %s em ScannerCapabilities." % status
        )
    return parse_capabilities(data)


# --------------------------------------------------------------------------- #
# Scan
# --------------------------------------------------------------------------- #


def build_scan_settings(
    *,
    input_source: str,
    duplex: bool,
    dpi: int,
    color_mode: str,
    document_format: str,
    width: int = 0,
    height: int = 0,
) -> str:
    region = ""
    if width and height:
        region = (
            "<pwg:ScanRegions><pwg:ScanRegion>"
            "<pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>"
            "<pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset>"
            "<pwg:Width>%d</pwg:Width><pwg:Height>%d</pwg:Height>"
            "</pwg:ScanRegion></pwg:ScanRegions>"
        ) % (width, height)
    duplex_xml = "<scan:Duplex>true</scan:Duplex>" if duplex else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<scan:ScanSettings xmlns:pwg="%s" xmlns:scan="%s">'
        "<pwg:Version>2.0</pwg:Version>"
        "<scan:Intent>Document</scan:Intent>"
        "%s"
        "<pwg:InputSource>%s</pwg:InputSource>"
        "<scan:ColorMode>%s</scan:ColorMode>"
        "<scan:XResolution>%d</scan:XResolution>"
        "<scan:YResolution>%d</scan:YResolution>"
        "<pwg:DocumentFormat>%s</pwg:DocumentFormat>"
        "%s"
        "</scan:ScanSettings>"
    ) % (
        NS_PWG,
        NS_SCAN,
        region,
        escape(input_source),
        escape(color_mode),
        dpi,
        dpi,
        escape(document_format),
        duplex_xml,
    )


def _validate_source_and_dpi(source: str, dpi: int) -> tuple[str, int]:
    source_key = (source or "feeder").strip().lower()
    if source_key not in ("feeder", "glass", "duplex"):
        raise ValueError("Fonte de digitalizacao invalida.")
    try:
        dpi_value = int(dpi)
    except (TypeError, ValueError):
        dpi_value = 200
    if dpi_value < 75 or dpi_value > 1200:
        raise ValueError("DPI invalido.")
    return source_key, dpi_value


def _pick_format(caps: EsclCapabilities) -> str:
    # JPEG primeiro: cada NextDocument = uma folha, converte-se em PDF individual.
    for preferred in ("image/jpeg", "application/pdf"):
        if preferred in caps.formats:
            return preferred
    return caps.formats[0] if caps.formats else "image/jpeg"


def _pick_resolution(caps: EsclCapabilities, dpi: int) -> int:
    if not caps.resolutions or dpi in caps.resolutions:
        return dpi
    return min(caps.resolutions, key=lambda value: abs(value - dpi))


def _pick_color_mode(caps: EsclCapabilities) -> str:
    if not caps.color_modes or "RGB24" in caps.color_modes:
        return "RGB24"
    return caps.color_modes[0]


def _download_documents(
    base_url: str, job_url: str, *, timeout: float, deadline: float
) -> list[tuple[bytes, str]]:
    documents: list[tuple[bytes, str]] = []
    while len(documents) < MAX_PAGES:
        if time.monotonic() > deadline:
            raise EsclError("Tempo limite excedido na digitalizacao eSCL.")
        status, headers, data = _http(
            "GET", _join(job_url, "NextDocument"), timeout=timeout
        )
        if status == 200:
            documents.append((data, headers.get("content-type", "")))
            continue
        if status == 404:
            break  # fim do alimentador/job
        if status == 503:
            time.sleep(1.0)  # scanner ocupado/aquecendo
            continue
        raise EsclError("Scanner respondeu HTTP %s em NextDocument." % status)
    return documents


def _delete_job(job_url: str) -> None:
    try:
        _http("DELETE", job_url, timeout=5.0)
    except EsclError:
        pass


def scan_pages_as_pdfs(
    base_url: str,
    *,
    source: str = "feeder",
    dpi: int = 200,
    timeout: float = 60.0,
    total_timeout: float = 600.0,
    capabilities: EsclCapabilities | None = None,
) -> list[bytes]:
    """Digitaliza e devolve uma lista de PDFs de uma pagina (1 por folha)."""
    source_key, dpi_value = _validate_source_and_dpi(source, dpi)
    base = normalize_escl_url(base_url)
    caps = capabilities or fetch_capabilities(base)

    if source_key == "glass":
        input_source, duplex = "Platen", False
        if not caps.platen and caps.feeder:
            raise EsclError("Este scanner nao possui vidro (Platen); use o ADF.")
    else:
        input_source, duplex = "Feeder", source_key == "duplex"
        if not caps.feeder:
            raise EsclError(
                "Este scanner nao possui alimentador automatico (ADF); "
                "use a opcao de vidro/uma pagina."
            )
        if duplex and not caps.duplex:
            raise EsclError("Este scanner nao suporta digitalizacao frente e verso.")

    document_format = _pick_format(caps)
    settings = build_scan_settings(
        input_source=input_source,
        duplex=duplex,
        dpi=_pick_resolution(caps, dpi_value),
        color_mode=_pick_color_mode(caps),
        document_format=document_format,
        width=caps.max_width,
        height=caps.max_height,
    )
    status, headers, data = _http(
        "POST",
        _join(base, "ScanJobs"),
        body=settings.encode("utf-8"),
        headers={"Content-Type": "text/xml"},
        timeout=timeout,
    )
    if status not in (200, 201):
        detail = data.decode("utf-8", errors="replace")[:200]
        raise EsclError("Scanner recusou o job (HTTP %s). %s" % (status, detail))
    location = headers.get("location", "")
    if not location:
        raise EsclError("Scanner nao informou o endereco do job (Location).")
    job_url = urllib.parse.urljoin(_join(base, "ScanJobs") + "/", location)

    deadline = time.monotonic() + total_timeout
    try:
        documents = _download_documents(
            base, job_url, timeout=timeout, deadline=deadline
        )
    finally:
        _delete_job(job_url)
    if not documents:
        raise EsclError("Nenhuma pagina digitalizada (alimentador vazio?).")

    pdfs: list[bytes] = []
    for payload, content_type in documents:
        kind = content_type.lower()
        if "pdf" in kind or payload[:5] == b"%PDF-":
            pdfs.extend(split_pdf_pages(payload))
        else:
            pdfs.append(image_bytes_to_pdf(payload, dpi=dpi_value))
    return pdfs


# --------------------------------------------------------------------------- #
# Descoberta
# --------------------------------------------------------------------------- #


def mdns_discover_urls(timeout: float) -> list[str]:
    """Descobre scanners eSCL via mDNS/Bonjour (requer pacote `zeroconf`)."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError as error:
        raise EsclError(
            "Pacote zeroconf nao instalado (pip install zeroconf)."
        ) from error

    found: dict[str, str] = {}

    class _Listener(ServiceListener):
        def add_service(self, zc, type_, name):
            self._resolve(zc, type_, name)

        def update_service(self, zc, type_, name):
            self._resolve(zc, type_, name)

        def remove_service(self, zc, type_, name):
            return None

        def _resolve(self, zc, type_, name):
            try:
                info = zc.get_service_info(type_, name, timeout=2000)
            except Exception:
                return
            if not info or not info.port:
                return
            addresses = info.parsed_addresses()
            ipv4 = [item for item in addresses if ":" not in item]
            address = (ipv4 or addresses or [""])[0]
            if not address:
                return
            if ":" in address:
                address = "[%s]" % address
            props = {
                (key.decode() if isinstance(key, bytes) else str(key)): (
                    value.decode("utf-8", "replace")
                    if isinstance(value, bytes)
                    else str(value or "")
                )
                for key, value in (info.properties or {}).items()
            }
            path = (props.get("rs") or "eSCL").strip("/") or "eSCL"
            scheme = "https" if type_.startswith("_uscans") else "http"
            url = normalize_escl_url(
                "%s://%s:%s/%s/" % (scheme, address, info.port, path)
            )
            found.setdefault(url, props.get("ty") or name)

    zeroconf = Zeroconf()
    try:
        listener = _Listener()
        browsers = [
            ServiceBrowser(zeroconf, service_type, listener)
            for service_type in MDNS_SERVICE_TYPES
        ]
        time.sleep(max(1.0, min(timeout, MDNS_MAX_WAIT)))
        for browser in browsers:
            browser.cancel()
    finally:
        zeroconf.close()
    return list(found)


def _describe_url(url: str) -> ScannerDevice:
    host = urllib.parse.urlparse(url).netloc or url
    caps_dict: dict[str, Any] | None = None
    model = ""
    try:
        caps = fetch_capabilities(url, timeout=4.0)
        model = caps.make_and_model
        caps_dict = caps.as_dict()
    except EsclError:
        pass
    label = model or ("eSCL %s" % host)
    return ScannerDevice(
        device=url_to_device(url),
        description="%s (REDE/eSCL)" % label,
        backend="escl",
        driver="escl",
        source="network",
        model=model,
        capabilities=caps_dict,
    )


class EsclNativeScannerBackend:
    name = "escl"

    def _collect_network_urls(
        self,
        add: Any,
        discovery: list[dict[str, Any]],
        *,
        deep_network: bool,
        force_mdns: bool,
    ) -> None:
        """mDNS + varredura de sub-rede (com cache TTL); chamar sob network_scan_lock."""
        cached = get_network_cache()
        if cached is not None:
            add(cached.urls)
            for entry in cached.discovery:
                item = dict(entry)
                item["status"] = "cached"
                discovery.append(item)
            return

        network_cache_entries: list[dict[str, Any]] = []
        mdns_urls: list[str] = []
        subnet_urls: list[str] = []

        run_mdns = force_mdns or escl_mdns_enabled()
        run_subnet = should_probe_subnet(deep_network=deep_network) and (
            escl_subnet_probe_enabled()
        )

        def run_mdns_step() -> tuple[list[str], dict[str, Any]]:
            started = time.monotonic()
            try:
                urls = mdns_discover_urls(escl_mdns_timeout())
                return urls, discovery_entry(
                    "escl_mdns",
                    count=len(urls),
                    duration_ms=int((time.monotonic() - started) * 1000),
                    status="ok",
                )
            except EsclError as error:
                return [], discovery_entry(
                    "escl_mdns",
                    count=0,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    status="error",
                    detail=str(error),
                )

        def run_subnet_step() -> tuple[list[str], dict[str, Any]]:
            started = time.monotonic()
            urls, exceeded = discover_on_subnets_ex()
            return urls, discovery_entry(
                "escl_probe_subnet",
                count=len(urls),
                duration_ms=int((time.monotonic() - started) * 1000),
                status="partial" if exceeded else "ok",
                detail="tempo limite da varredura atingido" if exceeded else "",
            )

        # mDNS e sub-rede em paralelo: o tempo total e o do mais lento, nao a soma.
        jobs: dict[str, Any] = {}
        if run_mdns:
            jobs["mdns"] = run_mdns_step
        else:
            discovery.append(
                discovery_entry(
                    "escl_mdns",
                    count=0,
                    duration_ms=0,
                    status="skipped",
                    detail="REDGED_ESCL_ENABLE_MDNS=0",
                )
            )
        if run_subnet:
            jobs["subnet"] = run_subnet_step
        else:
            discovery.append(
                discovery_entry(
                    "escl_probe_subnet",
                    count=0,
                    duration_ms=0,
                    status="skipped",
                    detail="busca de sub-rede desligada",
                )
            )

        results: dict[str, tuple[list[str], dict[str, Any]]] = {}
        if len(jobs) == 1:
            key, fn = next(iter(jobs.items()))
            results[key] = fn()
        elif jobs:
            with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                futures = {key: pool.submit(fn) for key, fn in jobs.items()}
                for key, future in futures.items():
                    results[key] = future.result()

        if "mdns" in results:
            mdns_urls, entry = results["mdns"]
            add(mdns_urls)
            discovery.append(entry)
            network_cache_entries.append(entry)
        if "subnet" in results:
            subnet_urls, entry = results["subnet"]
            add(subnet_urls)
            discovery.append(entry)
            network_cache_entries.append(entry)

        cache_urls = list(dict.fromkeys(mdns_urls + subnet_urls))
        if cache_urls or network_cache_entries:
            store_network_cache(cache_urls, network_cache_entries)

    def list_devices(
        self,
        deep_network: bool = False,
        force_mdns: bool = False,
        refresh_network: bool = False,
    ) -> tuple[list[ScannerDevice], list[dict[str, Any]]]:
        discovery: list[dict[str, Any]] = []
        urls: list[str] = []

        def add(batch: list[str]) -> None:
            for url in batch:
                canonical = normalize_escl_url(url)
                if canonical not in urls:
                    urls.append(canonical)

        # 1) URLs cadastradas manualmente
        started = time.monotonic()
        manual = [
            normalize_escl_url(item)
            for item in get_escl_manual_urls()
            if item.lower().startswith(("http://", "https://"))
        ]
        add(manual)
        discovery.append(
            discovery_entry(
                "escl_manual",
                count=len(manual),
                duration_ms=int((time.monotonic() - started) * 1000),
                status="ok",
            )
        )

        # 2) IPs/hostnames cadastrados (verifica eSCL em cada um)
        started = time.monotonic()
        hosts = get_escl_network_hosts()
        host_urls = hosts_to_escl_urls(hosts) if hosts else []
        add(host_urls)
        discovery.append(
            discovery_entry(
                "escl_probe_hosts",
                count=len(host_urls),
                duration_ms=int((time.monotonic() - started) * 1000),
                status="ok",
                detail="hosts: %s" % len(hosts) if hosts else "",
            )
        )

        if refresh_network and not is_network_scan_running():
            clear_network_cache()

        # Single-flight: so uma varredura de rede por vez; chamadas concorrentes
        # esperam e reutilizam o cache preenchido pela primeira.
        with network_scan_lock():
            self._collect_network_urls(
                add, discovery, deep_network=deep_network, force_mdns=force_mdns
            )

        devices: list[ScannerDevice] = []
        if urls:
            with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
                devices = list(pool.map(_describe_url, urls))
        return devices, discovery

    # --- operacoes de digitalizacao -------------------------------------- #

    def scan_to_pdf(self, device: str, output_path: str) -> None:
        base = device_to_url(device)
        caps = fetch_capabilities(base)
        source = "glass" if caps.platen else "feeder"
        pages = scan_pages_as_pdfs(base, source=source, capabilities=caps)
        Path(output_path).write_bytes(merge_pdf_bytes(pages))

    def scan_batch_split_pdf(
        self,
        device: str,
        output_dir: str,
        *,
        source: str = "feeder",
        dpi: int = 200,
    ) -> list[str]:
        base = device_to_url(device)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for existing in out_dir.glob("*.pdf"):
            existing.unlink(missing_ok=True)
        pages = scan_pages_as_pdfs(base, source=source, dpi=dpi)
        return write_numbered_pdfs(pages, out_dir)
