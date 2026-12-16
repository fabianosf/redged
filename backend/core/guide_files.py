"""Localiza o arquivo de uma guia da base definitiva e junta varios em um PDF.

Ordem de busca: arquivo local da digitalizacao (media/) -> Wasabi (chave com
pasta, ou nome simples em {prefixo}legado/) -> Swift, se o objeto nao estiver
no Wasabi.
"""

from __future__ import annotations

import io
import os
import re
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from core.integrations import legacy_swift, wasabi_storage
from core.models import ScanDocument

MAX_MERGE_GUIDES = 100
# Limite de guias por download em ZIP (evita estourar o tempo do servidor/proxy).
MAX_ZIP_GUIDES = max(1, int(os.environ.get("REDGED_MAX_DOWNLOAD_GUIAS", "500") or "500"))
# PDF unico (matricula/motorista): mesmo teto do ZIP; job assincrono evita 504.
MAX_PDF_DOWNLOAD_GUIDES = max(
    1,
    int(os.environ.get("REDGED_MAX_PDF_DOWNLOAD_GUIAS", str(MAX_ZIP_GUIDES)) or str(MAX_ZIP_GUIDES)),
)
_ZIP_CHUNK = 40
_MERGE_CHUNK = 8
_MERGE_SPILL_EVERY = 20
_ZIP_EXTENSIONS = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/tiff": "tif",
}
_FETCH_WORKERS = 8
_MAGIC_TYPES = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)


class GuideFileError(Exception):
    status_code = 503


class GuideFileNotFound(GuideFileError):
    status_code = 404


@dataclass(frozen=True)
class GuideFile:
    data: bytes
    content_type: str
    source: str


def _content_type(data: bytes) -> str:
    for magic, content_type in _MAGIC_TYPES:
        if data.startswith(magic):
            return content_type
    return "application/octet-stream"


def _local_documents(guides) -> dict[str, ScanDocument]:
    """Ultimo documento digitalizado no RedGED para cada numero de guia (1 consulta)."""
    numbers = {guide.guia for guide in guides if guide.guia}
    documents = {}
    for document in (
        ScanDocument.objects.filter(guia_vinculada__guia__in=numbers)
        .exclude(arquivo="")
        .select_related("guia_vinculada")
        .order_by("-id")
    ):
        documents.setdefault(document.guia_vinculada.guia, document)
    return documents


def _read_local(document) -> bytes | None:
    if document is None:
        return None
    try:
        with document.arquivo.open("rb") as handle:
            return handle.read()
    except (OSError, ValueError):
        return None


def _read_legacy_wasabi(filename: str) -> GuideFile | None:
    """Nome simples do ged-openrio vive em {prefixo}legado/ depois da copia Swift -> Wasabi."""
    if not wasabi_storage.is_wasabi_configured():
        return None
    try:
        key = wasabi_storage.legacy_object_key(filename)
        data = wasabi_storage.download_object(key)
    except wasabi_storage.WasabiObjectNotFound:
        return None
    except (
        wasabi_storage.WasabiConfigurationError,
        wasabi_storage.WasabiKeyError,
        wasabi_storage.WasabiUploadError,
    ) as error:
        raise GuideFileError(str(error)) from error
    return GuideFile(data, _content_type(data), "wasabi")


