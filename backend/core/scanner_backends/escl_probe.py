from __future__ import annotations

import ipaddress
import os
import re
import socket
import ssl
import subprocess
import urllib.error
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Iterable
from urllib.parse import urljoin, urlparse

_ESCL_BODY_HINTS = (
    "scannerscapabilities",
    "makeandmodel",
    "pwg:",
    "scan:scannerscapabilities",
    "escl",
)

_CAP_SUFFIXES = (
    "ScannerCapabilities",
    "eSCL/ScannerCapabilities",
    "escl/ScannerCapabilities",
)

_ESCL_BASE_PATHS = ("/eSCL", "/escl", "")

_MAX_REDIRECTS = 6


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def scanner_auto_discovery() -> bool:
    """Modo LAN: busca automatica (mDNS + sub-rede) sem cadastro manual de IP."""
    return os.environ.get("REDGED_SCANNER_AUTO_DISCOVERY", "0").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def escl_probe_timeout() -> float:
    return _env_float("REDGED_ESCL_PROBE_TIMEOUT", 2.0)


def escl_subnet_probe_enabled() -> bool:
    if scanner_auto_discovery():
        return True
    return os.environ.get("REDGED_ESCL_SUBNET_PROBE", "0").strip() in (
        "1",
        "true",
        "yes",
    )


def escl_mdns_enabled() -> bool:
    if scanner_auto_discovery():
        return True
    enable = os.environ.get("REDGED_ESCL_ENABLE_MDNS", "").strip().lower()
    if enable in ("1", "true", "yes"):
        return True
    if enable in ("0", "false", "no"):
        return False
    skip = os.environ.get("REDGED_ESCL_SKIP_MDNS", "").strip().lower()
    if skip in ("1", "true", "yes"):
        return False
    if skip in ("0", "false", "no"):
        return True
    return False


def escl_skip_mdns() -> bool:
    return not escl_mdns_enabled()


def escl_mdns_timeout() -> float:
    return _env_float("REDGED_ESCL_MDNS_TIMEOUT", 8.0)


def escl_subnet_probe_max_hosts() -> int:
    value = _env_int("REDGED_ESCL_PROBE_MAX_HOSTS", 254)
    return max(1, min(value, 1024))


def scanner_discovery_budget_sec() -> float:
    """Tempo maximo (s) por etapa de varredura de rede."""
    return max(1.0, _env_float("REDGED_SCANNER_DISCOVERY_BUDGET_SEC", 20.0))


def scanner_tcp_timeout() -> float:
    return max(0.1, _env_float("REDGED_SCANNER_TCP_TIMEOUT", 0.5))


def should_probe_subnet(*, deep_network: bool) -> bool:
    """Varredura /24: busca profunda ou modo auto / REDGED_ESCL_SUBNET_PROBE."""
    return deep_network or escl_subnet_probe_enabled()


def normalize_escl_url(url: str) -> str:
    stripped = (url or "").strip()
    if not stripped.lower().startswith(("http://", "https://")):
        return stripped
    match = re.match(r"(https?)://([^/]+)(.*)", stripped, re.IGNORECASE)
    if not match:
        return stripped.rstrip("/") + "/"
    scheme, host, path = match.group(1).lower(), match.group(2), match.group(3) or ""
    path = path.rstrip("/")
    if not path or path == "/":
        path = "/eSCL"
    elif not path.lower().endswith("/escl"):
        if "/escl" not in path.lower():
            path = path.rstrip("/") + "/eSCL"
    if not path.endswith("/"):
        path += "/"
    return "%s://%s%s" % (scheme, host, path)


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _origin_from_url(url: str) -> str:
    parsed = urlparse(url)
    return "%s://%s" % (parsed.scheme, parsed.netloc)


def _capability_targets(origin: str) -> list[str]:
    """URLs candidatas a ScannerCapabilities (HP, AirScan, etc.)."""
    origin = origin.rstrip("/")
    targets: list[str] = []
    for base_path in _ESCL_BASE_PATHS:
        base = origin + base_path if base_path else origin
        target = "%s/%s" % (base.rstrip("/"), _CAP_SUFFIXES[0])
        if target not in targets:
            targets.append(target)
    return targets


class _Unreachable(Exception):
    """Host nao respondeu (conexao recusada/timeout): nao vale tentar outros caminhos."""


