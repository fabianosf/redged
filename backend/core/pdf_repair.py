"""Abre e, se preciso, regrava PDFs danificados para OCR/visualizacao."""

from __future__ import annotations

import io
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def _is_pdf_header(data: bytes) -> bool:
    return bool(data) and data.lstrip().startswith(b"%PDF")


def read_pdf_bytes(path: str | Path) -> bytes:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError("Arquivo PDF ausente no servidor: %s" % file_path)
    data = file_path.read_bytes()
    if not data:
        raise ValueError("Arquivo PDF vazio.")
    return data


def try_open_pdfium(data: bytes):
    import pypdfium2

    return pypdfium2.PdfDocument(data)


def _rewrite_with_pypdf(data: bytes) -> bytes | None:
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        try:
            from PyPDF2 import PdfReader, PdfWriter  # type: ignore
        except ImportError:
            return None
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if not reader.pages:
            return None
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        repaired = out.getvalue()
        if _is_pdf_header(repaired) and len(repaired) > 64:
            return repaired
    except Exception:  # noqa: BLE001
        logger.debug("pypdf rewrite falhou", exc_info=True)
    return None


def _wrap_image_as_pdf(data: bytes) -> bytes | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        out = io.BytesIO()
        image.save(out, format="PDF", resolution=200.0)
        repaired = out.getvalue()
        if _is_pdf_header(repaired):
            return repaired
    except Exception:  # noqa: BLE001
        logger.debug("imagem->PDF falhou", exc_info=True)
    return None


def repair_pdf_bytes(data: bytes) -> bytes | None:
    """Tenta obter um PDF legivel a partir de bytes corrompidos ou imagem disfarçada."""
    if not data:
        return None
    # Ja abre? nada a fazer.
    try:
        pdf = try_open_pdfium(data)
        pdf.close()
        return data
    except Exception:  # noqa: BLE001
        pass

    if _is_pdf_header(data):
        rewritten = _rewrite_with_pypdf(data)
        if rewritten:
            try:
                pdf = try_open_pdfium(rewritten)
                pdf.close()
                return rewritten
            except Exception:  # noqa: BLE001
                pass

    wrapped = _wrap_image_as_pdf(data)
    if wrapped:
        try:
            pdf = try_open_pdfium(wrapped)
            pdf.close()
            return wrapped
        except Exception:  # noqa: BLE001
            pass
    return None


def open_pdf_document(path: str | Path, *, persist_repair: bool = True):
    """
    Abre PDF com pypdfium2. Se falhar, tenta reparar e regrava no mesmo caminho.
    Devolve (PdfDocument, repaired: bool).
    """
    file_path = Path(path)
    data = read_pdf_bytes(file_path)
    try:
        return try_open_pdfium(data), False
    except Exception as first_error:  # noqa: BLE001
        repaired = repair_pdf_bytes(data)
        if not repaired:
            if isinstance(first_error, FileNotFoundError):
                raise
            raise RuntimeError(
                "Nao foi possivel abrir este PDF para OCR."
            ) from first_error
        if persist_repair:
            tmp = file_path.with_suffix(file_path.suffix + ".repair")
            try:
                tmp.write_bytes(repaired)
                os.replace(tmp, file_path)
            finally:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
        return try_open_pdfium(repaired), True
