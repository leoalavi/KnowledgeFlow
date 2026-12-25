"""Text extraction from untrusted documents."""

from dataclasses import dataclass

from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.domain.models import ContentType
from knowledgeflow.processing.isolation import ExtractionLimits, parse_pdf_isolated
from knowledgeflow.processing.text import normalise

_PDF_MAGIC = b"%PDF-"
_PDF_HEADER_WINDOW = 1024  # Real-world PDFs may have a little junk before the header.


@dataclass(frozen=True)
class ExtractedPage:
    number: int | None  # None when the format has no pages.
    text: str


@dataclass(frozen=True)
class ExtractedDocument:
    pages: list[ExtractedPage]
    page_count: int | None
    extractor: str


def extract(data: bytes, content_type: ContentType, limits: ExtractionLimits) -> ExtractedDocument:
    if not data.strip():
        raise DocumentError(FailureCode.EMPTY_DOCUMENT, "The document is empty.")
    match content_type:
        case ContentType.PDF:
            document = _extract_pdf(data, limits)
        case ContentType.TEXT:
            document = _extract_text(data, limits)
    if not any(page.text for page in document.pages):
        raise DocumentError(
            FailureCode.NO_EXTRACTABLE_TEXT,
            "No text could be extracted. Scanned documents require OCR, which is not supported.",
        )
    return document


def _extract_pdf(data: bytes, limits: ExtractionLimits) -> ExtractedDocument:
    if _PDF_MAGIC not in data[:_PDF_HEADER_WINDOW]:
        raise DocumentError(FailureCode.CONTENT_TYPE_MISMATCH, "The file is not a PDF document.")
    texts = parse_pdf_isolated(data, limits)
    pages = [ExtractedPage(number, text) for number, text in enumerate(texts, start=1)]
    return ExtractedDocument(pages=pages, page_count=len(pages), extractor="pypdf")


def _extract_text(data: bytes, limits: ExtractionLimits) -> ExtractedDocument:
    # Decoding is linear in a size that was already checked, so it needs no isolation.
    if data.startswith(_PDF_MAGIC):
        raise DocumentError(FailureCode.CONTENT_TYPE_MISMATCH, "The file is a PDF, not plain text.")
    # UTF-16 is accepted only with a byte order mark. Guessing legacy encodings would silently
    # corrupt text, so anything else must be valid UTF-8.
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        raise DocumentError(
            FailureCode.UNSUPPORTED_ENCODING, "Text files must be UTF-8, or UTF-16 with a BOM."
        ) from None
    if "\x00" in text:
        raise DocumentError(FailureCode.CONTENT_TYPE_MISMATCH, "The file contains binary data.")
    if len(text) > limits.max_chars:
        raise DocumentError(FailureCode.LIMIT_EXCEEDED, "Extracted text exceeds the limit.")
    page = ExtractedPage(number=None, text=normalise(text))
    return ExtractedDocument(pages=[page], page_count=None, extractor="text")
