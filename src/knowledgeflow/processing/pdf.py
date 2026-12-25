"""PDF parsing. Runs only inside the isolated child process started by ``isolation.py``.

Protocol: the parent sends one JSON line with the limits and then the document on stdin. The
child answers with one JSON document on stdout.
"""

import contextlib
import io
import json
import os
import resource
import sys
from typing import Any

from pypdf import PdfReader

from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.processing.text import normalise

RESOURCE_LIMIT_EXIT_CODE = 3
_MAX_UTF8_BYTES = 4


def parse_pdf(data: bytes, *, max_pages: int, max_chars: int) -> list[str]:
    """Return the normalised text of each page."""
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise DocumentError(
                FailureCode.ENCRYPTED_DOCUMENT, "Password-protected PDFs are not supported."
            )
        if len(reader.pages) > max_pages:
            raise DocumentError(FailureCode.LIMIT_EXCEEDED, "The document has too many pages.")
        pages: list[str] = []
        total = 0
        for page in reader.pages:
            text = page.extract_text()
            total += len(text)
            if total > max_chars:
                raise DocumentError(FailureCode.LIMIT_EXCEEDED, "Extracted text exceeds the limit.")
            pages.append(normalise(text))
    except DocumentError, MemoryError:
        raise
    except Exception as exc:
        # pypdf raises many exception types for hostile input. Its messages can quote file
        # content, so only the type is kept.
        raise DocumentError(
            FailureCode.MALFORMED_DOCUMENT, f"The PDF could not be parsed ({type(exc).__name__})."
        ) from None
    if not pages:
        raise DocumentError(FailureCode.EMPTY_DOCUMENT, "The PDF has no pages.")
    return pages


def _restrict_process(limits: dict[str, Any]) -> None:
    def limit(kind: int, value: int) -> None:
        # macOS refuses some limits, notably on address space. Linux applies all of them.
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(kind, (value, value))

    limit(resource.RLIMIT_CORE, 0)  # A core dump would write document content to disk.
    limit(resource.RLIMIT_NPROC, 0)
    # The CPU limit also ends the child if the worker itself dies and cannot kill it.
    limit(resource.RLIMIT_CPU, int(limits["cpu_seconds"]))
    limit(resource.RLIMIT_AS, int(limits["memory_bytes"]))
    limit(resource.RLIMIT_FSIZE, int(limits["max_chars"]) * _MAX_UTF8_BYTES + 1024 * 1024)


def main() -> None:
    try:
        limits = json.loads(sys.stdin.buffer.readline())
        _restrict_process(limits)
        reply: dict[str, Any]
        try:
            pages = parse_pdf(
                sys.stdin.buffer.read(),
                max_pages=limits["max_pages"],
                max_chars=limits["max_chars"],
            )
            reply = {"pages": pages}
        except DocumentError as exc:
            reply = {"code": exc.code, "message": exc.message}
        sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode())
        sys.stdout.buffer.flush()
    except MemoryError, OSError:  # OSError: the output is larger than RLIMIT_FSIZE.
        os._exit(RESOURCE_LIMIT_EXIT_CODE)


if __name__ == "__main__":
    main()
