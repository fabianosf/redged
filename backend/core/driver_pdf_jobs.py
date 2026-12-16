"""Jobs em background para montar PDF unico de matricula/motorista.

Evita 504/502: a request HTTP so inicia o trabalho e consulta o status;
o merge pesado roda em thread no worker.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

from django.db import close_old_connections

logger = logging.getLogger(__name__)

_JOB_ROOT = Path(os.environ.get("REDGED_PDF_JOB_DIR", "") or (Path(os.environ.get("TMPDIR") or os.environ.get("TEMP") or "/tmp") / "redged-pdf-jobs"))
_JOB_TTL_SEC = max(600, int(os.environ.get("REDGED_PDF_JOB_TTL_SEC", "3600") or "3600"))
_META = "meta.json"
_PDF = "resultado.pdf"


def _job_dir(job_id: str) -> Path:
    return _JOB_ROOT / job_id


def _meta_path(job_id: str) -> Path:
    return _job_dir(job_id) / _META


def _pdf_path(job_id: str) -> Path:
    return _job_dir(job_id) / _PDF


def _read_meta(job_id: str) -> dict | None:
    path = _meta_path(job_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _write_meta(job_id: str, payload: dict) -> None:
    folder = _job_dir(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{_META}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    tmp.replace(_meta_path(job_id))


def cleanup_expired_jobs() -> None:
    if not _JOB_ROOT.is_dir():
        return
    now = time.time()
    for child in _JOB_ROOT.iterdir():
        if not child.is_dir():
            continue
        meta_file = child / _META
        stamp = meta_file.stat().st_mtime if meta_file.is_file() else child.stat().st_mtime
        if now - stamp < _JOB_TTL_SEC:
            continue
        for item in child.iterdir():
            try:
                item.unlink()
            except OSError:
                pass
        try:
            child.rmdir()
        except OSError:
            pass


def get_job(job_id: str, user_id: int) -> dict | None:
    meta = _read_meta(job_id)
    if not meta:
        return None
    if int(meta.get("user_id") or 0) != int(user_id):
        return None
    return meta


def job_pdf_file(job_id: str, user_id: int):
    meta = get_job(job_id, user_id)
    if not meta or meta.get("status") != "ready":
        return None, None
    path = _pdf_path(job_id)
    if not path.is_file():
        return meta, None
    return meta, path


def _run_jobs_inline() -> bool:
    """SQLite (testes) nao tolera bem query em outra thread; roda inline."""
    if os.environ.get("REDGED_PDF_JOB_SYNC", "").strip() in {"1", "true", "yes"}:
        return True
    try:
        from django.conf import settings
        engine = str((settings.DATABASES.get("default") or {}).get("ENGINE") or "")
        return engine.endswith("sqlite3")
    except Exception:  # noqa: BLE001
        return False


def start_driver_pdf_job(*, user_id: int, matricula: str, motorista: str, label: str) -> dict:
    """Cria job e dispara thread (ou roda inline em SQLite/testes)."""
    cleanup_expired_jobs()
    job_id = uuid.uuid4().hex
    meta = {
        "id": job_id,
        "status": "pending",
        "user_id": int(user_id),
        "matricula": matricula or "",
        "motorista": motorista or "",
        "label": label or "motorista",
        "included": 0,
        "skipped": 0,
        "truncated": False,
        "total": 0,
        "error": "",
        "created_at": int(time.time()),
    }
    _write_meta(job_id, meta)
    kwargs = {
        "job_id": job_id,
        "matricula": matricula or "",
        "motorista": motorista or "",
    }
    if _run_jobs_inline():
        _run_job(**kwargs)
        return _read_meta(job_id) or meta
    thread = threading.Thread(
        target=_run_job,
        kwargs=kwargs,
        name="redged-pdf-%s" % job_id[:8],
        daemon=True,
    )
    thread.start()
    return meta


def _run_job(*, job_id: str, matricula: str, motorista: str) -> None:
    close_old_connections()
    try:
        from core.guide_files import (
            MAX_PDF_DOWNLOAD_GUIDES,
            GuideFileError,
            merge_mixed_guide_files,
        )
        from core.views import GuiaViewSet

        ordered, truncated = GuiaViewSet._driver_guide_candidates(
            matricula, motorista, limit=MAX_PDF_DOWNLOAD_GUIDES
        )
        meta = _read_meta(job_id) or {}
        meta.update(
            {
                "status": "running",
                "total": len(ordered),
                "truncated": truncated,
            }
        )
        _write_meta(job_id, meta)

        if not ordered:
            meta["status"] = "error"
            meta["error"] = "Nenhuma guia com arquivo para esta busca."
            _write_meta(job_id, meta)
            return

        archive, skipped, included = merge_mixed_guide_files(ordered)
        try:
            pdf_path = _pdf_path(job_id)
            with open(pdf_path, "wb") as handle:
                while True:
                    chunk = archive.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
        finally:
            archive.close()

        meta = _read_meta(job_id) or meta
        meta.update(
            {
                "status": "ready",
                "included": included,
                "skipped": len(skipped),
                "truncated": truncated,
                "total": len(ordered),
                "error": "",
            }
        )
        _write_meta(job_id, meta)
    except GuideFileError as error:
        meta = _read_meta(job_id) or {"id": job_id, "user_id": 0}
        meta["status"] = "error"
        meta["error"] = str(error)
        _write_meta(job_id, meta)
    except Exception as error:  # noqa: BLE001
        logger.exception("job PDF matricula falhou id=%s", job_id)
        meta = _read_meta(job_id) or {"id": job_id, "user_id": 0}
        meta["status"] = "error"
        meta["error"] = "Falha ao gerar o PDF unico. Tente novamente."
        _write_meta(job_id, meta)
    finally:
        close_old_connections()
