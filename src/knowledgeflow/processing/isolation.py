"""Run the PDF parser in a separate process that can be killed and has no credentials."""

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass

from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.processing.pdf import RESOURCE_LIMIT_EXIT_CODE

_CHILD_MODULE = "knowledgeflow.processing.pdf"


@dataclass(frozen=True)
class ExtractionLimits:
    max_pages: int
    max_chars: int
    timeout_seconds: float
    memory_bytes: int


class ParserUnavailableError(Exception):
    """The child could not start or run. This is a fault in the environment, not the document."""


def child_environment() -> dict[str, str]:
    """Only what Python needs to start. AWS credentials and settings must not be inherited."""
    environment = {
        "PYTHONPATH": os.pathsep.join(os.path.abspath(entry) for entry in sys.path if entry),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if library_path := os.environ.get("LD_LIBRARY_PATH"):  # Lambda's Python needs it.
        environment["LD_LIBRARY_PATH"] = library_path
    return environment


def parse_pdf_isolated(
    data: bytes, limits: ExtractionLimits, *, module: str = _CHILD_MODULE
) -> list[str]:
    header = {
        "max_pages": limits.max_pages,
        "max_chars": limits.max_chars,
        "memory_bytes": limits.memory_bytes,
        "cpu_seconds": int(limits.timeout_seconds) + 1,
    }
    # Output goes to a file, because RLIMIT_FSIZE can bound a file but not a pipe.
    with tempfile.TemporaryFile() as output:
        try:
            finished = subprocess.run(  # noqa: S603 - fixed command, no shell, no user input
                [sys.executable, "-s", "-P", "-m", module],
                input=json.dumps(header).encode() + b"\n" + data,
                stdout=output,
                stderr=subprocess.DEVNULL,  # Library warnings can quote document content.
                env=child_environment(),
                timeout=limits.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:  # subprocess.run has already killed the child.
            raise DocumentError(
                FailureCode.PROCESSING_TIMEOUT,
                "The document took too long to process.",
                retryable=True,
            ) from None
        if finished.returncode < 0 or finished.returncode == RESOURCE_LIMIT_EXIT_CODE:
            raise DocumentError(
                FailureCode.LIMIT_EXCEEDED, "The document needs too many resources to process."
            )
        if finished.returncode != 0:
            raise ParserUnavailableError(f"parser exited with status {finished.returncode}")
        output.seek(0)
        reply = json.loads(output.read())
    if "code" in reply:
        raise DocumentError(FailureCode(reply["code"]), reply["message"])
    pages: list[str] = reply["pages"]
    return pages
