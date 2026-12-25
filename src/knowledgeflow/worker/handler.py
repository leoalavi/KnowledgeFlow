"""Transport-independent message handling, shared by the local poller and a future Lambda."""

import logging

from knowledgeflow.services.processor import DocumentProcessor, Outcome
from knowledgeflow.worker.messages import InvalidMessageError, parse_message

logger = logging.getLogger(__name__)


def handle_message(processor: DocumentProcessor, body: str, receive_count: int) -> Outcome:
    try:
        requests = parse_message(body)
    except InvalidMessageError as exc:
        logger.error("invalid_message", extra={"context": {"reason": str(exc)}})
        return Outcome.REDELIVER
    try:
        outcomes = [
            processor.process(
                request.client_id,
                request.job_id,
                version_id=request.version_id,
                receive_count=receive_count,
            )
            for request in requests
        ]
    except Exception:
        # Nothing was claimed, for example because the database is down. Try again later.
        logger.exception("message_handling_failed")
        return Outcome.REDELIVER
    return Outcome.REDELIVER if Outcome.REDELIVER in outcomes else Outcome.ACKNOWLEDGE
