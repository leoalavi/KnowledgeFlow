import json
import random
from itertools import pairwise
from pathlib import Path
from uuid import uuid7

import pytest
from pydantic import ValidationError

from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.domain.models import ChunkingOptions, ContentType, Job, JobStatus, utc_now
from knowledgeflow.processing import chunking
from knowledgeflow.processing import result as results
from knowledgeflow.processing.extraction import ExtractedDocument, ExtractionLimits, extract
from knowledgeflow.processing.text import normalise
from scripts.export_contracts import CONTRACTS, contracts, render
from tests.documents import encrypted_pdf, pdf


def chunk_spans(text: str, options: ChunkingOptions) -> list[chunking.Span]:
    return list(chunking.chunk_spans(text, options))


def build_result(
    job: Job, data: bytes, document: ExtractedDocument, max_chunks: int = 1_000
) -> results.ProcessingResult:
    return results.build_result(job, data, document, max_chunks=max_chunks)


LIMITS = ExtractionLimits(max_pages=10, max_chars=10_000, deadline_seconds=60)


def failure_code(data: bytes, content_type: ContentType, limits: ExtractionLimits = LIMITS) -> str:
    with pytest.raises(DocumentError) as caught:
        extract(data, content_type, limits)
    return caught.value.code


class TestNormalise:
    def test_unifies_newlines_and_spaces(self) -> None:
        assert normalise(" a \t b\r\nc\r\n\r\n\r\n\r\nd ") == "a b\nc\n\nd"

    def test_expands_ligatures_but_keeps_superscripts(self) -> None:
        assert normalise("ﬁnal x²") == "final x²"

    def test_keeps_the_zero_width_non_joiner_used_in_persian(self) -> None:
        assert normalise("می\u200cخواهم") == "می\u200cخواهم"

    def test_drops_control_characters_and_soft_hyphens(self) -> None:
        assert normalise("a\x07b\u00adc") == "abc"


