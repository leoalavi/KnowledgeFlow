"""Text extraction from untrusted documents."""

import io
import time
from collections.abc import Callable
from dataclasses import dataclass

from pypdf import PdfReader

from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.domain.models import ContentType
from knowledgeflow.processing.text import normalise

_PDF_MAGIC = b"%PDF-"
_PDF_HEADER_WINDOW = 1024  # Real-world PDFs may have a little junk before the header.


@dataclass(frozen=True)
class ExtractionLimits:
    max_pages: int
    max_chars: int
    deadline_seconds: float


@dataclass(frozen=True)
class ExtractedPage:
    number: int | None  # None when the format has no pages.
    text: str


@dataclass(frozen=True)
class ExtractedDocument:
    pages: list[ExtractedPage]
    page_count: int | None
    extractor: str


class _Budget:
    """Tracks time and output size, checked between units of work.

    This is cooperative: it cannot interrupt a single pathological page. An expired lease lets
    another worker take over, but does not stop this one. See the known gaps in SECURITY.md.
    """

    def __init__(self, limits: ExtractionLimits, clock: Callable[[], float]) -> None:
        self._limits = limits
        self._clock = clock
        self._expires = clock() + limits.deadline_seconds
        self._chars = 0

    def spend(self, chars: int) -> None:
        self._chars += chars
        if self._chars > self._limits.max_chars:
            raise DocumentError(FailureCode.LIMIT_EXCEEDED, "Extracted text exceeds the limit.")
        if self._clock() > self._expires:
            raise DocumentError(
                FailureCode.PROCESSING_TIMEOUT, "Processing deadline exceeded.", retryable=True
            )


def extract(
    data: bytes,
    content_type: ContentType,
    limits: ExtractionLimits,
    clock: Callable[[], float] = time.monotonic,
) -> ExtractedDocument:
    if not data.strip():
        raise DocumentError(FailureCode.EMPTY_DOCUMENT, "The document is empty.")
    budget = _Budget(limits, clock)
    looks_like_pdf = _PDF_MAGIC in data[:_PDF_HEADER_WINDOW]
    match content_type:
        case ContentType.PDF:
            if not looks_like_pdf:
                raise DocumentError(
                    FailureCode.CONTENT_TYPE_MISMATCH, "The file is not a PDF document."
                )
            document = _extract_pdf(data, limits, budget)
        case ContentType.TEXT:
            if data.startswith(_PDF_MAGIC):
                raise DocumentError(
                    FailureCode.CONTENT_TYPE_MISMATCH, "The file is a PDF, not plain text."
                )
            document = _extract_text(data, budget)
    if not any(page.text for page in document.pages):
        raise DocumentError(
            FailureCode.NO_EXTRACTABLE_TEXT,
            "No text could be extracted. Scanned documents require OCR, which is not supported.",
        )
    return document


def _extract_text(data: bytes, budget: _Budget) -> ExtractedDocument:
    # UTF-16 is accepted only with a byte order mark. Guessing legacy encodings would silently
    # corrupt text, so anything else must be valid UTF-8.
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError as exc:
        raise DocumentError(
            FailureCode.UNSUPPORTED_ENCODING, "Text files must be UTF-8, or UTF-16 with a BOM."
        ) from exc
    if "\x00" in text:
        raise DocumentError(FailureCode.CONTENT_TYPE_MISMATCH, "The file contains binary data.")
    budget.spend(len(text))
    page = ExtractedPage(number=None, text=normalise(text))
    return ExtractedDocument(pages=[page], page_count=None, extractor="text")


def _extract_pdf(data: bytes, limits: ExtractionLimits, budget: _Budget) -> ExtractedDocument:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise DocumentError(
                FailureCode.ENCRYPTED_DOCUMENT, "Password-protected PDFs are not supported."
            )
        page_count = len(reader.pages)
        if page_count > limits.max_pages:
            raise DocumentError(FailureCode.LIMIT_EXCEEDED, "The document has too many pages.")
        pages = []
        for number, page in enumerate(reader.pages, start=1):
            text = page.extract_text()
            budget.spend(len(text))
            pages.append(ExtractedPage(number=number, text=normalise(text)))
    except DocumentError, MemoryError:
        raise  # Running out of memory says nothing about the document, so it is not permanent.
    except Exception as exc:
        # pypdf surfaces many exception types for hostile input. Its messages can quote file
        # content, so only the type is kept.
        raise DocumentError(
            FailureCode.MALFORMED_DOCUMENT, f"The PDF could not be parsed ({type(exc).__name__})."
        ) from None
    if not pages:
        raise DocumentError(FailureCode.EMPTY_DOCUMENT, "The PDF has no pages.")
    return ExtractedDocument(pages=pages, page_count=page_count, extractor="pypdf")
