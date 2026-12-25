"""Processing of one document, safe under duplicate and concurrent delivery."""

import logging
import time
from datetime import timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from knowledgeflow import observability
from knowledgeflow.config import Settings
from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.domain.keys import result_key, result_prefix, upload_key
from knowledgeflow.domain.models import Job, JobFailure, JobStatus, utc_now
from knowledgeflow.observability import log_event
from knowledgeflow.ports import JobRepository, ObjectStore
from knowledgeflow.processing.extraction import ExtractionLimits, extract
from knowledgeflow.processing.result import ProcessingResult, build_result

logger = logging.getLogger(__name__)


class Outcome(StrEnum):
    """What to do with the queue message."""

    ACKNOWLEDGE = "ACKNOWLEDGE"  # Done, or nothing left to do: delete the message.
    REDELIVER = "REDELIVER"  # Leave it on the queue, for a retry or the dead-letter queue.


class DocumentProcessor:
    def __init__(self, repository: JobRepository, store: ObjectStore, settings: Settings) -> None:
        self._repository = repository
        self._store = store
        self._settings = settings

    def process(
        self, client_id: str, job_id: UUID, *, version_id: str | None, receive_count: int
    ) -> Outcome:
        now = utc_now()
        job = self._repository.claim(
            client_id,
            job_id,
            lease_token=str(uuid4()),
            now=now,
            lease_expires_at=now + timedelta(seconds=self._settings.lease_seconds),
            source_version_id=version_id,
        )
        if job is None:
            return self._handle_unclaimed(client_id, job_id)

        token = observability.correlation_id.set(job.correlation_id)
        started = time.perf_counter()
        try:
            return self._run(job, started)
        except DocumentError as exc:
            self._fail(job, JobFailure(code=exc.code, message=exc.message, retryable=exc.retryable))
            return Outcome.ACKNOWLEDGE
        except Exception:
            # Unexpected or infrastructure failure: let the queue redeliver, up to its limit.
            logger.exception("processing_error", extra={"context": {"job_id": job.job_id}})
            self._handle_transient_failure(job, receive_count)
            return Outcome.REDELIVER
        finally:
            observability.correlation_id.reset(token)

    def _run(self, job: Job, started: float) -> Outcome:
        result = self._build(job)
        key = result_key(job.client_id, job.job_id, job.attempt)
        self._store.write_result(key, result.model_dump_json().encode())
        published = self._repository.complete(
            job,
            now=utc_now(),
            result_key=key,
            chunk_count=len(result.chunks),
            page_count=result.document.page_count,
        )
        if not published:
            # The lease was lost or the job was deleted meanwhile. Nothing references this
            # attempt's object, so it must not be left behind.
            self._store.delete_result(key)
            log_event(logger, "result_discarded", job_id=job.job_id, attempt=job.attempt)
            return Outcome.ACKNOWLEDGE
        log_event(
            logger,
            "job_completed",
            job_id=job.job_id,
            client_id=job.client_id,
            attempt=job.attempt,
            chunks=len(result.chunks),
            size_bytes=job.size_bytes,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return Outcome.ACKNOWLEDGE

    def _build(self, job: Job) -> ProcessingResult:
        key = upload_key(job.client_id, job.job_id)
        size = self._store.source_size(key, job.source_version_id)
        # Never trust the upload policy alone: check the size before downloading anything.
        if size is None:
            raise DocumentError(
                FailureCode.SOURCE_NOT_FOUND, "The uploaded document no longer exists."
            )
        if size > self._settings.max_document_bytes:
            raise DocumentError(FailureCode.FILE_TOO_LARGE, "The document exceeds the size limit.")
        if size == 0:
            raise DocumentError(FailureCode.EMPTY_DOCUMENT, "The document is empty.")
        if size != job.size_bytes:
            raise DocumentError(
                FailureCode.SIZE_MISMATCH, "The upload does not match the declared size."
            )
        data = self._store.read_source(key, job.source_version_id)
        limits = ExtractionLimits(
            max_pages=self._settings.max_pages,
            max_chars=self._settings.max_extracted_chars,
            deadline_seconds=self._settings.processing_deadline_seconds,
        )
        extracted = extract(data, job.content_type, limits)
        return build_result(job, data, extracted, max_chunks=self._settings.max_chunks)

    def _handle_unclaimed(self, client_id: str, job_id: UUID) -> Outcome:
        job = self._repository.get(client_id, job_id)
        if job is not None and job.status in (JobStatus.PROCESSING, JobStatus.QUEUED):
            # Another worker holds a valid lease. Keep the message: if that worker dies, this
            # copy will take over once the lease has expired.
            return Outcome.REDELIVER
        if job is None or job.status is JobStatus.DELETED:
            # An upload URL can outlive its job, so remove whatever arrived too late.
            self._store.purge(
                source_key=upload_key(client_id, job_id),
                result_prefix=result_prefix(client_id, job_id),
            )
        log_event(
            logger,
            "message_ignored",
            job_id=job_id,
            job_status=job.status if job else "MISSING",
        )
        return Outcome.ACKNOWLEDGE

    def _handle_transient_failure(self, job: Job, receive_count: int) -> None:
        try:
            if receive_count >= self._settings.max_receive_count:
                # Last delivery. The message goes to the dead-letter queue for operators, and
                # the client sees a failure that can be retried.
                message = "Processing failed repeatedly. The job can be retried."
                self._fail(
                    job,
                    JobFailure(code=FailureCode.PROCESSING_ERROR, message=message, retryable=True),
                )
            else:
                self._repository.release(job, now=utc_now())
        except Exception:
            # The database is unavailable as well. The lease will expire by itself.
            logger.exception("lease_release_failed", extra={"context": {"job_id": job.job_id}})

    def _fail(self, job: Job, failure: JobFailure) -> None:
        recorded = self._repository.fail(job, now=utc_now(), failure=failure)
        log_event(
            logger,
            "job_failed",
            job_id=job.job_id,
            client_id=job.client_id,
            attempt=job.attempt,
            code=failure.code,
            retryable=failure.retryable,
            recorded=recorded,
        )
