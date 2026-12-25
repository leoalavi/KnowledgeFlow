"""boto3 client construction."""

from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config

from knowledgeflow.config import Environment, Settings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb import DynamoDBClient
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_sqs import SQSClient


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
        options |= {"aws_access_key_id": "local", "aws_secret_access_key": "local"}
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
