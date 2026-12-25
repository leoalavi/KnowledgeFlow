"""In-memory ports with the same conditional semantics as the AWS adapters."""

from datetime import datetime
from uuid import UUID

from knowledgeflow.domain.models import Job, JobFailure, JobStatus, sources_of
from knowledgeflow.ports import Allowance, IdempotencyRecord, JobPage, UploadTarget


class FakeRepository:
    def __init__(self) -> None:
        self.jobs: dict[tuple[str, UUID], Job] = {}
        self.idempotency: dict[tuple[str, str], IdempotencyRecord] = {}
        self.unavailable = False

    def create(
        self, job: Job, *, idempotency_key: str | None, request_hash: str
    ) -> IdempotencyRecord | None:
        if idempotency_key is not None:
            key = (job.client_id, idempotency_key)
            if key in self.idempotency:
                return self.idempotency[key]
            self.idempotency[key] = IdempotencyRecord(job.job_id, request_hash)
        self.jobs[job.client_id, job.job_id] = job
        return None

    def get(self, client_id: str, job_id: UUID) -> Job | None:
        self.check()
        return self.jobs.get((client_id, job_id))

    def list_jobs(self, client_id: str, *, limit: int, after: UUID | None) -> JobPage:
        ids = sorted((j for c, j in self.jobs if c == client_id), reverse=True)
        ids = [j for j in ids if after is None or j < after]
        page = [self.jobs[client_id, j] for j in ids[:limit]]
        return JobPage(page, page[-1].job_id if len(ids) > limit else None)

    def claim(
        self,
        client_id: str,
        job_id: UUID,
        *,
        lease_token: str,
        now: datetime,
        lease_expires_at: datetime,
        source_version_id: str | None,
    ) -> Job | None:
        self.check()
        job = self.jobs.get((client_id, job_id))
        if job is None or job.status not in sources_of(JobStatus.PROCESSING):
            return None
        if job.status is JobStatus.PROCESSING and (
            job.lease_expires_at is None or job.lease_expires_at >= now
        ):
            return None
        return self._save(
            job,
            status=JobStatus.PROCESSING,
            attempt=job.attempt + 1,
            lease_token=lease_token,
            lease_expires_at=lease_expires_at,
            source_version_id=job.source_version_id or source_version_id,
            updated_at=now,
            failure=None,
        )

    def complete(
        self, job: Job, *, now: datetime, result_key: str, chunk_count: int, page_count: int | None
    ) -> bool:
        return self._leave(
            job,
            status=JobStatus.COMPLETED,
            updated_at=now,
            result_key=result_key,
            chunk_count=chunk_count,
            page_count=page_count,
        )

    def fail(self, job: Job, *, now: datetime, failure: JobFailure) -> bool:
        return self._leave(job, status=JobStatus.FAILED, updated_at=now, failure=failure)

    def release(self, job: Job, *, now: datetime) -> bool:
        return self._leave(job, status=JobStatus.QUEUED, updated_at=now)

    def requeue(self, job: Job, *, now: datetime) -> Job | None:
        if self.jobs.get((job.client_id, job.job_id)) != job:
            return None
        return self._save(
            job,
            status=JobStatus.QUEUED,
            updated_at=now,
            failure=None,
            lease_token=None,
            lease_expires_at=None,
        )

    def mark_deleted(self, client_id: str, job_id: UUID, *, now: datetime) -> bool:
        job = self.jobs.get((client_id, job_id))
        if job is None or job.status is JobStatus.DELETED:
            return False
        self._save(
            job,
            status=JobStatus.DELETED,
            updated_at=now,
            filename=None,
            lease_token=None,
            lease_expires_at=None,
            result_key=None,
            failure=None,
        )
        return True

    def check(self) -> None:
        if self.unavailable:
            raise ConnectionError("database unavailable")

    def _leave(self, job: Job, **changes: object) -> bool:
        self.check()
        current = self.jobs[job.client_id, job.job_id]
        if current.status is not JobStatus.PROCESSING or current.lease_token != job.lease_token:
            return False
        self._save(current, lease_token=None, lease_expires_at=None, **changes)
        return True

    def _save(self, job: Job, **changes: object) -> Job:
        updated = job.model_copy(update=changes)
        self.jobs[job.client_id, job.job_id] = updated
        return updated


class FakeStore:
    def __init__(self) -> None:
        self.sources: dict[str, bytes] = {}
        self.results: dict[str, bytes] = {}
        self.removed_versions: list[tuple[str, str]] = []
        self.reads = 0
        self.fail_writes = False

    def create_upload(self, key: str, *, content_type: str, size_bytes: int) -> UploadTarget:
        return UploadTarget("https://storage.test/", {"key": key, "Content-Type": content_type})

    def source_size(self, key: str, version_id: str | None) -> int | None:
        return len(self.sources[key]) if key in self.sources else None

    def read_source(self, key: str, version_id: str | None) -> bytes:
        self.reads += 1
        return self.sources[key]

    def delete_source_version(self, key: str, version_id: str) -> None:
        self.removed_versions.append((key, version_id))

    def write_result(self, key: str, body: bytes) -> None:
        if self.fail_writes:
            raise ConnectionError("storage unavailable")
        self.results[key] = body

    def delete_result(self, key: str) -> None:
        self.results.pop(key, None)

    def result_url(self, key: str) -> str:
        return f"https://storage.test/{key}"

    def purge(self, *, source_key: str, result_prefix: str) -> None:
        self.sources.pop(source_key, None)
        for key in [k for k in self.results if k.startswith(result_prefix)]:
            del self.results[key]

    def check(self) -> None: ...


class FakeRateLimiter:
    def __init__(self) -> None:
        self.hits: dict[tuple[str, str, int], int] = {}

    def hit(
        self, client_id: str, name: str, *, limit: int, window_seconds: int, now: datetime
    ) -> Allowance:
        window = int(now.timestamp()) // window_seconds
        used = self.hits.get((client_id, name, window), 0)
        if used >= limit:
            return Allowance(allowed=False, retry_after=1)
        self.hits[client_id, name, window] = used + 1
        return Allowance(allowed=True)


class FakeQueue:
    def __init__(self) -> None:
        self.deferred: list[tuple[str, int]] = []
        self.sent: list[tuple[str, UUID, str]] = []
        self.unavailable = False

    def send_retry(self, client_id: str, job_id: UUID, correlation_id: str) -> None:
        self.check()
        self.sent.append((client_id, job_id, correlation_id))

    def defer(self, receipt_handle: str, seconds: int) -> None:
        self.check()
        self.deferred.append((receipt_handle, seconds))

    def check(self) -> None:
        if self.unavailable:
            raise ConnectionError("queue unavailable")
