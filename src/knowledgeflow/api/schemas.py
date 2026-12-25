"""HTTP request and response contracts."""

from collections.abc import Mapping
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from knowledgeflow.domain.models import (
    ChunkingOptions,
    ContentType,
    Job,
    JobFailure,
    JobStatus,
    Timestamp,
)
from knowledgeflow.services.jobs import UploadGrant

Filename = Annotated[
    str,
    StringConstraints(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f\x7f]+$"),
]


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: Filename = Field(examples=["lecture-01.pdf"])
    content_type: ContentType
    size_bytes: int = Field(gt=0, description="Exact file size. The upload must match it.")
    chunking: ChunkingOptions = Field(default_factory=ChunkingOptions)


class JobResponse(BaseModel):
    job_id: UUID
    document_id: UUID
    status: JobStatus
    filename: str | None
    content_type: ContentType
    size_bytes: int
    chunking: ChunkingOptions
    correlation_id: str
    created_at: Timestamp
    updated_at: Timestamp
    attempt: int
    chunk_count: int | None
    page_count: int | None
    failure: JobFailure | None

    @classmethod
    def from_job(cls, job: Job) -> Self:
        # Built from an explicit field list: lease tokens and object keys stay internal.
        return cls.model_validate(job.model_dump(include=set(cls.model_fields)))


class UploadResponse(BaseModel):
    method: Literal["POST"] = "POST"
    url: str
    fields: Mapping[str, str] = Field(
        description="Send these as multipart form fields, before a final field named 'file'."
    )
    expires_at: Timestamp

    @classmethod
    def from_grant(cls, grant: UploadGrant) -> Self:
        return cls(url=grant.target.url, fields=grant.target.fields, expires_at=grant.expires_at)


class CreateJobResponse(BaseModel):
    job: JobResponse
    upload: UploadResponse | None = Field(
        description="Null when a replayed request refers to a job that was already uploaded."
    )


class JobListResponse(BaseModel):
    items: list[JobResponse]
    next_cursor: str | None


class ResultResponse(BaseModel):
    schema_version: str
    download_url: str
    expires_at: Timestamp


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, Literal["ok", "unavailable"]] = Field(default_factory=dict)


class Problem(BaseModel):
    """RFC 9457 problem details."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str
    code: str
    correlation_id: str | None
