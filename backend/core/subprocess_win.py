"""Utilitarios de subprocess no Windows (sem janela de console)."""
from __future__ import annotations

import subprocess
import sys


def subprocess_run_kwargs() -> dict:
    """CREATE_NO_WINDOW no Windows; dict vazio em Linux/macOS."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}