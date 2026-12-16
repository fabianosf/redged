"""Initialize Oracle Instant Client (thick mode) when ORACLE_INSTANT_CLIENT_DIR is set."""

from __future__ import annotations

import os
from pathlib import Path

_initialized = False
_init_error: str | None = None


def ensure_oracle_client_initialized() -> bool:
    global _initialized, _init_error
    if _initialized:
        return True
    lib_dir = os.environ.get("ORACLE_INSTANT_CLIENT_DIR", "").strip()
    if not lib_dir:
        return False
    path = Path(lib_dir)
    if not path.is_dir():
        _init_error = "ORACLE_INSTANT_CLIENT_DIR invalido: %s" % lib_dir
        return False
    try:
        import oracledb

        oracledb.init_oracle_client(lib_dir=str(path.resolve()))
        _initialized = True
        return True
    except Exception as error:
        _init_error = str(error)
        return False


def last_init_error() -> str | None:
    return _init_error
