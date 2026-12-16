import os

from PIL import Image, ImageOps

from core.barcode_pyzbar import load_barcode_decode
from core.guide_code_detection import (
    barcodes_sufficient_for_guia,
    resolve_detected_guia,
)
from core.ocr_tesseract import configure_pytesseract, ensure_tesseract_ready
from core.pdf_repair import open_pdf_document
from core.scanner_backends import (
    list_scanners,
    scan_batch_split_pdf,
    scan_pdf,
    scanner_capabilities,
)

MAX_OCR_PAGES = 50
MAX_IMAGE_PIXELS = 40_000_000
# OCR/barcode em 200 DPI: mais rapido e alinhado ao scan padrao (evita timeout de 30s).
PDF_RENDER_DPI = 200


def _ocr_render_dpi() -> int:
    try:
        dpi = int(os.environ.get("REDGED_OCR_RENDER_DPI", str(PDF_RENDER_DPI)))
    except (TypeError, ValueError):
        return PDF_RENDER_DPI
    return max(100, min(dpi, 300))


def _ocr_timeout_sec() -> int:
    try:
        value = int(os.environ.get("REDGED_OCR_TIMEOUT_SEC", "45"))
    except (TypeError, ValueError):
        return 45
    return max(10, min(value, 120))


__all__ = [
    "list_scanners",
    "scan_pdf",
    "scan_batch_split_pdf",
    "scanner_capabilities",
    "extract_document_data",
]


def _barcode_render_dpi() -> int:
    try:
        dpi = int(os.environ.get("REDGED_BARCODE_RENDER_DPI", "200"))
    except (TypeError, ValueError):
        return 200
    return max(100, min(dpi, _ocr_render_dpi()))


def _prepare_barcode_image(image: Image.Image) -> Image.Image:
    # Igual ao legado: escala de cinza (Y800 no zbar antigo) + contraste.
    converted = image.convert("RGB")
    return ImageOps.autocontrast(ImageOps.grayscale(converted))


def _clip_box(
    width: int, height: int, left: float, top: float, right: float, bottom: float
) -> tuple[int, int, int, int]:
    left_i = max(0, min(width - 1, int(left)))
    top_i = max(0, min(height - 1, int(top)))
    right_i = max(left_i + 1, min(width, int(right)))
    bottom_i = max(top_i + 1, min(height, int(bottom)))
    return left_i, top_i, right_i, bottom_i


def _barcode_scan_regions(image: Image.Image) -> list[Image.Image]:
    """Regioes no estilo do GED antigo (1-digitaliza*.py) + fallbacks.

    Legado @ ~200 DPI:
      - crop (10, 140, 500, 310)          # 1-digitaliza / multi
      - crop (1070, 140, 1680, 310)       # multi pagina cheia
    """
    width, height = image.size
    if width < 8 or height < 8:
        return [image]

    # Referencia aproximada A4 @ 200 DPI usada nos scripts antigos.
    sx = width / 1700.0
    sy = height / 2200.0

    legacy_left = _clip_box(width, height, 10 * sx, 140 * sy, 500 * sx, 310 * sy)
    legacy_right = _clip_box(width, height, 1070 * sx, 140 * sy, 1680 * sx, 310 * sy)
    # Faixa horizontal da area do codigo (um pouco expandida).
    band = _clip_box(width, height, 0, 100 * sy, width, 360 * sy)
    bottom_top = int(height * 0.65)
    right_left = int(width * 0.55)
    bottom = _clip_box(width, height, 0, bottom_top, width, height)
    top_right = _clip_box(width, height, right_left, 0, width, height * 0.45)

    regions = [
        image.crop(legacy_left),
        image.crop(legacy_right),
        image.crop(band),
        image,
        image.crop(bottom),
        image.crop(top_right),
    ]
    unique: list[Image.Image] = []
    seen: set[tuple[int, int]] = set()
    for region in regions:
        key = region.size
        if key in seen:
            continue
        seen.add(key)
        unique.append(region)
    return unique


def _decode_barcodes(image: Image.Image, barcode_reader) -> list[str]:
    if not barcode_reader:
        return []
    found: list[str] = []
    for region in _barcode_scan_regions(image):
        prepared = _prepare_barcode_image(region)
        for code in barcode_reader(prepared):
            value = code.data.decode("utf-8", errors="replace").strip()
            if value:
                found.append(value)
        # Como o legado: para na primeira leitura boa de guia.
        if barcodes_sufficient_for_guia(found):
            break
    return found


def _page_exceeds_pixel_limit(width: float, height: float, scale: float) -> bool:
    return width * height * scale**2 > MAX_IMAGE_PIXELS


