"""Metrics, the dead-letter tool, the event bridge and the Lambda entry points."""

import importlib
import json
import logging
from collections.abc import Iterator
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4, uuid7

import pytest

from knowledgeflow import config
from knowledgeflow.aws import worker
from knowledgeflow.domain.errors import FailureCode
from knowledgeflow.domain.keys import upload_key
from knowledgeflow.domain.models import JobFailure, JobStatus
from knowledgeflow.local.event_bridge import queue_for_bucket, to_aws_record
from knowledgeflow.local.report import summarise
from knowledgeflow.observability import JsonFormatter
from knowledgeflow.ops.dead_letters import DeadLetter, DeadLetterQueue, Verdict
from knowledgeflow.services.jobs import JobService
from knowledgeflow.worker.messages import ProcessingRequest, parse_message
from tests.unit.conftest import ALPHA, KEYS, RESOURCES, System


class TestMetrics:
    @pytest.fixture
    def lines(self, system: System, caplog: pytest.LogCaptureFixture) -> list[str]:
        caplog.set_level(logging.INFO, logger="knowledgeflow")
        system.process(system.submit(b"text"))
        system.process(system.submit(b"%PDF-1.7 broken", "application/pdf"))
        return [JsonFormatter().format(record) for record in caplog.records]

    def test_metric_lines_follow_the_embedded_metric_format(self, lines: list[str]) -> None:
        entries = [entry for entry in map(json.loads, lines) if "_aws" in entry]
        assert entries
        for entry in entries:
            assert isinstance(entry["_aws"]["Timestamp"], int)
            for directive in entry["_aws"]["CloudWatchMetrics"]:
                assert directive["Namespace"] == "KnowledgeFlow"
                for metric in directive["Metrics"]:
                    assert isinstance(entry[metric["Name"]], int | float)
                for dimensions in directive["Dimensions"]:
                    # Identifiers as dimensions would create a billed metric for every job.
                    assert set(dimensions) <= {"Service", "FailureCode"}
                    assert all(isinstance(entry[name], str) for name in dimensions)

    def test_report_summarises_them(self, lines: list[str]) -> None:
        report = "\n".join(summarise(["not json", "[]", '"text"', *lines]))
        assert "worker/JobsCompleted" in report
        assert f"failure {FailureCode.MALFORMED_DOCUMENT}" in report
        assert "worker/ProcessingMs" in report


class FakeSqs:
    def __init__(self, bodies: list[str]) -> None:
        self.messages = {uuid4().hex: body for body in bodies}

    def get_queue_url(self, QueueName: str) -> dict[str, str]:
        return {"QueueUrl": QueueName}

    def receive_message(self, MaxNumberOfMessages: int, **_: Any) -> dict[str, Any]:
        page = list(self.messages.items())[:MaxNumberOfMessages]
        return {"Messages": [{"MessageId": i, "ReceiptHandle": i, "Body": b} for i, b in page]}

    def delete_message(self, QueueUrl: str, ReceiptHandle: str) -> None:
        del self.messages[ReceiptHandle]


class TestDeadLetters:
    def _replay(self, system: System, body: str) -> tuple[Verdict, FakeSqs]:
        client = FakeSqs([body])
        service = JobService(system.repository, system.store, system.queue, system.settings)
        queue = DeadLetterQueue(client, service, system.settings)  # type: ignore[arg-type]
        [letter] = queue.read(limit=10)
        return queue.replay(letter), client

    def _message(self, job_id: UUID) -> str:
        return json.dumps({"type": "job.retry", "client_id": ALPHA, "job_id": str(job_id)})

    def _fail(self, system: System, job_id: UUID, **changes: Any) -> None:
        failure = JobFailure(code=FailureCode.PROCESSING_ERROR, message="x", retryable=True)
        system.repository.jobs[ALPHA, job_id] = system.job(job_id).model_copy(
            update={"status": JobStatus.FAILED, "failure": failure, **changes}
        )

    def test_replays_a_failed_job(self, system: System) -> None:
        job_id = system.submit(b"text")
        self._fail(system, job_id)
        verdict, client = self._replay(system, self._message(job_id))
        assert (verdict, client.messages) == (Verdict.REPLAYED, {})
        assert system.job(job_id).status is JobStatus.QUEUED
        assert len(system.queue.sent) == 1

    def test_drops_messages_of_finished_or_unknown_jobs(self, system: System) -> None:
        job_id = system.submit(b"text")
        system.process(job_id)
        for body in (self._message(job_id), self._message(uuid7())):
            verdict, client = self._replay(system, body)
            assert (verdict, client.messages) == (Verdict.RESOLVED, {})

    def test_keeps_unreadable_messages(self, system: System) -> None:
        verdict, client = self._replay(system, "not json")
        assert verdict is Verdict.KEPT
        assert client.messages

    def test_attempt_limit_ends_the_replay_loop(self, system: System) -> None:
        job_id = system.submit(b"text")
        self._fail(system, job_id, attempt=system.settings.max_attempts)
        verdict, client = self._replay(system, self._message(job_id))
        assert verdict is Verdict.KEPT
        assert client.messages
        assert system.queue.sent == []

    def test_letter_with_several_jobs_is_kept_if_one_needs_attention(self, system: System) -> None:
        done, stuck = system.submit(b"text"), system.submit(b"text")
        system.process(done)
        client = FakeSqs([])
        service = JobService(system.repository, system.store, system.queue, system.settings)
        queue = DeadLetterQueue(client, service, system.settings)  # type: ignore[arg-type]
        requests = [ProcessingRequest(ALPHA, job_id, None) for job_id in (done, stuck)]
        assert queue.replay(DeadLetter("m", "m", requests)) is Verdict.KEPT


