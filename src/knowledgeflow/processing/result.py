"""Versioned output contract consumed by downstream applications such as Sylla.

Compatible additions bump the minor version. Removing a field or changing its meaning requires
a new major version, published next to the old one.
"""

from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from knowledgeflow import __version__
from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.domain.models import ChunkingOptions, ContentType, Job, Timestamp, utc_now
from knowledgeflow.processing.chunking import chunk_spans
from knowledgeflow.processing.extraction import ExtractedDocument

SCHEMA_VERSION: Literal["1.0"] = "1.0"
_PAGE_SEPARATOR = "\n\n"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class SourceDocument(_Model):
    document_id: UUID
    filename: str | None
    content_type: ContentType
    size_bytes: int
    sha256: str = Field(description="SHA-256 of the original uploaded bytes.")
    page_count: int | None = Field(description="Null for formats without pages.")


class PageSpan(_Model):
    page_number: int = Field(ge=1)
    char_start: int
    char_end: int


class Chunk(_Model):
    chunk_id: str = Field(description="Deterministic: same document and index, same identifier.")
    index: int
    text: str = Field(description="Equal to text[char_start:char_end].")
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    sha256: str = Field(description="SHA-256 of the UTF-8 encoded chunk text.")


class ProcessingInfo(_Model):
    job_id: UUID
    attempt: int
    correlation_id: str
    processed_at: Timestamp
    processor_version: str
    extractor: str
    chunking: ChunkingOptions


class ProcessingResult(_Model):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    document: SourceDocument
    text: str = Field(description="Normalised text. Offsets count Unicode code points.")
    pages: list[PageSpan]
    chunks: list[Chunk]
    processing: ProcessingInfo


def build_result(
    job: Job, data: bytes, extracted: ExtractedDocument, *, max_chunks: int
) -> ProcessingResult:
    parts: list[str] = []
    pages: list[PageSpan] = []
    offset = 0
    for page in extracted.pages:
        if parts:
            offset += len(_PAGE_SEPARATOR)
        end = offset + len(page.text)
        if page.number is not None:
            pages.append(PageSpan(page_number=page.number, char_start=offset, char_end=end))
        parts.append(page.text)
        offset = end
    text = _PAGE_SEPARATOR.join(parts)

    chunks: list[Chunk] = []
    first = 0  # Chunks advance monotonically, so earlier pages never need another look.
    for index, span in enumerate(chunk_spans(text, job.chunking)):
        if index >= max_chunks:  # Small chunks with a large overlap multiply the output size.
            raise DocumentError(
                FailureCode.LIMIT_EXCEEDED, "Too many chunks. Use a larger chunk size."
            )
        while first < len(pages) and pages[first].char_end <= span.start:
            first += 1
        last = first
        while last + 1 < len(pages) and pages[last + 1].char_start < span.end:
            last += 1
        body = text[span.start : span.end]
        chunks.append(
            Chunk(
                chunk_id=f"{job.document_id}-{index:05d}",
                index=index,
                text=body,
                char_start=span.start,
                char_end=span.end,
                page_start=pages[first].page_number if pages else None,
                page_end=pages[last].page_number if pages else None,
                sha256=sha256(body.encode()).hexdigest(),
            )
        )
    return ProcessingResult(
        document=SourceDocument(
            document_id=job.document_id,
            filename=job.filename,
            content_type=job.content_type,
            size_bytes=len(data),
            sha256=sha256(data).hexdigest(),
            page_count=extracted.page_count,
        ),
        text=text,
        pages=pages,
        chunks=chunks,
        processing=ProcessingInfo(
            job_id=job.job_id,
            attempt=job.attempt,
            correlation_id=job.correlation_id,
            processed_at=utc_now(),
            processor_version=__version__,
            extractor=extracted.extractor,
            chunking=job.chunking,
        ),
    )
