"""Job use cases behind the HTTP API."""

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid7

from knowledgeflow.config import Settings
from knowledgeflow.domain.errors import (
    ConflictError,
    IdempotencyConflictError,
    InvalidRequestError,
    JobNotFoundError,
)
from knowledgeflow.domain.keys import result_prefix, upload_key
from knowledgeflow.domain.models import ChunkingOptions, ContentType, Job, JobStatus, utc_now
from knowledgeflow.observability import log_event, log_metrics
from knowledgeflow.ports import JobPage, JobRepository, ObjectStore, ProcessingQueue, UploadTarget

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NewJob:
    filename: str
    content_type: ContentType
    size_bytes: int
    chunking: ChunkingOptions


@dataclass(frozen=True)
class UploadGrant:
    target: UploadTarget
    expires_at: datetime


@dataclass(frozen=True)
class CreatedJob:
    job: Job
    upload: UploadGrant | None
    replayed: bool


@dataclass(frozen=True)
class ResultLink:
    url: str
    expires_at: datetime


class JobService:
    def __init__(
        self,
        repository: JobRepository,
        store: ObjectStore,
        queue: ProcessingQueue,
        settings: Settings,
    ) -> None:
        self._repository = repository
        self._store = store
        self._queue = queue
        self._settings = settings

    def create(
        self, client_id: str, request: NewJob, *, idempotency_key: str | None, correlation_id: str
    ) -> CreatedJob:
        if request.size_bytes > self._settings.max_document_bytes:
            raise InvalidRequestError(
                f"size_bytes exceeds the limit of {self._settings.max_document_bytes}."
            )
        now = utc_now()
        job = Job(
            client_id=client_id,
            job_id=uuid7(),
            document_id=uuid7(),
            status=JobStatus.PENDING_UPLOAD,
            filename=request.filename,
            content_type=request.content_type,
            size_bytes=request.size_bytes,
            chunking=request.chunking,
            correlation_id=correlation_id,
            created_at=now,
            updated_at=now,
        )
        fingerprint = _fingerprint(request)
        existing = self._repository.create(
            job, idempotency_key=idempotency_key, request_hash=fingerprint
        )
        if existing is None:
            log_metrics(
                logger,
                "job_created",
                service="api",
                metrics={"JobsCreated": 1},
                job_id=job.job_id,
                client_id=client_id,
            )
            return CreatedJob(job, self._grant_upload(job), replayed=False)
        if existing.request_hash != fingerprint:
            raise IdempotencyConflictError(
                "This Idempotency-Key was already used with a different request."
            )
        original = self.get(client_id, existing.job_id)
        pending = original.status is JobStatus.PENDING_UPLOAD
        return CreatedJob(
            original, self._grant_upload(original) if pending else None, replayed=True
        )

    def renew_upload(self, client_id: str, job_id: UUID) -> UploadGrant:
        job = self.get(client_id, job_id)
        if job.status is not JobStatus.PENDING_UPLOAD:
            raise ConflictError("An upload URL is only available while the upload is pending.")
        return self._grant_upload(job)

    def get(self, client_id: str, job_id: UUID) -> Job:
        job = self._repository.get(client_id, job_id)
        if job is None:
            raise JobNotFoundError("The job does not exist.")
        return job

    def list_jobs(self, client_id: str, *, limit: int, after: UUID | None) -> JobPage:
        return self._repository.list_jobs(client_id, limit=limit, after=after)

    def result_link(self, client_id: str, job_id: UUID) -> ResultLink:
        job = self.get(client_id, job_id)
        if job.status is not JobStatus.COMPLETED or job.result_key is None:
            raise ConflictError("The result is only available once the job is COMPLETED.")
        expires_at = utc_now() + timedelta(seconds=self._settings.result_url_ttl_seconds)
        return ResultLink(self._store.result_url(job.result_key), expires_at)

    def retry(self, client_id: str, job_id: UUID) -> Job:
        job = self.get(client_id, job_id)
        now = utc_now()
        if not self._can_retry(job, now):
            raise ConflictError("The job is not eligible for a retry.")
        requeued = self._repository.requeue(job, now=now)
        if requeued is None:
            raise ConflictError("The job changed at the same time. Fetch it and try again.")
        # The database and the queue cannot be updated atomically. If sending fails, the job
        # stays QUEUED and becomes eligible for a retry again after ``stale_queued_seconds``.
        self._queue.send_retry(client_id, job_id, job.correlation_id)
        log_metrics(
            logger,
            "job_retry_requested",
            service="api",
            metrics={"JobRetries": 1},
            job_id=job_id,
            client_id=client_id,
        )
        return requeued

    def delete(self, client_id: str, job_id: UUID) -> None:
        """Tombstone first, then purge.

        The tombstone stops workers from publishing. If the purge fails, the caller gets an
        error and can repeat the request, because deleting a DELETED job purges again.
        """
        if not self._repository.mark_deleted(client_id, job_id, now=utc_now()):
            self.get(client_id, job_id)  # Not found, or already deleted.
        self._store.purge(
            source_key=upload_key(client_id, job_id),
            result_prefix=result_prefix(client_id, job_id),
        )
        log_event(logger, "job_deleted", job_id=job_id, client_id=client_id)

    def _can_retry(self, job: Job, now: datetime) -> bool:
        if job.attempt >= self._settings.max_attempts:
            return False
        match job.status:
            case JobStatus.FAILED:
                return job.failure is not None and job.failure.retryable
            case JobStatus.PROCESSING:  # The worker died and its message is gone.
                return job.lease_expires_at is not None and job.lease_expires_at < now
            case JobStatus.QUEUED:  # The message was never sent, or was lost.
                stale_after = timedelta(seconds=self._settings.stale_queued_seconds)
                return job.updated_at + stale_after < now
            case _:
                return False

    def _grant_upload(self, job: Job) -> UploadGrant:
        expires_at = utc_now() + timedelta(seconds=self._settings.upload_url_ttl_seconds)
        target = self._store.create_upload(
            upload_key(job.client_id, job.job_id),
            content_type=job.content_type,
            size_bytes=job.size_bytes,
        )
        return UploadGrant(target, expires_at)


def _fingerprint(request: NewJob) -> str:
    payload = asdict(request) | {"chunking": request.chunking.model_dump()}
    return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
