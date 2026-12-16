"""Cliente LLM OpenAI-compatible para classificar documentos de departamento.

Chave e endpoint so por ambiente (nunca commitados):
  REDGED_LLM_ENABLED=1
  REDGED_LLM_API_KEY=...
  REDGED_LLM_BASE_URL=https://api.groq.com/openai/v1
  REDGED_LLM_MODEL=qwen/qwen3.8-27b
  REDGED_LLM_VISION_MODEL=qwen/qwen3.8-27b
  REDGED_LLM_PROMPT_PATH=  (opcional; padrao: core/prompts/prompt_classificador.txt)
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from core.integrations.doc_hints import extract_document_hints, mask_pii_in_text
from core.integrations.document_types_catalog import (
    ALLOWED_DOCUMENT_TYPE_SET,
    ALLOWED_DOCUMENT_TYPES,
    HUMAN_REVIEW_CONFIDENCE,
    LLM_OCR_CHAR_LIMIT,
)

logger = logging.getLogger(__name__)

_DEFAULT_PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "prompt_classificador.txt"


def llm_enabled() -> bool:
    return os.environ.get("REDGED_LLM_ENABLED", "0").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def llm_api_key() -> str:
    return os.environ.get("REDGED_LLM_API_KEY", "").strip()


def llm_base_url() -> str:
    return (
        os.environ.get("REDGED_LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
        or "https://api.openai.com/v1"
    )


def llm_model() -> str:
    raw = os.environ.get("REDGED_LLM_MODEL", "").strip()
    if raw:
        return raw
    base = llm_base_url().lower()
    # Groq: qwen3.8 cobre texto+visao.
    if "groq.com" in base:
        return "qwen/qwen3.8-27b"
    # DeepSeek: deepseek-chat foi descontinuado; flash cobre texto+visao.
    if "deepseek" in base:
        return "deepseek-flash"
    return "gpt-4o-mini"


def llm_vision_model() -> str:
    """Modelo com visao (Groq qwen / DeepSeek flash). Vazio = usa llm_model()."""
    raw = os.environ.get("REDGED_LLM_VISION_MODEL", "").strip()
    if raw:
        return raw
    base = llm_base_url().lower()
    model = llm_model().lower()
    if "groq.com" in base:
        if "qwen" in model or "vision" in model or "llama-4" in model:
            return llm_model()
        return "qwen/qwen3.8-27b"
    # DeepSeek: deepseek-chat e so texto; flash tem visao.
    if "deepseek" in base or model.startswith("deepseek"):
        if "flash" in model or "vision" in model or "vl" in model:
            return llm_model()
        return "deepseek-flash"
    return llm_model()


def llm_timeout() -> float:
    raw = os.environ.get("REDGED_LLM_TIMEOUT", "20").strip()
    try:
        # Visao (fotos/PDF) precisa de mais tempo; teto 120s.
        return max(5.0, min(120.0, float(raw)))
    except ValueError:
        return 20.0


def llm_configured() -> bool:
    return llm_enabled() and bool(llm_api_key())


def prompt_path() -> Path:
    raw = os.environ.get("REDGED_LLM_PROMPT_PATH", "").strip()
    if raw:
        return Path(raw)
    return _DEFAULT_PROMPT


def load_classifier_prompt() -> str:
    path = prompt_path()
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        logger.warning("Prompt classificador indisponivel (%s): %s", path, error)
        return (
            "Classifique o documento. Responda APENAS JSON com campos "
            "tipo, tipos_secundarios, confianca, evidencias, segunda_hipotese, "
            "qualidade_leitura, observacao, folder_name_hint.\n"
            "Tipos: {{TIPOS_PERMITIDOS}}\nPistas:\n{{PISTAS}}\n"
            "Arquivo: {{NOME_ARQUIVO}}\nOCR:\n{{TEXTO_OCR}}"
        )


def _extract_json_object(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _normalize_tipo(value: Any) -> str:
    codigo = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    return codigo


def validate_classification_payload(
    parsed: dict[str, Any] | None,
    *,
    invalid_reason: str = "",
) -> dict[str, Any]:
    """Valida/normaliza JSON da LLM conforme o catalogo fixo."""
    if not isinstance(parsed, dict):
        return {
            "tipo": "ilegivel",
            "tipos_secundarios": [],
            "confianca": 0.0,
            "evidencias": [],
            "segunda_hipotese": {"tipo": "outro_documento", "motivo_descarte": invalid_reason or "JSON invalido"},
            "qualidade_leitura": "ruim",
            "revisao_humana": True,
            "observacao": invalid_reason or "Resposta LLM invalida",
            "folder_name_hint": "",
            "document_type_codigo": "ilegivel",
            "confidence": 0.0,
            "engine": "llm",
            "model": llm_model(),
        }

    tipo = _normalize_tipo(parsed.get("tipo") or parsed.get("document_type_codigo"))
    if tipo and tipo not in ALLOWED_DOCUMENT_TYPE_SET:
        tipo = "outro_documento"

    if not tipo:
        tipo = "outro_documento"

    secundarios: list[str] = []
    raw_sec = parsed.get("tipos_secundarios") or []
    if isinstance(raw_sec, list):
        for item in raw_sec[:5]:
            code = _normalize_tipo(item)
            if code in ALLOWED_DOCUMENT_TYPE_SET and code != tipo and code not in secundarios:
                secundarios.append(code)

    try:
        confianca = float(parsed.get("confianca", parsed.get("confidence", 0)) or 0)
    except (TypeError, ValueError):
        confianca = 0.0
    confianca = min(0.99, max(0.0, confianca))

    evidencias: list[str] = []
    raw_ev = parsed.get("evidencias") or []
    if isinstance(raw_ev, list):
        for item in raw_ev[:5]:
            text = mask_pii_in_text(str(item or "").strip())[:200]
            if text:
                evidencias.append(text)

    segunda = parsed.get("segunda_hipotese")
    if isinstance(segunda, dict):
        hip_tipo = _normalize_tipo(segunda.get("tipo"))
        if hip_tipo not in ALLOWED_DOCUMENT_TYPE_SET:
            hip_tipo = "outro_documento"
        segunda_hipotese = {
            "tipo": hip_tipo,
            "motivo_descarte": str(segunda.get("motivo_descarte") or "")[:200],
        }
    else:
        segunda_hipotese = {"tipo": "outro_documento", "motivo_descarte": ""}

    qualidade = str(parsed.get("qualidade_leitura") or "media").strip().lower()
    if qualidade not in ("boa", "media", "ruim"):
        qualidade = "media"

    revisao = bool(parsed.get("revisao_humana"))
    if confianca < HUMAN_REVIEW_CONFIDENCE:
        revisao = True
    if tipo in ("ilegivel", "outro_documento"):
        revisao = True

    observacao = str(parsed.get("observacao") or "")[:300]
    folder_hint = str(parsed.get("folder_name_hint") or "").strip()[:255]

    return {
        "tipo": tipo,
        "tipos_secundarios": secundarios,
        "confianca": confianca,
        "evidencias": evidencias,
        "segunda_hipotese": segunda_hipotese,
        "qualidade_leitura": qualidade,
        "revisao_humana": revisao,
        "observacao": observacao,
        "folder_name_hint": folder_hint,
        # Compatibilidade com HybridClassifier / testes existentes
        "document_type_codigo": tipo,
        "confidence": confianca,
        "engine": "llm",
        "model": llm_model(),
    }


def build_classifier_user_prompt(
    *,
    ocr_text: str,
    filename: str = "",
    hints: dict[str, Any] | None = None,
) -> str:
    template = load_classifier_prompt()
    hint_data = hints if hints is not None else extract_document_hints(ocr_text, filename)
    ocr_snip = (ocr_text or "")[:LLM_OCR_CHAR_LIMIT]
    return (
        template.replace("{{TIPOS_PERMITIDOS}}", ", ".join(ALLOWED_DOCUMENT_TYPES))
        .replace("{{PISTAS}}", hint_data.get("hint_text") or "- (nenhuma)")
        .replace("{{NOME_ARQUIVO}}", (filename or "")[:200] or "(sem nome)")
        .replace("{{TEXTO_OCR}}", ocr_snip or "(vazio)")
    )


def _post_chat(payload: dict[str, Any]) -> tuple[str | None, str]:
    """POST /chat/completions. Retorna (body, erro_curto)."""
    url = f"{llm_base_url()}/chat/completions"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {llm_api_key()}",
            # Cloudflare/Groq bloqueia o User-Agent padrao do urllib (erro 1010).
            "User-Agent": "RedGED-LLM/1.0 (+https://api.groq.com)",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=llm_timeout()) as response:
            return response.read().decode("utf-8", errors="replace"), ""
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:400]
        logger.warning("LLM classify HTTP %s: %s", error.code, detail)
        return None, "HTTP %s: %s" % (error.code, detail[:160])
    except Exception as error:  # noqa: BLE001
        logger.warning("LLM classify failed: %s", error)
        return None, str(error)[:160]


def _chat_completion(payload: dict[str, Any]) -> str | None:
    body, _err = _post_chat(payload)
    if body:
        return body
    # Retries: tira json_mode e/ou thinking (DeepSeek às vezes recusa a combinação).
    variants = []
    if "response_format" in payload or "thinking" in payload:
        soft = dict(payload)
        soft.pop("response_format", None)
        variants.append(soft)
    if "thinking" in payload:
        soft2 = dict(payload)
        soft2.pop("thinking", None)
        soft2.pop("response_format", None)
        variants.append(soft2)
    for variant in variants:
        body, _err = _post_chat(variant)
        if body:
            return body
    return None


def _pil_to_jpeg_data_url(img, *, max_side: int = 1280) -> str | None:
    """Redimensiona PIL Image e devolve data URL JPEG."""
    import base64
    import io

    from PIL import Image, ImageOps

    try:
        img = ImageOps.exif_transpose(img)
    except Exception:  # noqa: BLE001
        pass
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    elif img.mode == "L":
        img = img.convert("RGB")
    w, h = img.size
    longest = max(w, h)
    if longest > max_side:
        scale = max_side / float(longest)
        img = img.resize(
            (max(1, int(w * scale)), max(1, int(h * scale))),
            Image.Resampling.LANCZOS,
        )
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/jpeg;base64,%s" % b64


def _image_data_url(image_path: str | Path, *, max_side: int = 1600) -> str | None:
    """Compacta imagem ou 1ª página de PDF e devolve data URL base64."""
    path = Path(image_path)
    if not path.is_file():
        return None
    suffix = path.suffix.lower()
    image_suffixes = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff", ".bmp"}
    try:
        if suffix in image_suffixes:
            from PIL import Image

            with Image.open(path) as img:
                return _pil_to_jpeg_data_url(img.copy(), max_side=max_side)
        if suffix == ".pdf":
            import pypdfium2

            pdf = pypdfium2.PdfDocument(str(path))
            try:
                if len(pdf) < 1:
                    return None
                page = pdf[0]
                # ~144 dpi: bom para CNH/RG sem estourar payload.
                rendered = page.render(scale=2.0).to_pil()
                return _pil_to_jpeg_data_url(rendered, max_side=max_side)
            finally:
                pdf.close()
    except Exception as error:  # noqa: BLE001
        logger.warning("LLM vision: falha ao ler %s: %s", path.name, error)
        return None
    return None


def classify_with_llm(
    *,
    ocr_text: str,
    filename: str,
    types: list[dict[str, str]] | None = None,
    precision: bool = False,
    hints: dict[str, Any] | None = None,
    image_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Classifica com prompt externo + pistas BR + JSON validado.

    Se OCR fraco e houver imagem, usa modelo com visao (DeepSeek flash etc.).
    `types` e mantido por compatibilidade (catalogo fixo e a fonte da verdade).
    """
    del types  # catalogo fixo; tipos do Acervo sao mapeados depois no HybridClassifier
    if not llm_configured():
        return None

    hint_data = hints if hints is not None else extract_document_hints(ocr_text, filename)
    user_prompt = build_classifier_user_prompt(
        ocr_text=ocr_text or "",
        filename=filename or "",
        hints=hint_data,
    )
    # System curto; detalhes ficam no prompt externo (user).
    system = (
        "Voce classifica documentos brasileiros. "
        "Responda APENAS com JSON valido conforme o formato pedido. "
        "Nao invente tipo fora da lista."
    )
    if precision:
        system += " Modo precisao: analise com maximo cuidado as evidencias e pistas."

    ocr_len = len((ocr_text or "").strip())
    path_suffix = Path(image_path).suffix.lower() if image_path else ""
    is_visual = path_suffix in {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".gif",
        ".tif",
        ".tiff",
        ".bmp",
        ".pdf",
    }
    # Fotos WhatsApp / PDF escaneado: OCR costuma falhar; visao e obrigatoria
    # no modo precisao ou quando o texto e curto/ruim.
    data_url = None
    use_vision = False
    want_vision = bool(image_path) and (
        precision or is_visual or ocr_len < 200
    )
    if want_vision:
        data_url = _image_data_url(image_path)
        use_vision = data_url is not None
    if use_vision:
        system += (
            " Ha uma imagem do documento anexada: use a imagem para identificar o tipo "
            "(RG, CNH, CPF, CTPS, etc). So use ilegivel se a imagem estiver inutil."
        )
        # detail=low: DeepSeek reduz para ~512px — mais rapido e estavel em WhatsApp.
        user_content: Any = [
            {"type": "text", "text": user_prompt},
            {"type": "image_url", "image_url": {"url": data_url, "detail": "low"}},
        ]
        model_name = llm_vision_model()
    else:
        user_content = user_prompt
        model_name = llm_model()

    def _build_payload(model: str, content: Any) -> dict[str, Any]:
        item: dict[str, Any] = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        # deepseek-flash: thinking ligado por padrao atrasa / atrapalha JSON.
        if "deepseek" in model.lower() or "deepseek" in llm_base_url().lower():
            item["thinking"] = {"type": "disabled"}
        if (
            "openai.com" in llm_base_url()
            or os.environ.get("REDGED_LLM_JSON_MODE", "1") == "1"
        ):
            item["response_format"] = {"type": "json_object"}
        return item

    started = time.monotonic()
    body = _chat_completion(_build_payload(model_name, user_content))
    # Se o modelo de visao falhar, tenta so texto (flash tambem serve texto).
    if not body and use_vision:
        fallback_model = llm_model()
        logger.warning(
            "LLM vision (%s) falhou; tentando texto (%s)",
            model_name,
            fallback_model,
        )
        body = _chat_completion(_build_payload(fallback_model, user_prompt))
        use_vision = False
        model_name = fallback_model
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if not body:
        return None

    try:
        envelope = json.loads(body)
        message = envelope.get("choices", [{}])[0].get("message", {}) or {}
        content = message.get("content") or ""
        # Fallback se thinking mode deixou o JSON so no reasoning_content.
        if not str(content).strip():
            content = message.get("reasoning_content") or ""
    except (json.JSONDecodeError, IndexError, AttributeError, TypeError):
        logger.warning(
            "LLM classify: envelope invalido tipo=%s conf=%s ms=%s",
            "ilegivel",
            0.0,
            elapsed_ms,
        )
        return validate_classification_payload(None, invalid_reason="envelope invalido")

    parsed = _extract_json_object(content)
    if not parsed:
        result = validate_classification_payload(None, invalid_reason="JSON invalido")
    else:
        result = validate_classification_payload(parsed)
    result["model"] = model_name
    result["vision"] = use_vision

    # Se o tipo existe no Acervo (passado via hints extras), nao forçamos aqui —
    # o HybridClassifier mapeia codigo → DocumentType.
    logger.info(
        "LLM classify: tipo=%s conf=%.2f revisao=%s qualidade=%s ms=%s vision=%s model=%s pistas=%s",
        result.get("tipo"),
        float(result.get("confianca") or 0),
        result.get("revisao_humana"),
        result.get("qualidade_leitura"),
        elapsed_ms,
        use_vision,
        model_name,
        (hint_data.get("hints") or [])[:5],
    )
    return result
