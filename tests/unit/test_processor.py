"""Behaviour of the worker under duplicates, crashes and races."""

import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import uuid7

import pytest

from knowledgeflow.domain.errors import FailureCode
from knowledgeflow.domain.keys import result_key, upload_key
from knowledgeflow.domain.models import JobStatus, utc_now
from knowledgeflow.worker.handler import Delivery, handle_delivery
from knowledgeflow.worker.messages import InvalidMessageError, ProcessingRequest, parse_message
from tests.documents import pdf
from tests.unit.conftest import ALPHA, System


def test_processes_pdf_and_publishes_result(system: System) -> None:
    job_id = system.submit(pdf("Hello", "World"), "application/pdf")
    assert system.process(job_id).acknowledge
    job = system.job(job_id)
    assert (job.status, job.page_count, job.chunk_count) == (JobStatus.COMPLETED, 2, 1)
    assert job.lease_token is None
    result = json.loads(system.store.results[job.result_key or ""])
    assert result["schema_version"] == "1.0"
    assert result["document"]["document_id"] == str(job.document_id)


def test_duplicate_message_does_not_process_again(system: System) -> None:
    job_id = system.submit(b"text")
    system.process(job_id)
    before = system.job(job_id)
    assert system.process(job_id).acknowledge
    assert system.job(job_id) == before
    assert system.store.reads == 1


def test_duplicate_waits_while_another_worker_holds_the_lease(system: System) -> None:
    job_id = system.submit(b"text")
    now = utc_now()
    system.repository.claim(
        ALPHA,
        job_id,
        lease_token="other",
        now=now,
        lease_expires_at=now + timedelta(minutes=1),
        source_version_id="v1",
    )
    outcome = system.process(job_id)
    assert not outcome.acknowledge
    assert 55 <= outcome.retry_after <= 61, "look again just after the lease ends"
    assert system.store.reads == 0


def test_takes_over_after_a_crashed_worker(system: System) -> None:
    job_id = system.submit(b"text")
    past = utc_now() - timedelta(minutes=10)
    system.repository.claim(
        ALPHA,
        job_id,
        lease_token="crashed",
        now=past,
        lease_expires_at=past + timedelta(minutes=3),
        source_version_id="v1",
    )
    assert system.process(job_id).acknowledge
    assert system.job(job_id).status is JobStatus.COMPLETED
    assert system.job(job_id).attempt == 2


