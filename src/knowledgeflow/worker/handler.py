"""Transport-independent message handling, shared by the local poller and the Lambda handler."""

import logging
import time
from dataclasses import dataclass

from knowledgeflow.observability import log_metrics
from knowledgeflow.ports import ProcessingQueue
from knowledgeflow.services.processor import DONE, DocumentProcessor, Outcome
from knowledgeflow.worker.messages import InvalidMessageError, parse_message

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Delivery:
    """One received message, with the attributes that SQS provides."""

    body: str
    receipt_handle: str
    receive_count: int
    sent_at_ms: int | None = None


def handle_delivery(
    processor: DocumentProcessor, queue: ProcessingQueue, delivery: Delivery
) -> bool:
    """Process a message. Return True if it is finished and must be deleted from the queue."""
    if delivery.sent_at_ms is not None and delivery.receive_count == 1:
        waited = max(time.time() * 1000 - delivery.sent_at_ms, 0)
        metrics = {"QueueWaitMs": round(waited, 1)}
        log_metrics(logger, "message_received", service="worker", metrics=metrics)
    outcome = _process(processor, delivery)
    if not outcome.acknowledge:
        try:
            queue.defer(delivery.receipt_handle, outcome.retry_after)
        except Exception:
            # Not essential: the message returns after the queue's own visibility timeout.
            logger.exception("message_defer_failed")
    return outcome.acknowledge


def _process(processor: DocumentProcessor, delivery: Delivery) -> Outcome:
    try:
        requests = parse_message(delivery.body)
    except InvalidMessageError as exc:
        metrics = {"InvalidMessages": 1}
        log_metrics(logger, "invalid_message", service="worker", metrics=metrics, reason=str(exc))
        # It can never succeed, so let it use up its deliveries and reach the dead-letter queue.
        return Outcome(acknowledge=False)
    try:
        outcomes = [
            processor.process(
                request.client_id,
                request.job_id,
                version_id=request.version_id,
                receive_count=delivery.receive_count,
            )
            for request in requests
        ]
    except Exception:
        # Nothing was claimed, for example because the database is down. Try again later.
        logger.exception("message_handling_failed")
        backoff = processor.backoff(delivery.receive_count)
        return Outcome(acknowledge=False, retry_after=backoff)
    unfinished = [outcome for outcome in outcomes if not outcome.acknowledge]
    return max(unfinished, key=lambda outcome: outcome.retry_after, default=DONE)
