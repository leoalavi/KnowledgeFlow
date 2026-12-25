"""Local worker: polls SQS the way a Lambda event source mapping would."""

import logging
import os
import signal
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from botocore.exceptions import BotoCoreError, ClientError

from knowledgeflow.adapters.clients import sqs_client
from knowledgeflow.bootstrap import build_processor, build_queue
from knowledgeflow.config import Settings, get_settings
from knowledgeflow.observability import configure_logging, log_event
from knowledgeflow.ports import ProcessingQueue
from knowledgeflow.services.processor import DocumentProcessor
from knowledgeflow.worker.handler import Delivery, handle_delivery

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient

logger = logging.getLogger(__name__)

HEARTBEAT = Path(tempfile.gettempdir()) / "worker-heartbeat"


class Poller:
    def __init__(
        self,
        client: SQSClient,
        processor: DocumentProcessor,
        queue: ProcessingQueue,
        settings: Settings,
    ) -> None:
        self._client = client
        self._processor = processor
        self._queue = queue
        self._queue_url = client.get_queue_url(QueueName=settings.processing_queue)["QueueUrl"]

    def poll_once(self, wait_seconds: int = 5) -> int:
        """Handle at most one message, and return how many were received."""
        # One at a time: a batch would let later messages time out while the first is processed.
        response = self._client.receive_message(
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=wait_seconds,
            MessageSystemAttributeNames=["ApproximateReceiveCount", "SentTimestamp"],
        )
        messages = response.get("Messages", [])
        for message in messages:
            attributes = message["Attributes"]
            delivery = Delivery(
                body=message["Body"],
                receipt_handle=message["ReceiptHandle"],
                receive_count=int(attributes["ApproximateReceiveCount"]),
                sent_at_ms=int(attributes["SentTimestamp"]),
            )
            if handle_delivery(self._processor, self._queue, delivery):
                self._client.delete_message(
                    QueueUrl=self._queue_url, ReceiptHandle=message["ReceiptHandle"]
                )
        return len(messages)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    poller = Poller(
        sqs_client(settings), build_processor(settings), build_queue(settings), settings
    )
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())  # Finish the current message, then exit.
    log_event(logger, "worker_started", pid=os.getpid())
    while not stop.is_set():
        try:
            poller.poll_once()
            HEARTBEAT.touch()  # Watched by the container health check.
        except BotoCoreError, ClientError:
            logger.exception("poll_failed")
            time.sleep(2)
    log_event(logger, "worker_stopped")


if __name__ == "__main__":
    main()