def _fetch_url(
    url: str,
    *,
    timeout: float,
    ctx: ssl.SSLContext,
    method: str = "GET",
) -> tuple[int, str, dict[str, str]]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "RedGED-eSCL-Probe/1.1"},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=timeout, context=ctx) as response:
        body = response.read(16384).decode("utf-8", errors="replace")
        headers = {k.lower(): v for k, v in response.headers.items()}
        return response.status, body, headers


def _follow_to_capabilities(
    start_url: str,
    *,
    timeout: float,
    ctx: ssl.SSLContext,
) -> tuple[str | None, str]:
    """Segue redirects HTTP/HTTPS ate achar XML eSCL ou esgotar tentativas."""
    visited: set[str] = set()
    queue: list[str] = [start_url]
    hops = 0
    while queue and hops < _MAX_REDIRECTS:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        hops += 1
        try:
            status, body, headers = _fetch_url(current, timeout=timeout, ctx=ctx)
        except urllib.error.HTTPError as error:
            status = error.code
            try:
                body = error.read(8192).decode("utf-8", errors="replace")
            except OSError:
                body = ""
            headers = (
                {k.lower(): v for k, v in error.headers.items()} if error.headers else {}
            )
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            if current == start_url and hops == 1:
                raise _Unreachable()
            continue

        if status in (301, 302, 303, 307, 308):
            location = headers.get("location", "").strip()
            if location:
                queue.append(urljoin(current, location))
            continue

        if status == 200 and _looks_like_escl(body):
            parsed = urlparse(current)
            for suffix in _CAP_SUFFIXES:
                if current.lower().endswith(suffix.lower()):
                    base_path = current[: -len(suffix)].rstrip("/")
                    if base_path.lower().endswith("/escl"):
                        return normalize_escl_url(base_path + "/"), body
                    if "/escl" in base_path.lower():
                        return normalize_escl_url(base_path + "/"), body
                    origin = _origin_from_url(current)
                    return normalize_escl_url(origin + "/eSCL/"), body
            origin = _origin_from_url(current)
            return normalize_escl_url(origin + "/eSCL/"), body

        if status == 200 and _looks_like_hp_web(body):
            origin = _origin_from_url(current)
            for target in _capability_targets(origin):
                if target not in visited:
                    queue.append(target)

    return None, ""


def _looks_like_escl(body: str) -> bool:
    lowered = (body or "").lower()
    if "<html" in lowered and "invalid request" in lowered:
        return False
    return any(hint in lowered for hint in _ESCL_BODY_HINTS)


def _looks_like_hp_web(body: str) -> bool:
    lowered = (body or "").lower()
    return "sws/" in lowered or "redirecttosws" in lowered or "devmgmt" in lowered


def probe_escl_base(url: str, *, timeout: float | None = None) -> str | None:
    wait = escl_probe_timeout() if timeout is None else timeout
    ctx = _ssl_context()
    stripped = (url or "").strip()
    if not stripped:
        return None

    origins: list[str] = []
    if stripped.lower().startswith(("http://", "https://")):
        origins.append(_origin_from_url(stripped))
    else:
        for scheme in ("http", "https"):
            origins.append("%s://%s" % (scheme, stripped))

    seen_origin: set[str] = set()
    for origin in origins:
        if origin in seen_origin:
            continue
        seen_origin.add(origin)
        try:
            for target in _capability_targets(origin):
                found, _body = _follow_to_capabilities(target, timeout=wait, ctx=ctx)
                if found:
                    return found
        except _Unreachable:
            continue
    return None


def hosts_to_escl_urls(
    hosts: Iterable[str],
    *,
    timeout: float | None = None,
) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for host in hosts:
        token = (host or "").strip()
        if not token:
            continue
        if token.lower().startswith(("http://", "https://")):
            verified = probe_escl_base(token, timeout=timeout)
            if verified:
                key = normalize_escl_url(verified)
                if key not in seen:
                    seen.add(key)
                    found.append(key)
            continue
        verified = probe_escl_base("http://%s/eSCL/" % token, timeout=timeout)
        if not verified:
            verified = probe_escl_base("https://%s/eSCL/" % token, timeout=timeout)
        if not verified:
            continue
        key = normalize_escl_url(verified)
        if key in seen:
            continue
        seen.add(key)
        found.append(key)
    return found