def test_event_bridge_produces_what_the_worker_expects() -> None:
    job_id = uuid7()
    record = {
        "eventTime": "2026-12-25T03:33:53.032Z",
        "eventName": "s3:ObjectCreated:Post",
        "requestParameters": {"principalId": "not forwarded"},
        "s3": {
            "bucket": {"name": "x-documents", "arn": "arn:aws:s3:::x-documents"},
            "object": {
                "key": upload_key(ALPHA, job_id).replace("/", "%2F"),
                "size": 4,
                "versionId": "v1",
                "userMetadata": {"content-type": "text/plain"},
            },
        },
    }
    converted = to_aws_record(record, "ap-southeast-2")
    assert converted["eventName"] == "ObjectCreated:Post"
    assert "requestParameters" not in converted
    assert parse_message(json.dumps({"Records": [converted]})) == [
        ProcessingRequest(ALPHA, job_id, "v1")
    ]
    assert queue_for_bucket("x-documents") == "x-processing"


class TestLambdaWorker:
    def _record(self, message_id: str, body: str) -> dict[str, Any]:
        return {
            "messageId": message_id,
            "receiptHandle": f"receipt-{message_id}",
            "body": body,
            "attributes": {"ApproximateReceiveCount": "1", "SentTimestamp": "1798169606000"},
            "eventSource": "aws:sqs",
        }

    def test_reports_only_the_failed_messages(
        self, system: System, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(worker, "_dependencies", lambda: (system.processor, system.queue))
        good, bad = system.submit(b"text"), system.submit(b"other")
        write = system.store.write_result

        def fail_one(key: str, body: bytes) -> None:
            if str(bad) in key:
                raise ConnectionError
            write(key, body)

        monkeypatch.setattr(system.store, "write_result", fail_one)
        messages = {
            name: json.dumps({"type": "job.retry", "client_id": ALPHA, "job_id": str(job_id)})
            for name, job_id in (("good", good), ("bad", bad))
        }
        event = {"Records": [self._record(name, body) for name, body in messages.items()]}
        assert worker.handler(event, None) == {"batchItemFailures": [{"itemIdentifier": "bad"}]}
        assert system.job(good).status is JobStatus.COMPLETED
        assert system.job(bad).status is JobStatus.QUEUED
        assert [handle for handle, _ in system.queue.deferred] == ["receipt-bad"]


class TestLambdaApi:
    @pytest.fixture
    def handler(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
        for name, value in RESOURCES.items():
            monkeypatch.setenv(f"KF_{name.upper()}", value)
        monkeypatch.setenv(
            "KF_API_KEYS",
            json.dumps([{"client_id": ALPHA, "sha256": sha256(KEYS[ALPHA].encode()).hexdigest()}]),
        )
        config.get_settings.cache_clear()
        yield importlib.import_module("knowledgeflow.aws.api").handler
        config.get_settings.cache_clear()

    def test_answers_http_api_events(self, handler: Any) -> None:
        def call(path: str) -> dict[str, Any]:
            event = {
                "version": "2.0",
                "routeKey": "$default",
                "rawPath": path,
                "rawQueryString": "",
                "headers": {"host": "api.example.com", "x-correlation-id": "gateway-1234"},
                "requestContext": {
                    "http": {"method": "GET", "path": path, "sourceIp": "203.0.113.1"},
                    "stage": "$default",
                },
                "isBase64Encoded": False,
            }
            response: dict[str, Any] = handler(event, None)
            return response

        alive = call("/health/live")
        assert (alive["statusCode"], json.loads(alive["body"])["status"]) == (200, "ok")
        assert alive["headers"]["x-correlation-id"] == "gateway-1234"
        assert call("/v1/jobs")["statusCode"] == 401
        assert call("/docs")["statusCode"] == 404
