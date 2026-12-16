"""Cache em memoria de URLs de rede descobertas via mDNS/varredura de sub-rede."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

_cache: "NetworkDiscoveryCache | None" = None
_scan_lock = threading.Lock()


def network_scan_lock() -> threading.Lock:
    """Lock single-flight: so uma varredura de rede por vez."""
    return _scan_lock


def is_network_scan_running() -> bool:
    return _scan_lock.locked()


def discovery_cache_ttl_sec() -> int:
    raw = os.environ.get("REDGED_SCANNER_DISCOVERY_CACHE_SEC", "90").strip()
    try:
        value = int(raw)
    except ValueError:
        value = 90
    return max(0, min(value, 3600))


@dataclass
class NetworkDiscoveryCache:
    urls: list[str] = field(default_factory=list)
    discovery: list[dict[str, Any]] = field(default_factory=list)
    stored_at: float = 0.0

    def age_sec(self) -> float:
        if not self.stored_at:
            return 1e9
        return time.monotonic() - self.stored_at

    def valid(self) -> bool:
        ttl = discovery_cache_ttl_sec()
        return ttl > 0 and bool(self.urls or self.discovery) and self.age_sec() < ttl


def get_network_cache() -> NetworkDiscoveryCache | None:
    global _cache
    if _cache is None or not _cache.valid():
        return None
    return _cache


def store_network_cache(urls: list[str], discovery: list[dict[str, Any]]) -> None:
    global _cache
    _cache = NetworkDiscoveryCache(
        urls=list(urls),
        discovery=[dict(item) for item in discovery],
        stored_at=time.monotonic(),
    )


def clear_network_cache() -> None:
    global _cache
    _cache = None
