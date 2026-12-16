"""Utilitarios de PDF para backends de scanner (sem dependencia de NAPS2/SANE)."""

from __future__ import annotations

import io
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image


def image_bytes_to_pdf(data: bytes, *, dpi: int = 200) -> bytes:
    """Converte uma imagem (JPEG/PNG/TIFF...) em um PDF de uma pagina."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            converted = image.convert("RGB") if image.mode not in ("RGB", "L") else image
            buffer = io.BytesIO()
            converted.save(buffer, format="PDF", resolution=float(max(dpi, 72)))
            return buffer.getvalue()
    except (OSError, ValueError) as error:
        raise RuntimeError("Imagem digitalizada invalida: %s" % error) from error


def image_file_to_pdf(path: str | Path, *, dpi: int = 200) -> bytes:
    return image_bytes_to_pdf(Path(path).read_bytes(), dpi=dpi)


def split_pdf_pages(data: bytes) -> list[bytes]:
    """Divide um PDF em PDFs de uma pagina cada (uma folha do ADF = um PDF)."""
    try:
        source = pdfium.PdfDocument(data)
    except Exception as error:  # pypdfium2 levanta PdfiumError/ValueError
        raise RuntimeError("PDF digitalizado invalido: %s" % error) from error
    pages: list[bytes] = []
    try:
        for index in range(len(source)):
            target = pdfium.PdfDocument.new()
            try:
                target.import_pages(source, [index])
                buffer = io.BytesIO()
                target.save(buffer)
                pages.append(buffer.getvalue())
            finally:
                target.close()
    finally:
        source.close()
    return pages


def merge_pdf_bytes(documents: list[bytes]) -> bytes:
    """Une varios PDFs em um unico arquivo (digitalizacao de uma pagina/folha)."""
    if not documents:
        raise RuntimeError("Nenhuma pagina digitalizada.")
    if len(documents) == 1:
        return documents[0]
    target = pdfium.PdfDocument.new()
    try:
        for document in documents:
            source = pdfium.PdfDocument(document)
            try:
                target.import_pages(source)
            finally:
                source.close()
        buffer = io.BytesIO()
        target.save(buffer)
        return buffer.getvalue()
    finally:
        target.close()


def write_numbered_pdfs(
    documents: list[bytes], output_dir: str | Path, *, prefix: str = "guia"
) -> list[str]:
    """Grava PDFs numerados (guia-001.pdf, ...) e devolve os caminhos ordenados."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for number, document in enumerate(documents, start=1):
        path = out_dir / ("%s-%03d.pdf" % (prefix, number))
        path.write_bytes(document)
        paths.append(str(path))
    return paths
