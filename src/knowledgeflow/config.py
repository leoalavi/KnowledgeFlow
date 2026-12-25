"""Runtime configuration, loaded from ``KF_``-prefixed environment variables."""

from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ClientId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]
Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

_RESOURCE_NAMES = (
    "jobs_table",
    "documents_bucket",
    "results_bucket",
    "processing_queue",
    "dead_letter_queue",
)


class Environment(StrEnum):
    LOCAL = "local"
    AWS = "aws"


class Scope(StrEnum):
    READ = "jobs:read"
    WRITE = "jobs:write"
    DELETE = "jobs:delete"


class ApiKey(BaseModel):
    """One credential. A client may have several, so keys can be rotated without downtime."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    client_id: ClientId
    sha256: Sha256Hex  # The key itself is never configured or stored.
    scopes: frozenset[Scope] = frozenset(Scope)
    expires_at: AwareDatetime | None = None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KF_", extra="ignore")

    environment: Environment = Environment.LOCAL
    aws_region: str = "ap-southeast-2"
    log_level: str = "INFO"

    # Emulator endpoints. Mandatory locally and forbidden in AWS (see the validator).
    dynamodb_endpoint_url: str | None = None
    s3_endpoint_url: str | None = None
    s3_public_endpoint_url: str | None = Field(
        default=None,
        description="Endpoint placed in presigned URLs when clients reach S3 via another host.",
    )
    sqs_endpoint_url: str | None = None

    jobs_table: str = "knowledgeflow-local-jobs"
    documents_bucket: str = "knowledgeflow-local-documents"
    results_bucket: str = "knowledgeflow-local-results"
    processing_queue: str = "knowledgeflow-local-processing"
    dead_letter_queue: str = "knowledgeflow-local-processing-dlq"

    api_keys: list[ApiKey] = Field(default_factory=list)
    requests_per_minute: int = Field(default=300, gt=0)
    documents_per_day: int = Field(default=1_000, gt=0)

    max_document_bytes: int = Field(default=25 * 1024 * 1024, gt=0)
    max_pages: int = Field(default=2_000, gt=0)
    max_extracted_chars: int = Field(default=10_000_000, gt=0)
    max_chunks: int = Field(default=50_000, gt=0)
    parser_memory_bytes: int = Field(default=1024 * 1024 * 1024, ge=256 * 1024 * 1024)
    upload_url_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    result_url_ttl_seconds: int = Field(default=300, ge=30, le=3600)

    parser_timeout_seconds: int = Field(default=120, gt=0)
    lease_seconds: int = Field(default=180, gt=0)
    visibility_timeout_seconds: int = Field(default=240, gt=0, le=43_200)
    max_receive_count: int = Field(default=4, ge=1)
    max_attempts: int = Field(default=10, ge=1, description="Per job, across client retries.")
    retry_base_seconds: int = Field(default=5, ge=1)
    retry_max_seconds: int = Field(default=300, ge=1)
    stale_queued_seconds: int = Field(default=900, gt=0)

    idempotency_ttl_seconds: int = 24 * 3600
    pending_upload_ttl_seconds: int = 7 * 24 * 3600
    tombstone_ttl_seconds: int = 30 * 24 * 3600

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        endpoints = (self.dynamodb_endpoint_url, self.s3_endpoint_url, self.sqs_endpoint_url)
        if self.environment is Environment.LOCAL and not all(endpoints):
            raise ValueError(
                "local environment requires KF_DYNAMODB_ENDPOINT_URL, KF_S3_ENDPOINT_URL and "
                "KF_SQS_ENDPOINT_URL so that it can never reach a real AWS account"
            )
        if self.environment is Environment.AWS:
            if any((*endpoints, self.s3_public_endpoint_url)):
                raise ValueError("endpoint overrides are only permitted in the local environment")
            if missing := [n for n in _RESOURCE_NAMES if n not in self.model_fields_set]:
                raise ValueError(f"the aws environment requires explicit names for {missing}")
        # A message must stay hidden for longer than a lease, and a lease must outlive the work.
        if not self.parser_timeout_seconds < self.lease_seconds < self.visibility_timeout_seconds:
            raise ValueError("require parser timeout < lease < visibility timeout")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
