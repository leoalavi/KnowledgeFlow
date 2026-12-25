"""Queue producer. Uploads are enqueued by S3 itself; only retries are sent from here."""

import json
from functools import cached_property
from typing import TYPE_CHECKING
from uuid import UUID

from knowledgeflow.config import Settings

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient


class SqsProcessingQueue:
    def __init__(self, client: SQSClient, settings: Settings) -> None:
        self._client = client
        self._name = settings.processing_queue

    @cached_property
    def url(self) -> str:
        return self._client.get_queue_url(QueueName=self._name)["QueueUrl"]

    def send_retry(self, client_id: str, job_id: UUID, correlation_id: str) -> None:
        body = {
            "type": "job.retry",
            "client_id": client_id,
            "job_id": str(job_id),
            "correlation_id": correlation_id,
        }
        self._client.send_message(QueueUrl=self.url, MessageBody=json.dumps(body))

    def defer(self, receipt_handle: str, seconds: int) -> None:
        self._client.change_message_visibility(
            QueueUrl=self.url, ReceiptHandle=receipt_handle, VisibilityTimeout=seconds
        )

    def check(self) -> None:
        self._client.get_queue_attributes(QueueUrl=self.url, AttributeNames=["QueueArn"])