class TestExtraction:
    def test_pdf_keeps_page_numbers(self) -> None:
        document = extract(pdf("First page", "Second page"), ContentType.PDF, LIMITS)
        assert [(p.number, p.text) for p in document.pages] == [
            (1, "First page"),
            (2, "Second page"),
        ]
        assert document.page_count == 2

    def test_blank_pages_do_not_shift_page_numbers(self) -> None:
        document = extract(pdf("One", "", "Three"), ContentType.PDF, LIMITS)
        assert [p.text for p in document.pages] == ["One", "", "Three"]

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
    def test_text_encodings(self, encoding: str) -> None:
        document = extract("Café سلام".encode(encoding), ContentType.TEXT, LIMITS)
        assert document.pages[0].text == "Café سلام"
        assert document.page_count is None

    @pytest.mark.parametrize(
        ("data", "content_type", "code"),
        [
            (b"", ContentType.TEXT, FailureCode.EMPTY_DOCUMENT),
            (b" \n\t ", ContentType.TEXT, FailureCode.EMPTY_DOCUMENT),
            (b"\xe9t\xe9 latin-1", ContentType.TEXT, FailureCode.UNSUPPORTED_ENCODING),
            (b"abc\x00def", ContentType.TEXT, FailureCode.CONTENT_TYPE_MISMATCH),
            (b"%PDF-1.7 ...", ContentType.TEXT, FailureCode.CONTENT_TYPE_MISMATCH),
            (b"plain text", ContentType.PDF, FailureCode.CONTENT_TYPE_MISMATCH),
            (b"%PDF-1.7\ngarbage", ContentType.PDF, FailureCode.MALFORMED_DOCUMENT),
        ],
    )
    def test_rejects_bad_input(self, data: bytes, content_type: ContentType, code: str) -> None:
        assert failure_code(data, content_type) == code

    def test_rejects_truncated_pdf(self) -> None:
        data = pdf("Some text")
        assert failure_code(data[: len(data) // 4], ContentType.PDF) in {
            FailureCode.MALFORMED_DOCUMENT,
            FailureCode.EMPTY_DOCUMENT,
            FailureCode.NO_EXTRACTABLE_TEXT,
        }

    def test_rejects_encrypted_pdf(self) -> None:
        assert failure_code(encrypted_pdf("x"), ContentType.PDF) == FailureCode.ENCRYPTED_DOCUMENT

    def test_reports_pdf_without_text(self) -> None:
        assert failure_code(pdf("", ""), ContentType.PDF) == FailureCode.NO_EXTRACTABLE_TEXT

    def test_enforces_page_and_character_limits(self) -> None:
        few_pages = ExtractionLimits(max_pages=1, max_chars=100, deadline_seconds=60)
        assert failure_code(pdf("a", "b"), ContentType.PDF, few_pages) == "LIMIT_EXCEEDED"
        assert failure_code(b"x" * 101, ContentType.TEXT, few_pages) == "LIMIT_EXCEEDED"

    def test_deadline_is_a_retryable_failure(self) -> None:
        ticks = iter([0.0, 1.0, 61.0])
        with pytest.raises(DocumentError) as caught:
            extract(pdf("a", "b"), ContentType.PDF, LIMITS, clock=lambda: next(ticks))
        assert caught.value.code == FailureCode.PROCESSING_TIMEOUT
        assert caught.value.retryable


class TestChunking:
    def test_short_text_is_one_chunk(self) -> None:
        assert [(s.start, s.end) for s in chunk_spans("Hello.", ChunkingOptions())] == [(0, 6)]

    def test_empty_text_has_no_chunks(self) -> None:
        assert chunk_spans("", ChunkingOptions()) == []

    def test_text_of_exactly_the_maximum_size_is_one_chunk(self) -> None:
        options = ChunkingOptions(max_chars=100, overlap_chars=0)
        assert len(chunk_spans("x" * 100, options)) == 1
        assert len(chunk_spans("x" * 101, options)) == 2

    def test_prefers_paragraphs_then_sentences(self) -> None:
        options = ChunkingOptions(max_chars=100, overlap_chars=0)
        paragraphs = "a" * 60 + "\n\n" + "b" * 20 + ". " + "c" * 60
        assert chunk_spans(paragraphs, options)[0].end == 60
        sentences = "a" * 60 + ". " + "b" * 10 + " " + "c" * 60
        assert chunk_spans(sentences, options)[0].end == 61

    def test_overlap_starts_on_a_word(self) -> None:
        text = "alpha beta gamma delta " * 30
        spans = chunk_spans(text, ChunkingOptions(max_chars=200, overlap_chars=50))
        for previous, current in pairwise(spans):
            assert previous.end - 50 <= current.start < previous.end
            assert text[current.start - 1] == " "

    def test_invariants_hold_for_random_text(self) -> None:
        generator = random.Random(20261225)  # noqa: S311
        for _ in range(400):
            size = generator.randint(1, 3_000)
            text = normalise("".join(generator.choices("abcdé سل.!\n ", k=size)))
            maximum = generator.randint(100, 400)
            overlap = generator.randint(0, maximum // 2)
            spans = chunk_spans(text, ChunkingOptions(max_chars=maximum, overlap_chars=overlap))
            covered = 0
            for span in spans:
                assert 0 < span.end - span.start <= maximum
                assert text[span.start : span.end] == text[span.start : span.end].strip()
                assert not text[covered : span.start].strip(), "text was lost between chunks"
                assert span.end > covered, "chunk adds nothing new"
                covered = span.end
            assert not text[covered:].strip()
            # Guaranteed progress keeps the number of chunks proportional to the text.
            assert len(spans) <= 2 + len(text) / ((maximum - overlap) // 2 - 3)

    def test_rejects_excessive_overlap(self) -> None:
        with pytest.raises(ValidationError):
            ChunkingOptions(max_chars=200, overlap_chars=101)


class TestResult:
    def _job(self, content_type: ContentType, **chunking: int) -> Job:
        now = utc_now()
        return Job(
            client_id="client-alpha",
            job_id=uuid7(),
            document_id=uuid7(),
            status=JobStatus.PROCESSING,
            filename="a.pdf",
            content_type=content_type,
            size_bytes=1,
            chunking=ChunkingOptions(**chunking),
            correlation_id="correlation",
            created_at=now,
            updated_at=now,
            attempt=1,
        )

    def test_offsets_and_page_provenance_are_exact(self) -> None:
        pages = [f"Page {n} " + f"word{n} " * 8 for n in range(1, 6)]
        data = pdf(*pages)
        job = self._job(ContentType.PDF, max_chars=100, overlap_chars=20)
        result = build_result(job, data, extract(data, ContentType.PDF, LIMITS))
        assert len(result.chunks) > 3
        for page in result.pages:
            content = result.text[page.char_start : page.char_end]
            assert content.startswith(f"Page {page.page_number}")
        for chunk in result.chunks:
            assert chunk.text == result.text[chunk.char_start : chunk.char_end]
            touched = [
                p.page_number
                for p in result.pages
                if p.char_start < chunk.char_end and p.char_end > chunk.char_start
            ]
            assert (chunk.page_start, chunk.page_end) == (touched[0], touched[-1])

    def test_plain_text_has_no_page_numbers(self) -> None:
        data = b"Some notes."
        result = build_result(
            self._job(ContentType.TEXT), data, extract(data, ContentType.TEXT, LIMITS)
        )
        assert result.pages == []
        assert result.chunks[0].page_start is None

    def test_number_of_chunks_is_limited(self) -> None:
        data = b"word " * 200
        document = extract(data, ContentType.TEXT, LIMITS)
        job = self._job(ContentType.TEXT, max_chars=100, overlap_chars=50)
        count = len(build_result(job, data, document).chunks)
        assert len(build_result(job, data, document, max_chunks=count).chunks) == count
        with pytest.raises(DocumentError) as caught:
            build_result(job, data, document, max_chunks=count - 1)
        assert caught.value.code == FailureCode.LIMIT_EXCEEDED

    def test_chunks_are_deterministic(self) -> None:
        data = pdf("Stable content " * 5)
        job = self._job(ContentType.PDF)
        first, second = (
            build_result(job, data, extract(data, ContentType.PDF, LIMITS)) for _ in range(2)
        )
        assert first.chunks == second.chunks


@pytest.mark.parametrize("name", ["result.v1.schema.json", "openapi.json"])
def test_published_contracts_are_current(name: str) -> None:
    published = Path(CONTRACTS / name).read_text()
    assert published == render(contracts()[name]), "run `make contracts` and review the change"
    json.loads(published)