def _load(guide, local_document) -> GuideFile:
    # Sem acesso ao banco aqui: roda em threads durante a juncao.
    data = _read_local(local_document)
    if data:
        return GuideFile(data, _content_type(data), "local")

    arquivo = (guide.arquivo or "").strip()
    if not arquivo:
        raise GuideFileNotFound("Guia %s sem arquivo vinculado." % guide.guia)

    if wasabi_storage.is_probable_wasabi_key(arquivo):
        try:
            data = wasabi_storage.download_object(arquivo)
        except wasabi_storage.WasabiObjectNotFound as error:
            raise GuideFileNotFound(str(error)) from error
        except (
            wasabi_storage.WasabiConfigurationError,
            wasabi_storage.WasabiKeyError,
            wasabi_storage.WasabiUploadError,
        ) as error:
            raise GuideFileError(str(error)) from error
        return GuideFile(data, _content_type(data), "wasabi")

    if legacy_swift.is_legacy_object_name(arquivo):
        wasabi_file = _read_legacy_wasabi(arquivo)
        if wasabi_file is not None:
            return wasabi_file
        # Mensagens ao usuario falam em Wasabi (armazenamento atual). Swift e so fallback interno.
        missing_wasabi = (
            "Arquivo %s nao encontrado no Wasabi (pasta legado)." % arquivo
        )
        try:
            data = legacy_swift.fetch_object(arquivo)
        except legacy_swift.SwiftObjectNotFound as error:
            raise GuideFileNotFound(missing_wasabi) from error
        except legacy_swift.SwiftUnavailable as error:
            if wasabi_storage.is_wasabi_configured():
                raise GuideFileNotFound(missing_wasabi) from error
            raise GuideFileError(
                "Wasabi nao configurado; nao foi possivel localizar o PDF legado %s."
                % arquivo
            ) from error
        return GuideFile(data, _content_type(data), "swift")

    raise GuideFileNotFound("Arquivo da guia %s em formato desconhecido." % guide.guia)


def load_guide_file(guide) -> GuideFile:
    return _load(guide, _local_documents([guide]).get(guide.guia))


def load_guia_legado_file(guide) -> GuideFile:
    """PDF da tela Guia Legado: somente Wasabi (sem Swift)."""
    arquivo = (getattr(guide, "arquivo", None) or "").strip()
    if not arquivo:
        raise GuideFileNotFound("Guia legado %s sem arquivo vinculado." % getattr(guide, "guia", ""))

    if wasabi_storage.is_probable_wasabi_key(arquivo):
        try:
            data = wasabi_storage.download_object(arquivo)
        except wasabi_storage.WasabiObjectNotFound as error:
            raise GuideFileNotFound(str(error)) from error
        except (
            wasabi_storage.WasabiConfigurationError,
            wasabi_storage.WasabiKeyError,
            wasabi_storage.WasabiUploadError,
        ) as error:
            raise GuideFileError(str(error)) from error
        return GuideFile(data, _content_type(data), "wasabi")

    name = arquivo.replace("\\", "/").split("/")[-1]
    wasabi_file = _read_legacy_wasabi(name)
    if wasabi_file is not None:
        return wasabi_file
    if not wasabi_storage.is_wasabi_configured():
        raise GuideFileError(
            "Wasabi nao configurado; nao foi possivel localizar o PDF legado %s." % name
        )
    raise GuideFileNotFound(
        "Arquivo %s nao encontrado no Wasabi (pasta legado)." % name
    )


def _iter_in_chunks(items, loader):
    """Carrega em paralelo, mas so _ZIP_CHUNK arquivos por vez na memoria."""
    with ThreadPoolExecutor(max_workers=_FETCH_WORKERS) as pool:
        for start in range(0, len(items), _ZIP_CHUNK):
            chunk = items[start : start + _ZIP_CHUNK]
            yield from zip(chunk, pool.map(loader, chunk))


def build_guides_zip(guides, legados):
    """ZIP (arquivo temporario) com o arquivo de cada guia.

    `guides`: Guia (local/Wasabi); `legados`: GuiaLegado (somente Wasabi).
    Devolve (arquivo_zip_posicionado_no_inicio, incluidas, ignoradas).
    Guias sem arquivo entram em guias-sem-arquivo.txt dentro do ZIP.
    """
    guides = list(guides)
    legados = list(legados)
    local = _local_documents(guides) if guides else {}

    def load_guide(guide):
        try:
            return _load(guide, local.get(guide.guia)), ""
        except GuideFileError as error:
            return None, str(error)

    def load_legado(guide):
        try:
            return load_guia_legado_file(guide), ""
        except GuideFileError as error:
            return None, str(error)

    archive_file = tempfile.TemporaryFile()
    used_names = set()
    skipped = []
    included = 0
    # PDFs ja sao comprimidos: ZIP_STORED e mais rapido e nao aumenta o tamanho.
    with zipfile.ZipFile(archive_file, "w", zipfile.ZIP_STORED) as archive:
        for source, loader in ((guides, load_guide), (legados, load_legado)):
            for guide, (loaded, reason) in _iter_in_chunks(source, loader):
                if loaded is None:
                    skipped.append("%s: %s" % (guide.guia, reason))
                    continue
                base = re.sub(r"[^A-Za-z0-9_-]", "", str(guide.guia or ""))[:60] or "guia"
                extension = _ZIP_EXTENSIONS.get(loaded.content_type, "bin")
                name = "%s.%s" % (base, extension)
                suffix = 2
                while name in used_names:
                    name = "%s-%d.%s" % (base, suffix, extension)
                    suffix += 1
                used_names.add(name)
                archive.writestr(name, loaded.data)
                included += 1
        if skipped:
            archive.writestr("guias-sem-arquivo.txt", "\n".join(skipped) + "\n")
    archive_file.seek(0)
    return archive_file, included, skipped


