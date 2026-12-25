"""Structured JSON logs that also carry metrics.

Metrics use the CloudWatch Embedded Metric Format: CloudWatch extracts them from the log line,
so the application makes no metrics API calls and needs no agent. Locally the same lines are
summarised by ``knowledgeflow.local.report``.

Log only identifiers, codes, sizes and timings. Never log filenames, document text, presigned
URLs or credentials.
"""

import json
import logging
import sys
import time
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

METRIC_NAMESPACE = "KnowledgeFlow"

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


class Unit(StrEnum):
    COUNT = "Count"
    MILLISECONDS = "Milliseconds"
    BYTES = "Bytes"


_UNITS_BY_SUFFIX = {"Ms": Unit.MILLISECONDS, "Bytes": Unit.BYTES}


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
            if location := _location(record.exc_info[2]):
                entry["exception_location"] = location
        return json.dumps(entry, default=str)


def _location(traceback: Any) -> str | None:
    """File and line of the innermost frame: enough to find the bug, and safe to log."""
    if traceback is None:
        return None
    while traceback.tb_next:
        traceback = traceback.tb_next
    return f"{traceback.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{traceback.tb_lineno}"


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # Their debug and info output includes request details and presigned URLs.
    for name in ("boto3", "botocore", "urllib3", "mangum"):
        logging.getLogger(name).setLevel(logging.ERROR)


def log_event(logger: logging.Logger, message: str, **context: Any) -> None:
    logger.info(message, extra={"context": context})


def log_metrics(
    logger: logging.Logger,
    message: str,
    *,
    service: str,
    metrics: Mapping[str, float],
    dimensions: Mapping[str, str] | None = None,
    **context: Any,
) -> None:
    """Log an event with metrics. ``...Ms`` and ``...Bytes`` names get the matching unit.

    Every combination of dimension values is a separately billed metric, so dimensions must have
    few possible values. Identifiers belong in ``context``.
    """
    dimensions = dimensions or {}
    sets = [["Service"], ["Service", *dimensions]] if dimensions else [["Service"]]
    definitions = [{"Name": name, "Unit": _unit(name)} for name in metrics]
    directive = {"Namespace": METRIC_NAMESPACE, "Dimensions": sets, "Metrics": definitions}
    envelope = {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [directive]}
    log_event(logger, message, **context, **dimensions, **metrics, Service=service, _aws=envelope)


def _unit(name: str) -> Unit:
    for suffix, unit in _UNITS_BY_SUFFIX.items():
        if name.endswith(suffix):
            return unit
    return Unit.COUNT
