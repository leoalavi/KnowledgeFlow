"""Structured JSON logging with a correlation identifier.

Log only identifiers, codes, sizes and timings. Never log filenames, document text, presigned
URLs or credentials.
"""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": correlation_id.get(),
            **getattr(record, "context", {}),
        }
        if record.exc_info and record.exc_info[0]:
            # Exception messages and tracebacks may quote document content.
            entry["exception_type"] = record.exc_info[0].__name__
        return json.dumps(entry, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # Their debug and info output includes request details and presigned URLs.
    for name in ("boto3", "botocore", "urllib3", "pypdf"):
        logging.getLogger(name).setLevel(logging.ERROR)


def log_event(logger: logging.Logger, message: str, **context: Any) -> None:
    logger.info(message, extra={"context": context})
