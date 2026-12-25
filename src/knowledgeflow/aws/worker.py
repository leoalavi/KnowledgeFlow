"""Lambda entry point for the SQS event source mapping.

Requires ``ReportBatchItemFailures`` on the mapping. Without it, Lambda would treat the whole
batch as successful and delete the messages that still need another delivery.
"""

from functools import lru_cache
from typing import Any

from knowledgeflow.bootstrap import build_processor, build_queue
from knowledgeflow.config import get_settings
from knowledgeflow.observability import configure_logging
from knowledgeflow.ports import ProcessingQueue
from knowledgeflow.services.processor import DocumentProcessor
from knowledgeflow.worker.handler import Delivery, handle_delivery


@lru_cache
def _dependencies() -> tuple[DocumentProcessor, ProcessingQueue]:
    """Created once for each execution environment, then reused by warm invocations."""
    settings = get_settings()
    configure_logging(settings.log_level)
    return build_processor(settings), build_queue(settings)


def handler(event: dict[str, Any], _context: Any) -> dict[str, list[dict[str, str]]]:
    processor, queue = _dependencies()
    failures = []
    for record in event["Records"]:
        delivery = Delivery(
            body=record["body"],
            receipt_handle=record["receiptHandle"],
            receive_count=int(record["attributes"]["ApproximateReceiveCount"]),
            sent_at_ms=int(record["attributes"]["SentTimestamp"]),
        )
        if not handle_delivery(processor, queue, delivery):
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
