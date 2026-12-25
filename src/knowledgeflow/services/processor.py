"""Processing of one document, safe under duplicate and concurrent delivery."""

import logging
import math
import random
import time
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from knowledgeflow import observability
from knowledgeflow.config import Settings
from knowledgeflow.domain.errors import DocumentError, FailureCode
from knowledgeflow.domain.keys import result_key, result_prefix, upload_key
from knowledgeflow.domain.models import Job, JobFailure, JobStatus, utc_now
from knowledgeflow.observability import log_metrics
from knowledgeflow.ports import JobRepository, ObjectStore
from knowledgeflow.processing.extraction import extract
from knowledgeflow.processing.isolation import ExtractionLimits
from knowledgeflow.processing.result import ProcessingResult, build_result

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Outcome:
    """What to do with the queue message."""

    acknowledge: bool  # True: nothing left to do, delete it. False: leave it on the queue.
    retry_after: int = 0  # Seconds until the message should be delivered again.


DONE = Outcome(acknowledge=True)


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
            return self._handle_unclaimed(client_id, job_id, version_id)

        token = observability.correlation_id.set(job.correlation_id)
        started = time.perf_counter()
        try:
            self._remove_extra_upload(job, version_id)
            self._run(job, started)
            return DONE
        except DocumentError as exc:
            self._fail(job, JobFailure(code=exc.code, message=exc.message, retryable=exc.retryable))
            return DONE
        except Exception:
            # Unexpected or infrastructure failure: let the queue redeliver, up to its limit.
            logger.exception("processing_error", extra={"context": {"job_id": job.job_id}})
            self._handle_transient_failure(job, receive_count)
            return Outcome(acknowledge=False, retry_after=self.backoff(receive_count))
        finally:
            observability.correlation_id.reset(token)

    def backoff(self, receive_count: int) -> int:
        """Exponential delay with jitter, so failed messages do not all come back at once."""
        settings = self._settings
        ceiling = min(settings.retry_max_seconds, settings.retry_base_seconds * 2**receive_count)
        return math.ceil(random.uniform(ceiling / 2, ceiling))  # noqa: S311 - not a secret

    def _run(self, job: Job, started: float) -> None:
        result = self._build(job)
        key = result_key(job.client_id, job.job_id, job.attempt)
        self._store.write_result(key, result.model_dump_json().encode())
        finished = utc_now()
        published = self._repository.complete(
            job,
            now=finished,
            result_key=key,
            chunk_count=len(result.chunks),
            page_count=result.document.page_count,
        )
        if not published and not self._is_published(job, key):
            # The lease was lost or the job was deleted meanwhile. Nothing references this
            # attempt's object, so it must not be left behind.
            self._store.delete_result(key)
            self._log("result_discarded", job, {"ResultsDiscarded": 1})
            return
        self._remove_earlier_results(job)
        self._log(
            "job_completed",
            job,
            {
                "JobsCompleted": 1,
                "ProcessingMs": round((time.perf_counter() - started) * 1000, 1),
                "EndToEndMs": round((finished - job.created_at).total_seconds() * 1000, 1),
                "DocumentBytes": job.size_bytes,
                "Chunks": len(result.chunks),
            },
        )

    def _is_published(self, job: Job, key: str) -> bool:
        """Whether our own update went through although it was reported as refused.

        If the answer to a successful write is lost, the SDK repeats the write, and the repeated
        one fails its condition. Deleting the result then would destroy a published document.
        """
        current = self._repository.get(job.client_id, job.job_id)
        return current is not None and current.result_key == key

    def _remove_earlier_results(self, job: Job) -> None:
        """A worker that died between storing and publishing leaves an unreferenced object."""
        try:
            for attempt in range(1, job.attempt):
                self._store.delete_result(result_key(job.client_id, job.job_id, attempt))
        except Exception:
            # The job is complete. Leftovers are also removed when the job is deleted.
            logger.exception("cleanup_failed", extra={"context": {"job_id": job.job_id}})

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
            timeout_seconds=self._settings.parser_timeout_seconds,
            memory_bytes=self._settings.parser_memory_bytes,
        )
        extracted = extract(data, job.content_type, limits)
        return build_result(job, data, extracted, max_chunks=self._settings.max_chunks)

    def _remove_extra_upload(self, job: Job, version_id: str | None) -> None:
        """An upload form can be used repeatedly until it expires, and S3 keeps every version.

        Only the version of the first claim is ever read. Each upload sends its own message, so
        removing the version of that message keeps storage at one source object per job.
        """
        if version_id is None or job.source_version_id in (None, version_id):
            return
        self._store.delete_source_version(upload_key(job.client_id, job.job_id), version_id)
        self._log("extra_upload_removed", job, {"ExtraUploadsRemoved": 1})

    def _handle_unclaimed(self, client_id: str, job_id: UUID, version_id: str | None) -> Outcome:
        job = self._repository.get(client_id, job_id)
        if job is not None and job.status is not JobStatus.DELETED:
            self._remove_extra_upload(job, version_id)
        if job is not None and job.status in (JobStatus.PROCESSING, JobStatus.QUEUED):
            # Another worker holds a valid lease. Keep this copy as a backup and look again just
            # after the lease ends. By then the job is finished, or its worker is dead.
            remaining = 0.0
            if job.lease_expires_at is not None:
                remaining = (job.lease_expires_at - utc_now()).total_seconds()
            return Outcome(acknowledge=False, retry_after=max(math.ceil(remaining), 0) + 1)
        if job is None or job.status is JobStatus.DELETED:
            # An upload URL can outlive its job, so remove whatever arrived too late.
            self._store.purge(
                source_key=upload_key(client_id, job_id),
                result_prefix=result_prefix(client_id, job_id),
            )
        log_metrics(
            logger,
            "message_ignored",
            service="worker",
            metrics={"MessagesIgnored": 1},
            job_id=job_id,
            job_status=job.status if job else "MISSING",
        )
        return DONE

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
                self._log("job_released", job, {"TransientErrors": 1})
        except Exception:
            # The database is unavailable as well. The lease will expire by itself.
            logger.exception("lease_release_failed", extra={"context": {"job_id": job.job_id}})

    def _fail(self, job: Job, failure: JobFailure) -> None:
        recorded = self._repository.fail(job, now=utc_now(), failure=failure)
        self._log(
            "job_failed",
            job,
            {"JobsFailed": 1},
            dimensions={"FailureCode": failure.code},
            retryable=failure.retryable,
            recorded=recorded,
        )

    @staticmethod
    def _log(
        message: str,
        job: Job,
        metrics: dict[str, float],
        dimensions: dict[str, str] | None = None,
        **context: object,
    ) -> None:
        log_metrics(
            logger,
            message,
            service="worker",
            metrics=metrics,
            dimensions=dimensions,
            job_id=job.job_id,
            client_id=job.client_id,
            attempt=job.attempt,
            **context,
        )
