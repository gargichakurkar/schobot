from __future__ import annotations

import os
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from io import BytesIO
from math import sqrt
from time import monotonic
from typing import Any

try:
    import pytesseract
except ImportError:  # pragma: no cover
    pytesseract = None

logger = logging.getLogger(__name__)


def resolve_tesseract_binary() -> str | None:
    """Resolve the Tesseract binary path from TESSERACT_CMD or system PATH.

    Validates that the target path exists and has executable permissions.
    """
    custom_cmd = os.environ.get("TESSERACT_CMD", "").strip().strip('"')
    if custom_cmd:
        if os.path.isfile(custom_cmd) and (os.name == "nt" or os.access(custom_cmd, os.X_OK)):
            return custom_cmd
        resolved = shutil.which(custom_cmd)
        if resolved and (os.name == "nt" or os.access(resolved, os.X_OK)):
            return resolved

    found = shutil.which("tesseract")
    if found:
        return found

    # This is deliberately a Windows-only fallback. Linux deployments must
    # resolve Tesseract from PATH or TESSERACT_CMD (the Dockerfile installs it).
    if os.name == "nt":
        windows_path = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        if os.path.isfile(windows_path):
            return windows_path
    return None


# Initialize pytesseract command at module load if binary is available
if pytesseract is not None:
    _initial_bin = resolve_tesseract_binary()
    if _initial_bin and hasattr(pytesseract, "pytesseract") and hasattr(pytesseract.pytesseract, "tesseract_cmd"):
        pytesseract.pytesseract.tesseract_cmd = _initial_bin


MAX_PDF_PAGES = 15
MAX_IMAGE_PIXELS = 25_000_000
MAX_TEXT_CHARS = 100_000
OCR_TIMEOUT_SECONDS = 20
MAX_TOTAL_PDF_OCR_SECONDS = 90


class InvalidDocumentError(ValueError):
    pass


class OCRUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class OCRResult:
    text: str
    method: str
    pages_processed: int
    warnings: tuple[str, ...] = ()