def merge_guide_files(guides) -> tuple[bytes, list[str]]:
    """Junta os PDFs das guias (na ordem recebida). Devolve (pdf, guias ignoradas)."""
    archive, skipped, _included = merge_mixed_guide_files(guides)
    try:
        return archive.read(), skipped
    finally:
        archive.close()


def merge_mixed_guide_files(items) -> tuple[object, list[str], int]:
    """Junta PDFs de Guia e/ou GuiaLegado na ordem recebida.

    Processa em lotes (download paralelo) e a cada N guias "despeja" o PDF
    parcial em disco para nao estourar memoria. Devolve (fileobj, ignoradas, incluidas).
    """
    import pypdfium2 as pdfium
    from core.models import GuiaLegado

    items = list(items)
    local_guides = [item for item in items if not isinstance(item, GuiaLegado)]
    local = _local_documents(local_guides) if local_guides else {}

    def load(item):
        try:
            if isinstance(item, GuiaLegado):
                loaded = load_guia_legado_file(item)
            else:
                loaded = _load(item, local.get(item.guia))
        except GuideFileError as error:
            return item, None, str(error)
        if loaded.content_type != "application/pdf":
            return item, None, "arquivo nao e PDF"
        return item, loaded, ""

    def save_to_path(document, path):
        buffer = io.BytesIO()
        document.save(buffer)
        with open(path, "wb") as handle:
            handle.write(buffer.getvalue())

    merged = pdfium.PdfDocument.new()
    skipped = []
    included = 0
    since_spill = 0
    spill_path = None
    try:
        for start in range(0, len(items), _MERGE_CHUNK):
            chunk = items[start : start + _MERGE_CHUNK]
            workers = min(_FETCH_WORKERS, max(1, len(chunk)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(load, chunk))
            for item, loaded, reason in results:
                if loaded is None:
                    skipped.append("%s (%s)" % (item.guia, reason))
                    continue
                source = None
                try:
                    source = pdfium.PdfDocument(loaded.data)
                    merged.import_pages(source)
                    included += 1
                    since_spill += 1
                except Exception:  # noqa: BLE001 — PDF corrompido nao deve derrubar a juncao
                    skipped.append("%s (PDF ilegivel)" % item.guia)
                finally:
                    if source is not None:
                        source.close()
                if since_spill >= _MERGE_SPILL_EVERY:
                    spill = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
                    spill.close()
                    save_to_path(merged, spill.name)
                    merged.close()
                    if spill_path:
                        try:
                            os.unlink(spill_path)
                        except OSError:
                            pass
                    spill_path = spill.name
                    merged = pdfium.PdfDocument(spill_path)
                    since_spill = 0
        if included == 0:
            raise GuideFileNotFound(
                "Nenhuma guia selecionada tem PDF disponivel: %s" % "; ".join(skipped)
            )
        archive = tempfile.TemporaryFile()
        buffer = io.BytesIO()
        merged.save(buffer)
        archive.write(buffer.getvalue())
        archive.seek(0)
        return archive, skipped, included
    finally:
        try:
            merged.close()
        except Exception:  # noqa: BLE001
            pass
        if spill_path:
            try:
                os.unlink(spill_path)
            except OSError:
                pass
