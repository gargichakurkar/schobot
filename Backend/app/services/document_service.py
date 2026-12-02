from __future__ import annotations

import re
import logging

from app.services.certificate_knowledge import CertificateType, retrieve_sources
from app.services.ocr_service import (
    InvalidDocumentError,
    OCRService,
)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_SUPPORTED_FILES = {
    ".pdf": ("application/pdf", b"%PDF-"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
}
_DATE_TOKEN = r"[0-9०-९]{1,2}[/-][0-9०-९]{1,2}[/-][0-9०-९]{2,4}"
_CERTIFICATE_NUMBER_RE = re.compile(
    r"(?:(?:certificate\s*(?:no\.?|number|id)|प्रमाणपत्र\s+क्रमांक)"
    r"(?:\s*/\s*(?:certificate\s*(?:no\.?|number|id)))?)\s*[:.\-]?\s*"
    r"([A-Z0-9०-९][A-Z0-9०-९/\-]{1,79})",
    re.IGNORECASE,
)
_ISSUE_LABEL_DATE_RE = re.compile(
    rf"(?:date\s+of\s+issue|issued\s+on|issue\s+date|जारी\s+केल्याची\s+तारीख)\s*"
    rf"[:.\-]?\s*({_DATE_TOKEN})",
    re.IGNORECASE,
)
_DATE_RE = re.compile(_DATE_TOKEN)
_VALIDITY_LABEL_RE = re.compile(
    r"(?:valid\s*(?:up\s*to|until|till)|expiry\s*date|वैधता|वैध\s+दिनांक)",
    re.IGNORECASE,
)
_VALIDITY_LABEL_DATE_RE = re.compile(
    rf"(?:valid\s*(?:up\s*to|until|till)|validity\s*(?:date|up\s*to)?|expiry\s*date|"
    rf"वैधता(?:\s+(?:दिनांक|तारीख))?|वैध\s+(?:दिनांक|तारीख))\s*[:.\-/]?\s*({_DATE_TOKEN})",
    re.IGNORECASE,
)
_INCOME_RE = re.compile(
    r"(?:annual\s+(?:family\s+)?income|family\s+income|income|"
    r"वार्षिक\s+कौटुंबिक\s+उत्पन्न|कौटुंबिक\s+उत्पन्न|उत्पन्न)"
    r"(?:\s+of)?\s*(?:[:.\-]|=)?\s*(?:rs\.?|inr|₹|रु\.?|रुपये)?\s*"
    r"([0-9०-९][0-9०-९,]*(?:\.[0-9०-९]+)?)",
    re.IGNORECASE,
)


def _normalise_digits(value: str) -> str:
    marathi_digits = str.maketrans("०१२३४५६७८९", "0123456789")
    return value.translate(marathi_digits)


def _normalise_income(value: str) -> str:
    value = _normalise_digits(value).replace(",", "").strip()
    if value.endswith(".0"):
        value = value[:-2]
    return value


def _clean_candidate(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip(" \t:;,.-/")


def _deduplicate_candidates(field_name: str, candidates: list[str], text: str) -> list[str]:
    """Remove repeated OCR representations before deciding there is a conflict."""
    unique: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        candidate = _clean_candidate(candidate)
        if not candidate:
            continue
        if field_name == "annual_income":
            key = _normalise_income(candidate)
        elif field_name in {"issue_date", "valid_up_to_date"}:
            key = _normalise_digits(candidate).replace("-", "/")
        else:
            key = re.sub(r"[^\w]+", "", candidate, flags=re.UNICODE).casefold()
        if key and key not in seen:
            seen.add(key)
            unique.append(candidate)

    # Bilingual certificates often contain a Devanagari value followed by its
    # English transliteration. The English candidate is the reviewable
    # canonical value; do not call the language pair a conflict.
    if field_name in {"applicant_name", "issuing_authority"} and "/" in text:
        latin = [value for value in unique if re.search(r"[A-Za-z]", value)]
        devanagari = [value for value in unique if re.search(r"[\u0900-\u097F]", value)]
        if latin and devanagari:
            return latin
    return unique


def _field_candidates(field_name: str, text: str) -> list[str]:
    """Extract reviewable candidates without treating OCR text as authoritative."""
    if field_name == "applicant_name":
        patterns = (
            r"(?:applicant(?:'s)?\s+name|name\s+of\s+(?:the\s+)?applicant|अर्जदाराचे\s+नाव)\s*[:.\-]?\s*"
            r"([A-Za-z][A-Za-z.'-]*(?:\s+[A-Za-z][A-Za-z.'-]*){1,5})",
            r"(?:Mr|Mrs|Ms|Miss)\.?\s+([A-Za-z][A-Za-z.'-]*(?:\s+[A-Za-z][A-Za-z.'-]*){1,5})",
            r"श्री\.?\s+([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){1,5})",
        )
        stop_words = re.compile(
            r"\s+(?:certificate|प्रमाणपत्र|certificate\s+no|valid|date|annual|income|"
            r"जारी|वैध|यांचे|यांचा|याची|आहे|वार्षिक|उत्पन्न)",
            re.IGNORECASE,
        )
        values = []
        for pattern in patterns:
            for match in re.finditer(pattern, text, re.IGNORECASE):
                value = stop_words.split(match.group(1), maxsplit=1)[0]
                value = _clean_candidate(value)
                if value and value not in values:
                    values.append(value)
        return values

    if field_name == "certificate_number":
        return [_clean_candidate(match.group(1)) for match in _CERTIFICATE_NUMBER_RE.finditer(text)]

    if field_name == "issue_date":
        labelled = [match.group(1) for match in _ISSUE_LABEL_DATE_RE.finditer(text)]
        if labelled:
            return [_normalise_digits(value) for value in labelled]

        certificate_position = text.lower().find("certificate")
        values = []
        for match in _DATE_RE.finditer(text):
            preceding = text[max(0, match.start() - 60):match.start()]
            if _VALIDITY_LABEL_RE.search(preceding):
                continue
            if certificate_position >= 0 and match.start() < certificate_position:
                continue
            value = _normalise_digits(match.group(0))
            if value not in values:
                values.append(value)
        return values[:1]

    if field_name == "valid_up_to_date":
        return [
            _normalise_digits(match.group(1))
            for match in _VALIDITY_LABEL_DATE_RE.finditer(text)
        ]

    if field_name == "issuing_authority":
        pattern = re.compile(
            r"(?:issuing\s+authority|issued\s+by|जारी\s+करणारा\s+प्राधिकारी|"
            r"जारी\s+करणारे\s+प्राधिकरण)\s*(?:/\s*)?[:.\-]?\s*"
            r"(?:issuing\s+authority\s*)?[:.\-]?\s*"
            r"(.{2,120}?)(?=\s*(?:[.;/]|\n|certificate|प्रमाणपत्र|date|valid|annual|income|"
            r"वार्षिक|उत्पन्न|$))",
            re.IGNORECASE | re.DOTALL,
        )
        return [_clean_candidate(match.group(1)) for match in pattern.finditer(text)]

    if field_name == "annual_income":
        return [_normalise_income(match.group(1)) for match in _INCOME_RE.finditer(text)]

    return []


class UploadTooLargeError(ValueError):
    pass


class UnsupportedMediaTypeError(ValueError):
    pass


class DocumentService:
    def __init__(self, db=None, ocr_service: OCRService | None = None) -> None:
        self.db = db
        self.ocr_service = ocr_service or OCRService()

    def scan_document(
        self,
        *,
        certificate_type: CertificateType,
        filename: str,
        content_type: str,
        file_bytes: bytes,
    ) -> dict:
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            raise UploadTooLargeError("File exceeds the 10 MB upload limit.")
        if not file_bytes:
            raise InvalidDocumentError("The uploaded file is empty.")

        suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        supported_file = _SUPPORTED_FILES.get(suffix)
        if supported_file is None:
            raise UnsupportedMediaTypeError("Only PDF, JPG and PNG files are supported.")

        expected_type, signature = supported_file
        actual_format = "pdf" if file_bytes.startswith(b"%PDF-") else "image"
        if expected_type != "application/pdf":
            try:
                from PIL import Image
                from io import BytesIO
                with Image.open(BytesIO(file_bytes)) as image:
                    actual_format = image.format or "unknown"
                    logger.info(
                        "Certificate scan filename=%s mime_type=%s byte_count=%d detected_format=%s dimensions=%sx%s decode_succeeded=true",
                        filename,
                        content_type or "unknown",
                        len(file_bytes),
                        actual_format,
                        image.width,
                        image.height,
                    )
            except Exception:
                logger.info(
                    "Certificate scan filename=%s mime_type=%s byte_count=%d detected_format=%s decode_succeeded=false",
                    filename,
                    content_type or "unknown",
                    len(file_bytes),
                    actual_format,
                )
        else:
            logger.info(
                "Certificate scan filename=%s mime_type=%s byte_count=%d detected_format=%s decode_succeeded=true",
                filename,
                content_type or "unknown",
                len(file_bytes),
                actual_format,
            )
        if content_type and content_type not in (expected_type, "application/octet-stream"):
            raise UnsupportedMediaTypeError("The uploaded file type does not match its content.")
        if not file_bytes.startswith(signature):
            raise InvalidDocumentError("The file contents do not match a supported file format.")

        extracted = self.ocr_service.extract_text(file_bytes, expected_type)
        logger.info(
            "Certificate extraction filename=%s text_length=%d selected_text_empty=%s",
            filename,
            len(extracted.text),
            not bool(extracted.text.strip()),
        )
        fields: dict[str, dict[str, str | None]] = {}
        missing_information = []
        uncertain_fields = []
        possible_inconsistencies = []

        for field_name in (
            "applicant_name",
            "certificate_number",
            "issue_date",
            "valid_up_to_date",
            "issuing_authority",
            "annual_income",
        ):
            matches = _deduplicate_candidates(
                field_name,
                _field_candidates(field_name, extracted.text),
                extracted.text,
            )
            if not matches:
                fields[field_name] = {
                    "value": None,
                    "status": "not_detected",
                    "evidence": None,
                }
                missing_information.append(field_name)
                continue

            evidence_value = matches[0]
            fields[field_name] = {
                "value": evidence_value,
                "status": "needs_review",
                "evidence": evidence_value,
            }
            uncertain_fields.append(field_name)
            if len(matches) > 1:
                possible_inconsistencies.append(
                    {
                        "field": field_name,
                        "message": "Multiple different values were detected; please compare them with the original.",
                    }
                )

        sources = retrieve_sources(
            certificate_type,
            query=(
                f"{certificate_type.value} certificate official guidance "
                f"application evidence {extracted.text[:5000]}"
            ),
        )
        return {
            "status": "needs_manual_review",
            "certificate_type": certificate_type.value,
            "fields": fields,
            "missing_information": missing_information,
            "uncertain_fields": uncertain_fields,
            "possible_inconsistencies": possible_inconsistencies,
            "source_references": sources,
            "extraction": {
                "method": extracted.method,
                "pages_processed": extracted.pages_processed,
                "warnings": list(dict.fromkeys(extracted.warnings)),
            },
            "requirement_check": {
                "status": "not_evaluated",
                "message": (
                    "Relevant passages are retrieved from the approved official source "
                    "corpus. The available sources do not define a complete issued-certificate "
                    "field standard, so requirements are not evaluated."
                ),
            },
            "limitations": [
                "OCR text and detected fields may be incorrect; review them against the original.",
                "This scan does not verify authenticity, digital signatures, QR codes or legal validity.",
                "The uploaded certificate, extracted text and corrections are not persisted or indexed.",
            ],
        }