class OCRService:
    def __init__(self) -> None:
        self.languages = os.environ.get("SCHOBOT_OCR_LANGUAGES", "eng+mar")

    def extract_text(self, file_bytes: bytes, file_type: str) -> OCRResult:
        if file_type == "application/pdf":
            result = self._extract_pdf(file_bytes)
        else:
            result = self._extract_image(file_bytes)

        text = result.text[:MAX_TEXT_CHARS]
        warnings = list(result.warnings)
        if len(result.text) > MAX_TEXT_CHARS:
            warnings.append("Extracted text was limited to the supported character maximum.")
        return OCRResult(
            text=text,
            method=result.method,
            pages_processed=result.pages_processed,
            warnings=tuple(warnings),
        )

    def _image_to_text(
        self,
        image: Any,
        timeout_seconds: float = OCR_TIMEOUT_SECONDS,
    ) -> str:
        if pytesseract is None:
            raise OCRUnavailableError(
                "Tesseract OCR library is not installed on the server."
            )
        binary = resolve_tesseract_binary()
        available_languages = self._available_languages(binary)
        logger.info(
            "OCR execution binary=%s available_languages=%s configured_languages=%s",
            binary or "unavailable",
            ",".join(available_languages) or "unavailable",
            self.languages,
        )
        if binary and hasattr(pytesseract, "pytesseract") and hasattr(pytesseract.pytesseract, "tesseract_cmd"):
            pytesseract.pytesseract.tesseract_cmd = binary

        try:
            text = pytesseract.image_to_string(
                image,
                lang=self.languages,
                timeout=timeout_seconds,
            )
            logger.info("OCR result text_length=%d", len(text))
            return text
        except getattr(pytesseract, "TesseractNotFoundError", Exception) as error:
            raise OCRUnavailableError(
                "Tesseract OCR is unavailable. Install Tesseract, set TESSERACT_CMD, "
                "or ensure it is available on PATH."
            ) from error
        except getattr(pytesseract, "TesseractError", Exception) as error:
            raise OCRUnavailableError(
                "Tesseract OCR or the configured eng+mar language data is unavailable. "
                "Install both English and Marathi traineddata files."
            ) from error

    @staticmethod
    def _available_languages(binary: str | None) -> list[str]:
        if not binary:
            return []
        try:
            result = subprocess.run(
                [binary, "--list-langs"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        if result.returncode != 0:
            return []
        return sorted(
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip() and not line.lower().startswith("list of available")
        )

    @staticmethod
    def _safe_preview(text: str, limit: int = 160) -> str:
        preview = re.sub(r"\s+", " ", text).strip()
        preview = re.sub(
            r"(?i)(applicant(?:'s)?\s+name|certificate\s+(?:no|number|id)|date\s+of\s+issue|issuing\s+authority|annual\s+(?:family\s+)?income)\s*[:.\-]?\s*[^,;]+",
            r"\1: [REDACTED]",
            preview,
        )
        return preview[:limit] + ("…" if len(preview) > limit else "")

    @staticmethod
    def _ocr_quality_score(text: str) -> tuple[int, int, int]:
        meaningful = len(re.findall(r"[\w\u0900-\u097f]", text, re.UNICODE))
        lines = sum(bool(line.strip()) for line in text.splitlines())
        return meaningful, lines, len(text.strip())

    @staticmethod
    def _preprocess_image(image: Any) -> Any:
        from PIL import Image, ImageEnhance, ImageOps

        image = ImageOps.exif_transpose(image)
        grayscale = ImageOps.grayscale(image)
        grayscale = ImageOps.autocontrast(grayscale)
        width, height = grayscale.size
        scale = 2 if max(width, height) < 2400 else 1
        if scale > 1 and width * height * scale * scale <= MAX_IMAGE_PIXELS:
            grayscale = grayscale.resize(
                (width * scale, height * scale),
                resample=Image.Resampling.LANCZOS,
            )
        return ImageEnhance.Contrast(grayscale).enhance(1.25)

    def _extract_image(self, file_bytes: bytes) -> OCRResult:
        try:
            from PIL import Image, UnidentifiedImageError
        except ImportError as error:
            raise OCRUnavailableError(
                "Image processing library (Pillow) is not installed on the server."
            ) from error
        try:
            with Image.open(BytesIO(file_bytes)) as source_image:
                if source_image.width * source_image.height > MAX_IMAGE_PIXELS:
                    raise InvalidDocumentError(
                        "Image dimensions exceed the supported 25-megapixel limit."
                    )
                logger.info(
                    "OCR image decoded dimensions=%sx%s format=%s",
                    source_image.width,
                    source_image.height,
                    source_image.format or "unknown",
                )
                original = source_image.convert("RGB")
                image = self._preprocess_image(original)
        except InvalidDocumentError:
            raise
        except (UnidentifiedImageError, OSError, getattr(Image, "DecompressionBombError", Exception)) as error:
            raise InvalidDocumentError("The uploaded image could not be decoded.") from error

        logger.info("OCR preprocessed image dimensions=%sx%s", image.width, image.height)
        try:
            original_text = self._image_to_text(original)
            preprocessed_text = self._image_to_text(image)
            text = max(
                (original_text, preprocessed_text),
                key=self._ocr_quality_score,
            )
            logger.info(
                "OCR image comparison original_length=%d preprocessed_length=%d selected_length=%d selected_text_empty=%s",
                len(original_text),
                len(preprocessed_text),
                len(text),
                not bool(text.strip()),
            )
        finally:
            original.close()
            image.close()
        warning = () if text.strip() else (
            "No readable text was detected. Try a sharper, well-lit image with the certificate text visible.",
        )
        return OCRResult(text=text, method="ocr", pages_processed=1, warnings=warning)

    def _extract_pdf(self, file_bytes: bytes) -> OCRResult:
        try:
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
        except ImportError as error:
            raise OCRUnavailableError(
                "PDF processing library (pypdf) is not installed on the server."
            ) from error
        try:
            reader = PdfReader(BytesIO(file_bytes), strict=False)
        except PdfReadError as error:
            raise InvalidDocumentError("The uploaded PDF could not be read.") from error

        if reader.is_encrypted:
            raise InvalidDocumentError("Password-protected PDFs are not supported.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise InvalidDocumentError(
                f"PDFs are limited to {MAX_PDF_PAGES} pages."
            )

        pages: list[str] = []
        methods: set[str] = set()
        warnings: list[str] = []
        pdfium_document = None
        ocr_deadline = monotonic() + MAX_TOTAL_PDF_OCR_SECONDS
        try:
            for page_index, source_page in enumerate(reader.pages):
                page_text = source_page.extract_text() or ""
                if len(page_text.strip()) < 20:
                    remaining_ocr_seconds = ocr_deadline - monotonic()
                    if remaining_ocr_seconds <= 0:
                        raise OCRUnavailableError(
                            "PDF OCR exceeded the 90-second processing limit."
                        )
                    if pdfium_document is None:
                        try:
                            import pypdfium2 as pdfium
                        except ImportError as error:
                            raise OCRUnavailableError(
                                "PDF page rendering is unavailable on the server."
                            ) from error
                        pdfium_document = pdfium.PdfDocument(file_bytes)

                    rendered_page = pdfium_document[page_index]
                    try:
                        page_width, page_height = rendered_page.get_size()
                        if page_width <= 0 or page_height <= 0:
                            raise InvalidDocumentError(
                                f"PDF page {page_index + 1} has invalid dimensions."
                            )
                        scale = min(
                            1.5,
                            sqrt(MAX_IMAGE_PIXELS / (page_width * page_height)),
                        )
                        bitmap = rendered_page.render(scale=scale)
                        try:
                            rendered_image = self._preprocess_image(bitmap.to_pil())
                            try:
                                page_text = self._image_to_text(
                                    rendered_image,
                                    timeout_seconds=min(
                                        OCR_TIMEOUT_SECONDS,
                                        remaining_ocr_seconds,
                                    ),
                                )
                            finally:
                                rendered_image.close()
                        finally:
                            bitmap.close()
                    finally:
                        rendered_page.close()

                    if ocr_deadline - monotonic() <= 0:
                        raise OCRUnavailableError(
                            "PDF OCR exceeded the 90-second processing limit."
                        )
                    methods.add("ocr")
                else:
                    methods.add("pdf_text")

                if page_text.strip():
                    pages.append(page_text)
                else:
                    warnings.append(f"No readable text was detected on page {page_index + 1}.")
        finally:
            if pdfium_document is not None:
                pdfium_document.close()

        text = "\n\n".join(pages)
        method = "+".join(sorted(methods)) if methods else "pdf_text"
        return OCRResult(
            text=text,
            method=method,
            pages_processed=len(reader.pages),
            warnings=tuple(warnings),
        )