def test_worker_that_lost_its_lease_cannot_overwrite_the_result(
    system: System, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = system.submit(b"text")
    write = system.store.write_result

    def slow_write(key: str, body: bytes) -> None:
        # While this worker is stalled, its lease expires and a second worker finishes the job.
        monkeypatch.setattr(system.store, "write_result", write)
        job = system.job(job_id)
        expired = utc_now() - timedelta(seconds=1)
        system.repository.jobs[ALPHA, job_id] = job.model_copy(update={"lease_expires_at": expired})
        assert system.process(job_id).acknowledge
        write(key, body)

    monkeypatch.setattr(system.store, "write_result", slow_write)
    assert system.process(job_id).acknowledge
    winner = result_key(ALPHA, job_id, 2)
    assert system.job(job_id).result_key == winner
    assert list(system.store.results) == [winner]


def test_published_result_survives_a_lost_database_answer(
    system: System, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = system.submit(b"text")
    complete = system.repository.complete

    def answer_lost(*args: Any, **kwargs: Any) -> bool:
        assert complete(*args, **kwargs)
        return complete(*args, **kwargs)  # The SDK repeats the write, which now fails.

    monkeypatch.setattr(system.repository, "complete", answer_lost)
    assert system.process(job_id).acknowledge
    job = system.job(job_id)
    assert job.status is JobStatus.COMPLETED
    assert job.result_key in system.store.results


def test_result_of_a_worker_that_died_before_publishing_is_removed(system: System) -> None:
    job_id = system.submit(b"text")
    past = utc_now() - timedelta(minutes=10)
    system.repository.claim(
        ALPHA,
        job_id,
        lease_token="crashed",
        now=past,
        lease_expires_at=past,
        source_version_id="v1",
    )
    system.store.results[result_key(ALPHA, job_id, 1)] = b"never published"
    assert system.process(job_id).acknowledge
    assert list(system.store.results) == [result_key(ALPHA, job_id, 2)]


def test_deletion_during_processing_leaves_nothing_behind(
    system: System, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = system.submit(b"text")
    write = system.store.write_result

    def delete_then_write(key: str, body: bytes) -> None:
        deleted = system.api.delete(f"/v1/jobs/{job_id}", headers=system.headers())
        assert deleted.status_code == 204
        write(key, body)

    monkeypatch.setattr(system.store, "write_result", delete_then_write)
    assert system.process(job_id).acknowledge
    assert system.job(job_id).status is JobStatus.DELETED
    assert system.store.results == {}
    assert system.store.sources == {}


def test_upload_after_deletion_is_purged(system: System) -> None:
    job_id = system.submit(b"text")
    system.api.delete(f"/v1/jobs/{job_id}", headers=system.headers())
    system.store.sources[upload_key(ALPHA, job_id)] = b"late"
    assert system.process(job_id).acknowledge
    assert system.store.sources == {}


def test_extra_upload_is_removed_after_completion(system: System) -> None:
    job_id = system.submit(b"text")
    system.process(job_id)
    before = system.job(job_id)
    assert system.process(job_id, version="v2").acknowledge
    assert system.job(job_id) == before
    assert system.store.removed_versions == [(upload_key(ALPHA, job_id), "v2")]


def test_extra_upload_is_removed_during_processing(system: System) -> None:
    job_id = system.submit(b"text")
    now = utc_now()
    system.repository.claim(
        ALPHA,
        job_id,
        lease_token="other",
        now=now,
        lease_expires_at=now + timedelta(minutes=1),
        source_version_id="v1",
    )
    assert not system.process(job_id, version="v2").acknowledge, "still a backup for the job"
    assert system.store.removed_versions == [(upload_key(ALPHA, job_id), "v2")]


def test_message_of_an_extra_upload_can_still_finish_the_job(system: System) -> None:
    job_id = system.submit(b"text")
    system.store.fail_writes = True
    system.process(job_id)
    system.store.fail_writes = False
    assert system.process(job_id, version="v2").acknowledge
    job = system.job(job_id)
    assert (job.status, job.source_version_id) == (JobStatus.COMPLETED, "v1")
    assert system.store.removed_versions == [(upload_key(ALPHA, job_id), "v2")]


def test_the_processed_version_is_never_removed(system: System) -> None:
    job_id = system.submit(b"text")
    for _ in range(3):
        system.process(job_id)
    system.processor.process(ALPHA, job_id, version_id=None, receive_count=1)
    assert system.store.removed_versions == []


def test_failed_removal_of_an_extra_upload_is_tried_again(
    system: System, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = system.submit(b"text")
    system.process(job_id)

    def unavailable(key: str, version_id: str) -> None:
        raise ConnectionError("storage unavailable")

    monkeypatch.setattr(system.store, "delete_source_version", unavailable)
    body = TestMessages()._event(upload_key(ALPHA, job_id))
    assert not handle_delivery(system.processor, system.queue, Delivery(body, "receipt", 1))
    assert system.job(job_id).status is JobStatus.COMPLETED


def test_transient_failure_is_released_then_succeeds(system: System) -> None:
    job_id = system.submit(b"text")
    system.store.fail_writes = True
    assert not system.process(job_id).acknowledge
    assert system.job(job_id).status is JobStatus.QUEUED
    system.store.fail_writes = False
    assert system.process(job_id, receive_count=2).acknowledge
    assert system.job(job_id).status is JobStatus.COMPLETED


def test_last_delivery_fails_the_job_and_lets_the_message_reach_the_dlq(system: System) -> None:
    job_id = system.submit(b"text")
    system.store.fail_writes = True
    outcome = system.process(job_id, receive_count=system.settings.max_receive_count)
    assert not outcome.acknowledge
    failure = system.job(job_id).failure
    assert failure is not None
    assert (failure.code, failure.retryable) == (FailureCode.PROCESSING_ERROR, True)


@pytest.mark.parametrize(
    ("declared", "uploaded", "code"),
    [
        (b"text", b"longer than declared", FailureCode.SIZE_MISMATCH),
        (b"text", b"", FailureCode.EMPTY_DOCUMENT),
        (b"text", b"x" * 2_000, FailureCode.FILE_TOO_LARGE),
    ],
)
def test_checks_the_size_before_downloading(
    make_system: Callable[..., System], declared: bytes, uploaded: bytes, code: FailureCode
) -> None:
    system = make_system(max_document_bytes=1_000)
    job_id = system.submit(declared, upload=uploaded)
    assert system.process(job_id).acknowledge
    failure = system.job(job_id).failure
    assert failure is not None
    assert (failure.code, failure.retryable) == (code, False)
    assert system.store.reads == 0


def test_database_outage_keeps_the_message(system: System) -> None:
    job_id = system.submit(b"text")
    system.repository.unavailable = True
    body = json.dumps({"type": "job.retry", "client_id": ALPHA, "job_id": str(job_id)})
    assert not handle_delivery(system.processor, system.queue, Delivery(body, "r1", 1))
    [(_, delay)] = system.queue.deferred
    assert delay > 0


def test_backoff_grows_and_is_capped(system: System) -> None:
    for receive_count, ceiling in ((1, 10), (2, 20), (3, 40), (30, 300)):
        delays = [system.processor.backoff(receive_count) for _ in range(50)]
        assert all(ceiling / 2 <= delay <= ceiling for delay in delays)
        assert len(set(delays)) > 1, "without jitter, retries would come back together"


def test_failure_to_defer_still_keeps_the_message(system: System) -> None:
    job_id = system.submit(b"text")
    system.store.fail_writes = True
    system.queue.unavailable = True
    body = json.dumps({"type": "job.retry", "client_id": ALPHA, "job_id": str(job_id)})
    assert not handle_delivery(system.processor, system.queue, Delivery(body, "r1", 1))


class TestMessages:
    def _event(self, key: str, name: str = "ObjectCreated:Post") -> str:
        s3 = {"object": {"key": key, "versionId": "v7"}}
        return json.dumps({"Records": [{"eventName": name, "s3": s3}]})

    def test_parses_s3_event(self) -> None:
        job_id = uuid7()
        assert parse_message(self._event(upload_key(ALPHA, job_id))) == [
            ProcessingRequest(ALPHA, job_id, "v7")
        ]

    def test_ignores_the_s3_test_event(self) -> None:
        assert parse_message('{"Event": "s3:TestEvent"}') == []

    @pytest.mark.parametrize(
        "body",
        [
            "not json",
            "[]",
            "{}",
            '{"type": "job.retry"}',
            '{"type": "job.retry", "client_id": "client-alpha", "job_id": "nope"}',
        ],
    )
    def test_rejects_malformed_messages(self, body: str, system: System) -> None:
        with pytest.raises(InvalidMessageError):
            parse_message(body)
        # Redelivered at once, so that it reaches the dead-letter queue without delay.
        assert not handle_delivery(system.processor, system.queue, Delivery(body, "r1", 1))
        assert system.queue.deferred == [("r1", 0)]

    @pytest.mark.parametrize("key", ["uploads/../x/source", "other/file.pdf"])
    def test_rejects_unexpected_keys(self, key: str) -> None:
        with pytest.raises(InvalidMessageError):
            parse_message(self._event(key))
