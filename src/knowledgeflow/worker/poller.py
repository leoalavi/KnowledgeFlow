"""Local worker: long-polls SQS the way a Lambda event source mapping would."""

import logging
import signal
import threading
import time
from typing import TYPE_CHECKING

from botocore.exceptions import BotoCoreError, ClientError

from knowledgeflow.adapters.clients import sqs_client
from knowledgeflow.bootstrap import build_processor
from knowledgeflow.config import Settings, get_settings
from knowledgeflow.observability import configure_logging, log_event
from knowledgeflow.services.processor import DocumentProcessor, Outcome
from knowledgeflow.worker.handler import handle_message

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient

logger = logging.getLogger(__name__)


class Poller:
    def __init__(self, client: SQSClient, processor: DocumentProcessor, settings: Settings) -> None:
        self._client = client
        self._processor = processor
        self._queue_url = client.get_queue_url(QueueName=settings.processing_queue)["QueueUrl"]

    def poll_once(self, wait_seconds: int = 5) -> int:
        """Handle at most one message, and return how many were received."""
        # One at a time: a batch would let later messages time out while the first is processed.
        response = self._client.receive_message(
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=wait_seconds,
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        messages = response.get("Messages", [])
        for message in messages:
            receive_count = int(message["Attributes"]["ApproximateReceiveCount"])
            outcome = handle_message(self._processor, message["Body"], receive_count)
            if outcome is Outcome.ACKNOWLEDGE:
                self._client.delete_message(
                    QueueUrl=self._queue_url, ReceiptHandle=message["ReceiptHandle"]
                )
        return len(messages)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    poller = Poller(sqs_client(settings), build_processor(settings), settings)
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())  # Finish the current message, then exit.
    log_event(logger, "worker_started")
    while not stop.is_set():
        try:
            poller.poll_once()
        except BotoCoreError, ClientError:
            logger.exception("poll_failed")
            time.sleep(2)
    log_event(logger, "worker_stopped")


if __name__ == "__main__":
    main()
