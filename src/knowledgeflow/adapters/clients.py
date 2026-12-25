"""boto3 client construction."""

from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, HTTPClientError
from botocore.exceptions import ConnectionError as BotoConnectionError

from knowledgeflow.config import Environment, Settings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb import DynamoDBClient
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_sqs import SQSClient


# Fixed credentials of the local emulators (see compose.yaml). They are worthless elsewhere.
LOCAL_ACCESS_KEY = "knowledgeflowlocal"  # DynamoDB Local accepts only letters and digits.
LOCAL_SECRET_KEY = "local-development-only"  # noqa: S105


def _options(settings: Settings, endpoint_url: str | None) -> dict[str, Any]:
    options: dict[str, Any] = {
        "region_name": settings.aws_region,
        "endpoint_url": endpoint_url,
        "config": Config(
            connect_timeout=3,
            read_timeout=30,
            retries={"mode": "standard", "total_max_attempts": 3},
            signature_version="v4",
            s3={"addressing_style": "path" if endpoint_url else "virtual"},
        ),
    }
    if settings.environment is Environment.LOCAL:
        # Explicit dummy credentials stop boto3 from ever reading a real AWS profile.
        options |= {
            "aws_access_key_id": LOCAL_ACCESS_KEY,
            "aws_secret_access_key": LOCAL_SECRET_KEY,
        }
    return options


def dynamodb_client(settings: Settings) -> DynamoDBClient:
    return boto3.client("dynamodb", **_options(settings, settings.dynamodb_endpoint_url))


def s3_client(settings: Settings, *, public: bool = False) -> S3Client:
    endpoint = settings.s3_endpoint_url
    if public and settings.s3_public_endpoint_url:
        endpoint = settings.s3_public_endpoint_url
    return boto3.client("s3", **_options(settings, endpoint))


def sqs_client(settings: Settings) -> SQSClient:
    return boto3.client("sqs", **_options(settings, settings.sqs_endpoint_url))


_TEMPORARY_CODES = {
    "ProvisionedThroughputExceededException",
    "RequestLimitExceeded",
    "SlowDown",
    "Throttling",
    "ThrottlingException",
    # Reasons for a cancelled transaction. A conflict means that another request was changing the
    # same item at that moment, for example one with the same Idempotency-Key.
    "ProvisionedThroughputExceeded",
    "ThrottlingError",
    "TransactionConflict",
}


def is_temporary(error: Exception) -> bool:
    """Whether a dependency was unreachable or overloaded, so that a later attempt may succeed."""
    if isinstance(error, ClientError):
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        reasons = error.response.get("CancellationReasons", [])
        codes = {error.response["Error"]["Code"], *(reason.get("Code") for reason in reasons)}
        return status >= 500 or not codes.isdisjoint(_TEMPORARY_CODES)  # noqa: PLR2004
    return isinstance(error, HTTPClientError | BotoConnectionError)
