"""Inspect and replay the dead-letter queue.

    python -m knowledgeflow.ops.dead_letters list
    python -m knowledgeflow.ops.dead_letters replay --limit 10

Replay does not move raw messages back, because their jobs are FAILED and the worker would
ignore them. It requests a proper retry through the job service, which checks eligibility and
the attempt limit. That limit is also what prevents an endless replay loop.
"""

import argparse
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from knowledgeflow.adapters.clients import sqs_client
from knowledgeflow.bootstrap import build_queue, build_repository, build_store
from knowledgeflow.config import Settings, get_settings
from knowledgeflow.domain.errors import ConflictError, JobNotFoundError
from knowledgeflow.domain.models import JobStatus
from knowledgeflow.observability import configure_logging
from knowledgeflow.services.jobs import JobService
from knowledgeflow.worker.messages import InvalidMessageError, ProcessingRequest, parse_message

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient

_HIDE_SECONDS = 30  # Long enough that one run does not see the same message twice.
_FINISHED = {JobStatus.COMPLETED, JobStatus.DELETED}


class Verdict(StrEnum):
    REPLAYED = "REPLAYED"  # A retry was requested, and the message was deleted.
    RESOLVED = "RESOLVED"  # The job no longer needs it, and the message was deleted.
    KEPT = "KEPT"  # Needs a person: unreadable, or not eligible for a retry.


@dataclass(frozen=True)
class DeadLetter:
    message_id: str
    receipt_handle: str
    requests: list[ProcessingRequest]  # Empty when the message is unreadable.


class DeadLetterQueue:
    def __init__(self, client: SQSClient, service: JobService, settings: Settings) -> None:
        self._client = client
        self._service = service
        self._url = client.get_queue_url(QueueName=settings.dead_letter_queue)["QueueUrl"]

    def read(self, limit: int) -> Iterator[DeadLetter]:
        seen: set[str] = set()
        while len(seen) < limit:
            messages = self._client.receive_message(
                QueueUrl=self._url,
                MaxNumberOfMessages=min(10, limit - len(seen)),
                VisibilityTimeout=_HIDE_SECONDS,
                WaitTimeSeconds=1,
            ).get("Messages", [])
            fresh = [message for message in messages if message["MessageId"] not in seen]
            if not fresh:
                return
            for message in fresh:
                seen.add(message["MessageId"])
                try:
                    requests = parse_message(message["Body"])
                except InvalidMessageError:
                    requests = []
                yield DeadLetter(message["MessageId"], message["ReceiptHandle"], requests)

    def replay(self, letter: DeadLetter) -> Verdict:
        if not letter.requests:
            return Verdict.KEPT
        verdicts = {self._retry(request) for request in letter.requests}
        if Verdict.KEPT in verdicts:
            return Verdict.KEPT
        self._client.delete_message(QueueUrl=self._url, ReceiptHandle=letter.receipt_handle)
        return Verdict.REPLAYED if Verdict.REPLAYED in verdicts else Verdict.RESOLVED

    def _retry(self, request: ProcessingRequest) -> Verdict:
        try:
            self._service.retry(request.client_id, request.job_id)
        except JobNotFoundError:
            return Verdict.RESOLVED
        except ConflictError:
            job = self._service.get(request.client_id, request.job_id)
            return Verdict.RESOLVED if job.status in _FINISHED else Verdict.KEPT
        return Verdict.REPLAYED


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect and replay the dead-letter queue.")
    parser.add_argument("action", choices=["list", "replay"])
    parser.add_argument("--limit", type=int, default=10)
    arguments = parser.parse_args()
    settings = get_settings()
    configure_logging("ERROR")
    service = JobService(
        build_repository(settings), build_store(settings), build_queue(settings), settings
    )
    queue = DeadLetterQueue(sqs_client(settings), service, settings)
    count = 0
    for letter in queue.read(arguments.limit):
        count += 1
        jobs = ", ".join(f"{r.client_id}/{r.job_id}" for r in letter.requests) or "unreadable"
        verdict = f"{queue.replay(letter)}  " if arguments.action == "replay" else ""
        sys.stdout.write(f"{letter.message_id}  {verdict}{jobs}\n")
    sys.stdout.write(f"{count} message(s)\n")


if __name__ == "__main__":
    main()
