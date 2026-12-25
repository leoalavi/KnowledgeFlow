"""Boundaries to external services. Core logic depends on these, never on boto3."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from knowledgeflow.domain.models import Job, JobFailure


@dataclass(frozen=True)
class IdempotencyRecord:
    job_id: UUID
    request_hash: str


@dataclass(frozen=True)
class JobPage:
    jobs: list[Job]
    next_job_id: UUID | None


@dataclass(frozen=True)
class UploadTarget:
    url: str
    fields: Mapping[str, str]


@dataclass(frozen=True)
class Allowance:
    allowed: bool
    retry_after: int = 0


class RateLimiter(Protocol):
    def hit(
        self, client_id: str, name: str, *, limit: int, window_seconds: int, now: datetime
    ) -> Allowance:
        """Count one use of ``name`` in the current window, unless the limit is reached."""


class JobRepository(Protocol):
    """Every mutation is conditional. ``None`` or ``False`` means the condition did not hold."""

    def create(
        self, job: Job, *, idempotency_key: str | None, request_hash: str
    ) -> IdempotencyRecord | None:
        """Store the job, or return the record of the request that already used the key."""

    def get(self, client_id: str, job_id: UUID) -> Job | None: ...

    def list_jobs(self, client_id: str, *, limit: int, after: UUID | None) -> JobPage: ...

    def claim(
        self,
        client_id: str,
        job_id: UUID,
        *,
        lease_token: str,
        now: datetime,
        lease_expires_at: datetime,
        source_version_id: str | None,
    ) -> Job | None: ...

    def complete(
        self, job: Job, *, now: datetime, result_key: str, chunk_count: int, page_count: int | None
    ) -> bool: ...

    def fail(self, job: Job, *, now: datetime, failure: JobFailure) -> bool: ...

    def release(self, job: Job, *, now: datetime) -> bool: ...

    def requeue(self, job: Job, *, now: datetime) -> Job | None: ...

    def mark_deleted(self, client_id: str, job_id: UUID, *, now: datetime) -> bool: ...

    def check(self) -> None: ...


class ObjectStore(Protocol):
    def create_upload(self, key: str, *, content_type: str, size_bytes: int) -> UploadTarget: ...

    def source_size(self, key: str, version_id: str | None) -> int | None: ...

    def read_source(self, key: str, version_id: str | None) -> bytes: ...

    def delete_source_version(self, key: str, version_id: str) -> None:
        """Permanently remove one version. Removing it again must not fail."""

    def write_result(self, key: str, body: bytes) -> None: ...

    def delete_result(self, key: str) -> None: ...

    def result_url(self, key: str) -> str: ...

    def purge(self, *, source_key: str, result_prefix: str) -> None: ...

    def check(self) -> None: ...


class ProcessingQueue(Protocol):
    def send_retry(self, client_id: str, job_id: UUID, correlation_id: str) -> None: ...

    def defer(self, receipt_handle: str, seconds: int) -> None:
        """Make a received message visible again after ``seconds``."""

    def check(self) -> None: ...