def _local_ipv4_networks() -> list[ipaddress.IPv4Network]:
    networks: list[ipaddress.IPv4Network] = []
    seen: set[str] = set()

    def add_network(net: ipaddress.IPv4Network) -> None:
        if net.network_address.is_loopback or net.network_address.is_link_local:
            return
        key = str(net)
        if key in seen:
            return
        seen.add(key)
        networks.append(net)

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            try:
                ip = ipaddress.IPv4Address(addr)
            except ValueError:
                continue
            if ip.is_loopback or ip.is_link_local:
                continue
            add_network(ipaddress.IPv4Network("%s/24" % ip, strict=False))
    except OSError:
        pass

    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["ipconfig"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            for line in completed.stdout.splitlines():
                match = re.search(
                    r"IPv4[^:]*:\s*(\d+\.\d+\.\d+\.\d+)",
                    line,
                    re.IGNORECASE,
                )
                if not match:
                    continue
                try:
                    ip = ipaddress.IPv4Address(match.group(1))
                except ValueError:
                    continue
                if ip.is_loopback or ip.is_link_local:
                    continue
                add_network(ipaddress.IPv4Network("%s/24" % ip, strict=False))
        except (OSError, subprocess.TimeoutExpired):
            pass

    return networks


def _open_schemes(host: str, timeout: float) -> list[str]:
    """Pre-checagem TCP barata: devolve esquemas (http/https) cuja porta responde."""
    schemes: list[str] = []
    for scheme, port in (("http", 80), ("https", 443)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                schemes.append(scheme)
        except OSError:
            continue
    return schemes


def _probe_subnet_host(host: str, wait: float, tcp_wait: float) -> str | None:
    for scheme in _open_schemes(host, tcp_wait):
        verified = probe_escl_base("%s://%s/eSCL/" % (scheme, host), timeout=wait)
        if verified:
            return verified
    return None


def discover_on_subnets_ex(
    subnets: Iterable[ipaddress.IPv4Network] | None = None,
    *,
    max_hosts: int | None = None,
    timeout_per_host: float | None = None,
    budget_sec: float | None = None,
    workers: int = 48,
    tcp_timeout: float | None = None,
) -> tuple[list[str], bool]:
    """Varredura paralela da sub-rede. Retorna (urls, orcamento_estourado)."""
    if not escl_subnet_probe_enabled():
        return [], False
    host_limit = max_hosts or escl_subnet_probe_max_hosts()
    wait = timeout_per_host if timeout_per_host is not None else escl_probe_timeout()
    tcp_wait = tcp_timeout if tcp_timeout is not None else scanner_tcp_timeout()
    budget = budget_sec if budget_sec is not None else scanner_discovery_budget_sec()
    nets = list(subnets) if subnets is not None else _local_ipv4_networks()

    hosts: list[str] = []
    for net in nets:
        try:
            candidates = [str(h) for h in net.hosts()]
        except ValueError:
            continue
        for host in candidates:
            if len(hosts) >= host_limit:
                break
            hosts.append(host)
    if not hosts:
        return [], False

    deadline = time.monotonic() + max(budget, 0.5)
    found: list[str] = []
    seen: set[str] = set()
    exceeded = False
    pool = ThreadPoolExecutor(max_workers=max(1, min(workers, len(hosts))))
    try:
        futures = [pool.submit(_probe_subnet_host, host, wait, tcp_wait) for host in hosts]
        try:
            for future in as_completed(
                futures, timeout=max(deadline - time.monotonic(), 0.1)
            ):
                try:
                    verified = future.result()
                except Exception:  # noqa: BLE001 - uma falha de host nao derruba a busca
                    continue
                if not verified:
                    continue
                key = normalize_escl_url(verified)
                if key not in seen:
                    seen.add(key)
                    found.append(key)
        except FuturesTimeout:
            exceeded = True
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return found, exceeded


def discover_on_subnets(
    subnets: Iterable[ipaddress.IPv4Network] | None = None,
    *,
    max_hosts: int | None = None,
    timeout_per_host: float | None = None,
    budget_sec: float | None = None,
) -> list[str]:
    urls, _exceeded = discover_on_subnets_ex(
        subnets,
        max_hosts=max_hosts,
        timeout_per_host=timeout_per_host,
        budget_sec=budget_sec,
    )
    return urls