def extract_document_data(file_path):
    pages: list[str] = []
    barcodes: list[str] = []
    barcode_reader, barcode_warning = load_barcode_decode()
    if barcode_warning:
        barcode_warning = (
            "Leitura de codigo de barras indisponivel: %s" % barcode_warning
        )

    pytesseract = None

    def ocr_image(image: Image.Image) -> str:
        nonlocal pytesseract
        if pytesseract is None:
            ensure_tesseract_ready()
            try:
                import pytesseract as pytesseract_module
            except ImportError as error:
                raise RuntimeError(
                    "OCR indisponivel: instale as dependencias Python do backend."
                ) from error
            configure_pytesseract()
            pytesseract = pytesseract_module
        # Escala cinza + OEM LSTM + PSM bloco: bem mais rapido que RGB em 300 DPI.
        work = image.convert("L")
        max_side = max(work.size)
        if max_side > 1800:
            ratio = 1800 / float(max_side)
            work = work.resize(
                (max(1, int(work.width * ratio)), max(1, int(work.height * ratio))),
                Image.Resampling.BILINEAR,
            )
        timeout = _ocr_timeout_sec()
        try:
            return pytesseract.image_to_string(
                work,
                lang="por+eng",
                config="--oem 1 --psm 6",
                timeout=timeout,
            )
        except pytesseract.TesseractNotFoundError as error:
            raise RuntimeError(
                "OCR indisponivel: o executavel Tesseract nao foi encontrado. "
                "Defina REDGED_TESSERACT_CMD no .env."
            ) from error
        except pytesseract.TesseractError as error:
            message = str(error).lower()
            if "por" in message or "language" in message or "traineddata" in message:
                raise RuntimeError(
                    "OCR indisponivel: idioma portugues (por) ou ingles (eng) "
                    "nao encontrado no Tesseract."
                ) from error
            raise RuntimeError(
                "O Tesseract nao conseguiu processar o documento: %s" % error
            ) from error
        except RuntimeError as error:
            raise RuntimeError(
                "O OCR excedeu o limite de %s segundos por pagina." % timeout
            ) from error

    def after_barcode_read(image_for_ocr: Image.Image | None) -> None:
        if barcodes_sufficient_for_guia(barcodes) or image_for_ocr is None:
            pages.append("")
            return
        pages.append(ocr_image(image_for_ocr))

    barcode_scale = _barcode_render_dpi() / 72
    ocr_scale = _ocr_render_dpi() / 72
    suffix = file_path.lower().rsplit(".", 1)[-1]
    if suffix == "pdf":
        if not os.path.isfile(file_path):
            raise RuntimeError(
                "Arquivo do documento ausente no servidor. "
                "Reenvie o PDF ou digitalize a guia novamente."
            )
        try:
            pdf, _repaired = open_pdf_document(file_path, persist_repair=True)
        except FileNotFoundError as error:
            raise RuntimeError(
                "Arquivo do documento ausente no servidor. "
                "Reenvie o PDF ou digitalize a guia novamente."
            ) from error
        except (ValueError, OSError, RuntimeError) as error:
            message = str(error) or "Nao foi possivel abrir este PDF para OCR."
            if "ausente" in message.lower():
                raise
            raise RuntimeError(
                "Nao foi possivel abrir este PDF para OCR. "
                "O arquivo sera marcado para reenvio."
            ) from error
        if len(pdf) > MAX_OCR_PAGES:
            pdf.close()
            raise RuntimeError(
                "O documento excede o limite de %s paginas para OCR."
                % MAX_OCR_PAGES
            )
        try:
            for page in pdf:
                width, height = page.get_size()
                if _page_exceeds_pixel_limit(width, height, barcode_scale):
                    raise RuntimeError(
                        "Uma pagina excede o limite de resolucao para leitura."
                    )
                barcode_image = page.render(scale=barcode_scale).to_pil()
                barcodes.extend(_decode_barcodes(barcode_image, barcode_reader))
                hi_res_image = None
                if (
                    not barcodes_sufficient_for_guia(barcodes)
                    and ocr_scale != barcode_scale
                ):
                    if _page_exceeds_pixel_limit(width, height, ocr_scale):
                        raise RuntimeError(
                            "Uma pagina excede o limite de resolucao para leitura."
                        )
                    hi_res_image = page.render(scale=ocr_scale).to_pil()
                    barcodes.extend(_decode_barcodes(hi_res_image, barcode_reader))
                image_for_ocr = None
                if not barcodes_sufficient_for_guia(barcodes):
                    if hi_res_image is not None:
                        image_for_ocr = hi_res_image
                    elif ocr_scale != barcode_scale:
                        if _page_exceeds_pixel_limit(width, height, ocr_scale):
                            raise RuntimeError(
                                "Uma pagina excede o limite de resolucao para OCR."
                            )
                        image_for_ocr = page.render(scale=ocr_scale).to_pil()
                    else:
                        image_for_ocr = barcode_image
                after_barcode_read(image_for_ocr)
        finally:
            pdf.close()
    else:
        try:
            with Image.open(file_path) as image:
                frame_count = getattr(image, "n_frames", 1)
                if frame_count > MAX_OCR_PAGES:
                    raise RuntimeError(
                        "O documento excede o limite de %s paginas para OCR."
                        % MAX_OCR_PAGES
                    )
                for frame in range(frame_count):
                    image.seek(frame)
                    page_image = image.copy()
                    if page_image.width * page_image.height > MAX_IMAGE_PIXELS:
                        raise RuntimeError(
                            "Uma pagina excede o limite de resolucao para OCR."
                        )
                    # Fotos (WhatsApp): contraste ajuda o Tesseract.
                    try:
                        page_image = ImageOps.exif_transpose(page_image)
                        page_image = ImageOps.autocontrast(page_image.convert("RGB"), cutoff=1)
                    except Exception:  # noqa: BLE001
                        pass
                    barcodes.extend(_decode_barcodes(page_image, barcode_reader))
                    image_for_ocr = (
                        None
                        if barcodes_sufficient_for_guia(barcodes)
                        else page_image
                    )
                    after_barcode_read(image_for_ocr)
        except (OSError, ValueError) as error:
            raise RuntimeError("Nao foi possivel abrir esta imagem para OCR.") from error

    text = "\n".join(pages).strip()
    detected_guia = resolve_detected_guia(barcodes, text)
    return text, detected_guia, barcode_warning