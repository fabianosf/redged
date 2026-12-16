from __future__ import annotations

import os
import sys
from ctypes import cdll
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
_VENDOR_ZBAR = _BACKEND_ROOT / "vendor" / "zbar"
_ZBAR_DLL_NAMES = ("libiconv.dll", "libzbar-64.dll")
_ZBAR_DLL_NAMES_32 = ("libiconv-2.dll", "libzbar-32.dll")
_CONFIGURED_DIRS: set[str] = set()
_ZBAR_LOAD_PATCHED = False


def _required_dll_names() -> tuple[str, ...]:
    if sys.maxsize > 2**32:
        return _ZBAR_DLL_NAMES
    return _ZBAR_DLL_NAMES_32


def _dir_has_zbar_dlls(directory: Path) -> bool:
    return all((directory / name).is_file() for name in _required_dll_names())


def resolve_zbar_dll_dir() -> Path | None:
    for env_key in ("REDGED_ZBAR_DLL_DIR", "ZBAR_DLL_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            path = Path(raw)
            if _dir_has_zbar_dlls(path):
                return path
    if _dir_has_zbar_dlls(_VENDOR_ZBAR):
        return _VENDOR_ZBAR
    try:
        import pyzbar
    except ImportError:
        return None
    pkg_dir = Path(pyzbar.__file__).resolve().parent
    if _dir_has_zbar_dlls(pkg_dir):
        return pkg_dir
    return None


def _register_dll_directory(directory: Path) -> None:
    key = str(directory)
    if key in _CONFIGURED_DIRS:
        return
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        os.add_dll_directory(key)
    _CONFIGURED_DIRS.add(key)


def _patch_zbar_library_load(dll_dir: Path) -> None:
    global _ZBAR_LOAD_PATCHED
    if _ZBAR_LOAD_PATCHED:
        return
    import pyzbar.zbar_library as zbar_library

    def load_from_directory():
        fname, dependencies = zbar_library._windows_fnames()
        deps = [
            cdll.LoadLibrary(str(dll_dir.joinpath(dep))) for dep in dependencies
        ]
        libzbar = cdll.LoadLibrary(str(dll_dir.joinpath(fname)))
        return libzbar, deps

    zbar_library.load = load_from_directory
    _ZBAR_LOAD_PATCHED = True


def _clear_pyzbar_wrapper_cache() -> None:
    for name in list(sys.modules):
        if name == "pyzbar.wrapper" or name == "pyzbar.pyzbar":
            del sys.modules[name]


def configure_zbar_dll() -> Path | None:
    dll_dir = resolve_zbar_dll_dir()
    if not dll_dir:
        return None
    _register_dll_directory(dll_dir)
    if os.name == "nt":
        _patch_zbar_library_load(dll_dir)
        _clear_pyzbar_wrapper_cache()
    return dll_dir


def load_barcode_decode():
    """Return (decode_callable, error_message). error_message is empty on success."""
    if not configure_zbar_dll():
        return None, (
            "DLLs do ZBar nao encontradas. Verifique backend/vendor/zbar/ ou "
            "defina REDGED_ZBAR_DLL_DIR no .env."
        )
    try:
        from pyzbar.pyzbar import decode
    except (ImportError, OSError) as error:
        message = str(error).splitlines()[0] if str(error) else repr(error)
        return None, message
    return decode, ""


def get_barcode_status() -> dict:
    dll_dir = resolve_zbar_dll_dir()
    if not dll_dir:
        return {
            "barcode_available": False,
            "barcode_dll_dir": "",
            "barcode_hint": (
                "Instale pyzbar (pip) e inclua as DLLs em backend/vendor/zbar/ "
                "ou defina REDGED_ZBAR_DLL_DIR no backend/.env."
            ),
        }
    decode, error = load_barcode_decode()
    if decode:
        return {
            "barcode_available": True,
            "barcode_dll_dir": str(dll_dir),
            "barcode_hint": "",
        }
    return {
        "barcode_available": False,
        "barcode_dll_dir": str(dll_dir),
        "barcode_hint": error
        or "Nao foi possivel carregar o leitor de codigo de barras.",
    }
