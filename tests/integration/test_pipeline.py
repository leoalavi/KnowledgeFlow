import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4, uuid7

import httpx2
import pytest
from fastapi.testclient import TestClient

from knowledgeflow.adapters.clients import s3_client, sqs_client
from knowledgeflow.bootstrap import build_repository, build_store
from knowledgeflow.config import Settings
from knowledgeflow.domain.errors import FailureCode
from knowledgeflow.domain.keys import upload_key
from knowledgeflow.domain.models import (
    ChunkingOptions,
    ContentType,
    Job,
    JobFailure,
    JobStatus,
    utc_now,
)
from knowledgeflow.worker.poller import Poller
from tests.documents import pdf
from tests.integration.conftest import KEYS

pytestmark = pytest.mark.integration


def create(api: TestClient, data: bytes, content_type: str = "text/plain") -> dict[str, Any]:
    response = api.post(
        "/v1/jobs",
        json={"filename": "doc", "content_type": content_type, "size_bytes": len(data)},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def upload(created: dict[str, Any], data: bytes) -> None:
    form = created["upload"]
    httpx2.post(form["url"], data=form["fields"], files={"file": data}).raise_for_status()


def drain(poller: Poller) -> None:
    """Handle every waiting message. S3 also sends a test event when it is configured."""
    while poller.poll_once(wait_seconds=1):
        pass


def new_job(client_id: str = "client-alpha") -> Job:
    now = utc_now()
    return Job(
        client_id=client_id,
        job_id=uuid7(),
        document_id=uuid7(),
        status=JobStatus.PENDING_UPLOAD,
        filename="doc",
        content_type=ContentType.TEXT,
        size_bytes=4,
        chunking=ChunkingOptions(),
        correlation_id="integration",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize(
    ("data", "content_type", "pages"),
    [
        (pdf("First page", "Second page"), "application/pdf", 2),
        ("Plain notes سلام".encode(), "text/plain", None),
    ],
)
def test_document_travels_through_the_whole_pipeline(
    api: TestClient,
    poller: Poller,
    settings: Settings,
    data: bytes,
    content_type: str,
    pages: int | None,
) -> None:
    created = create(api, data, content_type)
    upload(created, data)
    drain(poller)

    job_url = f"/v1/jobs/{created['job']['job_id']}"
    job = api.get(job_url).json()
    assert (job["status"], job["page_count"]) == ("COMPLETED", pages)
    link = api.get(f"{job_url}/result").json()
    result = httpx2.get(link["download_url"]).raise_for_status().json()
    assert result["document"]["document_id"] == job["document_id"]
    assert result["chunks"][0]["page_end"] == pages
    sqs = sqs_client(settings)
    queue = sqs.get_queue_url(QueueName=settings.processing_queue)["QueueUrl"]
    names = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
    waiting = sqs.get_queue_attributes(QueueUrl=queue, AttributeNames=names)["Attributes"]  # type: ignore[arg-type]
    assert set(waiting.values()) == {"0"}, "the message was not deleted"


def test_upload_policy_restricts_key_type_size_and_lifetime(api: TestClient) -> None:
    # The emulator does not enforce POST policies, so this checks the signed policy itself.
    created = create(api, b"1234")
    policy = json.loads(base64.b64decode(created["upload"]["fields"]["policy"]))
    conditions = policy["conditions"]
    job_id = UUID(created["job"]["job_id"])
    assert ["content-length-range", 4, 4] in conditions
    assert {"Content-Type": "text/plain"} in conditions
    assert {"key": upload_key("client-alpha", job_id)} in conditions


def test_deleting_removes_every_object_version(
    api: TestClient, poller: Poller, settings: Settings
) -> None:
    created = create(api, b"data")
    upload(created, b"data")
    upload(created, b"data")
    drain(poller)
    job_id = created["job"]["job_id"]
    assert api.delete(f"/v1/jobs/{job_id}").status_code == 204
    s3 = s3_client(settings)
    for bucket in (settings.documents_bucket, settings.results_bucket):
        remaining = s3.list_object_versions(Bucket=bucket)
        found = remaining.get("Versions", []) + remaining.get("DeleteMarkers", [])  # type: ignore[operator]
        assert not [entry for entry in found if job_id in entry["Key"]]


def test_processes_the_version_that_was_claimed_first(settings: Settings) -> None:
    store = build_store(settings)
    s3 = s3_client(settings)
    key = upload_key("client-alpha", uuid7())
    first = s3.put_object(Bucket=settings.documents_bucket, Key=key, Body=b"original")
    s3.put_object(Bucket=settings.documents_bucket, Key=key, Body=b"replaced")
    assert store.read_source(key, first["VersionId"]) == b"original"
    assert store.source_size(f"{key}-missing", None) is None
    # Drain the two notifications, so they cannot affect other tests.
    sqs = sqs_client(settings)
    url = sqs.get_queue_url(QueueName=settings.processing_queue)["QueueUrl"]
    sqs.purge_queue(QueueUrl=url)


def test_poison_message_reaches_the_dead_letter_queue(poller: Poller, settings: Settings) -> None:
    sqs = sqs_client(settings)
    queue = sqs.get_queue_url(QueueName=settings.processing_queue)["QueueUrl"]
    dead_letters = sqs.get_queue_url(QueueName=settings.dead_letter_queue)["QueueUrl"]
    marker = uuid4().hex
    sqs.send_message(QueueUrl=queue, MessageBody=marker)
    deadline = time.monotonic() + 20
    bodies: list[str] = []
    while marker not in bodies and time.monotonic() < deadline:
        poller.poll_once(wait_seconds=1)
        response = sqs.receive_message(QueueUrl=dead_letters, VisibilityTimeout=0)
        bodies = [message["Body"] for message in response.get("Messages", [])]
    assert marker in bodies


class TestRepository:
    """The conditional writes, checked against the real DynamoDB expression engine."""

    def _claim(self, settings: Settings, job: Job, token: str, lease: float = 60) -> Job | None:
        now = utc_now()
        return build_repository(settings).claim(
            job.client_id,
            job.job_id,
            lease_token=token,
            now=now,
            lease_expires_at=now + timedelta(seconds=lease),
            source_version_id=f"version-{token}",
        )

    def test_only_one_of_many_concurrent_workers_gets_the_job(self, settings: Settings) -> None:
        job = new_job()
        build_repository(settings).create(job, idempotency_key=None, request_hash="h")
        with ThreadPoolExecutor(8) as pool:
            claims = list(pool.map(lambda n: self._claim(settings, job, str(n)), range(16)))
        assert len([claim for claim in claims if claim]) == 1

    def test_only_one_of_many_concurrent_creates_wins(self, settings: Settings) -> None:
        repository = build_repository(settings)
        jobs = [new_job() for _ in range(12)]
        key = uuid4().hex
        with ThreadPoolExecutor(6) as pool:
            records = list(
                pool.map(
                    lambda j: repository.create(j, idempotency_key=key, request_hash="h"), jobs
                )
            )
        winners = [job for job, record in zip(jobs, records, strict=True) if record is None]
        assert len(winners) == 1
        assert {record.job_id for record in records if record} == {winners[0].job_id}

    def test_expired_lease_is_taken_over_and_the_old_worker_is_fenced_off(
        self, settings: Settings
    ) -> None:
        repository = build_repository(settings)
        job = new_job()
        repository.create(job, idempotency_key=None, request_hash="h")
        stale = self._claim(settings, job, "old", lease=-1)
        current = self._claim(settings, job, "new")
        assert stale is not None
        assert current is not None
        assert current.attempt == 2
        assert current.source_version_id == "version-old", "retries must use the same version"
        done = {"now": utc_now(), "chunk_count": 1, "page_count": None}
        assert not repository.complete(stale, result_key="old", **done)  # type: ignore[arg-type]
        assert repository.complete(current, result_key="new", **done)  # type: ignore[arg-type]
        saved = repository.get(job.client_id, job.job_id)
        assert saved is not None
        assert (saved.status, saved.result_key) == (JobStatus.COMPLETED, "new")

    def test_failure_release_requeue_and_delete(self, settings: Settings) -> None:
        repository = build_repository(settings)
        job = new_job()
        repository.create(job, idempotency_key=None, request_hash="h")
        first = self._claim(settings, job, "a")
        assert first is not None
        assert repository.release(first, now=utc_now())
        second = self._claim(settings, job, "b")
        assert second is not None
        failure = JobFailure(code=FailureCode.PROCESSING_ERROR, message="x", retryable=True)
        assert repository.fail(second, now=utc_now(), failure=failure)
        failed = repository.get(job.client_id, job.job_id)
        assert failed is not None
        assert failed.failure == failure
        assert repository.requeue(failed, now=utc_now()) is not None
        assert repository.requeue(failed, now=utc_now()) is None, "stale view must lose"
        assert repository.mark_deleted(job.client_id, job.job_id, now=utc_now())
        assert not repository.mark_deleted(job.client_id, job.job_id, now=utc_now())
        assert self._claim(settings, job, "c") is None

    def test_listing_pages_and_isolates_clients(self, settings: Settings) -> None:
        repository = build_repository(settings)
        client_id = f"client-{uuid4().hex[:8]}"
        jobs = [new_job(client_id) for _ in range(5)]
        for job in jobs:
            repository.create(job, idempotency_key=job.job_id.hex, request_hash="h")
        first = repository.list_jobs(client_id, limit=3, after=None)
        second = repository.list_jobs(client_id, limit=3, after=first.next_job_id)
        assert [j.job_id for j in first.jobs + second.jobs] == [j.job_id for j in jobs[::-1]]
        assert second.next_job_id is None
        assert repository.get("client-other", jobs[0].job_id) is None


def test_other_client_cannot_read_the_job(api: TestClient) -> None:
    job_id = create(api, b"data")["job"]["job_id"]
    response = api.get(f"/v1/jobs/{job_id}", headers={"X-API-Key": KEYS["client-beta"]})
    assert response.status_code == 404


def test_readiness_against_running_services(api: TestClient) -> None:
    assert api.get("/health/ready").json()["status"] == "ok"
