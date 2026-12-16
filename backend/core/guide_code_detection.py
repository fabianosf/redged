from __future__ import annotations

import re

_GUIA_LABEL_RE = re.compile(
    r"(?:guia|n[ºo°\.]|numero|num\.?)\s*[:\-]?\s*(\d{8,12})",
    re.IGNORECASE,
)
_GLOBUS_TEN_RE = re.compile(r"\b(47\d{8})\b")
_TEN_DIGIT_RE = re.compile(r"\b(\d{10})\b")
_EIGHT_TO_TWELVE_RE = re.compile(r"\b(\d{8,12})\b")


def _digits_only(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def _score_guia_candidate(digits: str) -> int:
    if not digits or len(digits) < 8 or len(digits) > 12:
        return -1
    score = len(digits)
    if len(digits) == 10:
        score += 5
    if digits.startswith("47") and len(digits) == 10:
        score += 10
    return score


def pick_guia_from_barcodes(values: list[str]) -> str:
    best = ""
    best_score = -1
    seen: set[str] = set()
    for raw in values:
        raw = str(raw or "").strip()
        if not raw or raw in seen:
            continue
        seen.add(raw)
        digits = _digits_only(raw)
        if digits:
            candidate = digits
        elif raw.isdigit():
            candidate = raw
        else:
            continue
        score = _score_guia_candidate(candidate)
        if score > best_score:
            best_score = score
            best = candidate
    return best


def pick_guia_from_ocr_text(text: str) -> str:
    if not text or not str(text).strip():
        return ""
    body = str(text)
    candidates: list[tuple[int, str]] = []

    def add(match: re.Match[str], bonus: int = 0) -> None:
        digits = match.group(1)
        score = _score_guia_candidate(digits)
        if score >= 0:
            candidates.append((score + bonus, digits))

    for match in _GUIA_LABEL_RE.finditer(body):
        add(match, bonus=15)
    for match in _GLOBUS_TEN_RE.finditer(body):
        add(match, bonus=12)
    for match in _TEN_DIGIT_RE.finditer(body):
        add(match, bonus=8)
    for match in _EIGHT_TO_TWELVE_RE.finditer(body):
        add(match, bonus=0)

    if not candidates:
        return ""
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def barcodes_sufficient_for_guia(values: list[str]) -> bool:
    """True when barcodes yield a guide number strong enough to skip OCR (>= 10 digits)."""
    code = pick_guia_from_barcodes(values)
    if not code:
        return False
    return _score_guia_candidate(code) >= 15


def resolve_detected_guia(barcodes: list[str], ocr_text: str) -> str:
    from_barcode = pick_guia_from_barcodes(barcodes)
    if from_barcode:
        return from_barcode
    return pick_guia_from_ocr_text(ocr_text)
