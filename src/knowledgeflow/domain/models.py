"""Job aggregate and its state machine."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PlainSerializer, model_validator

from knowledgeflow.domain.errors import FailureCode

MIN_CHUNK_CHARS = 100
MAX_CHUNK_CHARS = 20_000


def utc_now() -> datetime:
    return datetime.now(UTC)


def format_timestamp(value: datetime) -> str:
    """Fixed-width UTC text, so lexicographic comparison in DynamoDB is chronological."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


Timestamp = Annotated[AwareDatetime, PlainSerializer(format_timestamp, return_type=str)]


class JobStatus(StrEnum):
    PENDING_UPLOAD = "PENDING_UPLOAD"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    DELETED = "DELETED"


# PROCESSING -> PROCESSING is a new worker taking over an expired lease.
ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.PENDING_UPLOAD: frozenset({JobStatus.PROCESSING, JobStatus.DELETED}),
    JobStatus.QUEUED: frozenset({JobStatus.PROCESSING, JobStatus.QUEUED, JobStatus.DELETED}),
    JobStatus.PROCESSING: frozenset(
        {
            JobStatus.PROCESSING,
            JobStatus.QUEUED,
            JobStatus.COMPLETED,
            JobStatus.FAILED,
            JobStatus.DELETED,
        }
    ),
    JobStatus.COMPLETED: frozenset({JobStatus.DELETED}),
    JobStatus.FAILED: frozenset({JobStatus.QUEUED, JobStatus.DELETED}),
    JobStatus.DELETED: frozenset(),
}


def sources_of(target: JobStatus) -> frozenset[JobStatus]:
    return frozenset(s for s, targets in ALLOWED_TRANSITIONS.items() if target in targets)


class ContentType(StrEnum):
    PDF = "application/pdf"
    TEXT = "text/plain"


class ChunkingOptions(BaseModel):
    """Sizes are characters, not tokens: tokenisation belongs to the consumer's model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_chars: int = Field(default=1_200, ge=MIN_CHUNK_CHARS, le=MAX_CHUNK_CHARS)
    overlap_chars: int = Field(default=150, ge=0)

    @model_validator(mode="after")
    def _overlap_leaves_room_for_progress(self) -> Self:
        if self.overlap_chars > self.max_chars // 2:
            raise ValueError("overlap_chars must not exceed half of max_chars")
        return self


class JobFailure(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: FailureCode
    message: str
    retryable: bool


class Job(BaseModel):
    model_config = ConfigDict(frozen=True)

    client_id: str
    job_id: UUID
    document_id: UUID
    status: JobStatus
    filename: str | None = None  # Removed when the job is deleted.
    content_type: ContentType
    size_bytes: int
    chunking: ChunkingOptions
    correlation_id: str
    created_at: Timestamp
    updated_at: Timestamp
    attempt: int = 0
    source_version_id: str | None = None
    lease_token: str | None = None
    lease_expires_at: Timestamp | None = None
    result_key: str | None = None
    chunk_count: int | None = None
    page_count: int | None = None
    failure: JobFailure | None = None
