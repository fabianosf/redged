from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

OCR_LANGS = ("por", "eng")

_WINDOWS_CANDIDATES = (
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
)


def resolve_tesseract_cmd() -> Path | None:
    for env_key in ("REDGED_TESSERACT_CMD", "TESSERACT_CMD"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            path = Path(raw)
            if path.is_file():
                return path
    for candidate in _WINDOWS_CANDIDATES:
        if candidate.is_file():
            return candidate
    which = shutil.which("tesseract")
    if which:
        path = Path(which)
        if path.is_file():
            return path
    return None


def configure_pytesseract() -> Path | None:
    cmd = resolve_tesseract_cmd()
    if not cmd:
        return None
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = str(cmd)
    return cmd


def list_tesseract_languages(cmd: Path) -> list[str]:
    try:
        result = subprocess.run(
            [str(cmd), "--list-langs"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    languages: list[str] = []
    for line in result.stdout.splitlines():
        token = line.strip()
        if not token or token.lower().startswith("list of"):
            continue
        languages.append(token)
    return languages


def tesseract_version(cmd: Path) -> str:
    try:
        result = subprocess.run(
            [str(cmd), "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    first = (result.stdout or result.stderr or "").strip().splitlines()
    return first[0] if first else ""


def ensure_tesseract_ready() -> Path:
    cmd = configure_pytesseract()
    if not cmd:
        raise RuntimeError(
            "OCR indisponivel: instale o Tesseract OCR (Windows: "
            "https://github.com/UB-Mannheim/tesseract/wiki) ou defina "
            "REDGED_TESSERACT_CMD no backend/.env com o caminho do tesseract.exe."
        )
    languages = list_tesseract_languages(cmd)
    missing = [lang for lang in OCR_LANGS if lang not in languages]
    if missing:
        raise RuntimeError(
            "OCR indisponivel: faltam idiomas no Tesseract (%s). "
            "Reinstale marcando Portuguese/English ou copie os arquivos "
            "por.traineddata e eng.traineddata para a pasta tessdata."
            % ", ".join(missing)
        )
    return cmd


def get_ocr_status() -> dict:
    cmd = resolve_tesseract_cmd()
    if not cmd:
        return {
            "available": False,
            "tesseract_cmd": "",
            "languages": [],
            "version": "",
            "hint": (
                "Instale o Tesseract ou defina REDGED_TESSERACT_CMD no backend/.env "
                "(ex.: C:\\Program Files\\Tesseract-OCR\\tesseract.exe). "
                "Reinicie o runserver apos alterar o .env."
            ),
        }
    languages = list_tesseract_languages(cmd)
    missing = [lang for lang in OCR_LANGS if lang not in languages]
    hint = ""
    if missing:
        hint = (
            "Faltam idiomas no Tesseract: %s. Use o instalador UB-Mannheim e marque "
            "Portuguese e English."
            % ", ".join(missing)
        )
    return {
        "available": not missing,
        "tesseract_cmd": str(cmd),
        "languages": languages,
        "version": tesseract_version(cmd),
        "hint": hint,
    }
