"""Fixtures for tests against DynamoDB Local and the S3/SQS emulator.

Every session uses its own uniquely named resources, and only localhost is accepted, so these
tests cannot touch real AWS resources or the data of a running local stack.
"""

import os
from collections.abc import Iterator
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from knowledgeflow.adapters.clients import dynamodb_client, s3_client, sqs_client
from knowledgeflow.api.app import create_app
from knowledgeflow.bootstrap import (
    build_processor,
    build_queue,
    build_rate_limiter,
    build_repository,
    build_store,
)
from knowledgeflow.config import Environment, Settings
from knowledgeflow.local.poller import Poller
from knowledgeflow.local.provision import provision
from tests.unit.conftest import api_key

KEYS = {"client-alpha": "integration-alpha", "client-beta": "integration-beta"}


@pytest.fixture(scope="session")
def settings() -> Iterator[Settings]:
    dynamodb = os.environ.get("KF_DYNAMODB_ENDPOINT_URL", "http://localhost:8000")
    s3 = os.environ.get("KF_S3_ENDPOINT_URL", "http://localhost:5566")
    sqs_url = os.environ.get("KF_SQS_ENDPOINT_URL", "http://localhost:9324")
    for url in (dynamodb, s3, sqs_url):
        assert urlsplit(url).hostname in {"localhost", "127.0.0.1"}, f"refusing to test on {url}"
    prefix = f"kf-test-{uuid4().hex[:12]}"
    settings = Settings(
        environment=Environment.LOCAL,
        dynamodb_endpoint_url=dynamodb,
        s3_endpoint_url=s3,
        s3_public_endpoint_url=s3,
        sqs_endpoint_url=sqs_url,
        jobs_table=f"{prefix}-jobs",
        documents_bucket=f"{prefix}-documents",
        results_bucket=f"{prefix}-results",
        processing_queue=f"{prefix}-processing",
        dead_letter_queue=f"{prefix}-dlq",
        api_keys=[api_key(client, key) for client, key in KEYS.items()],
        requests_per_minute=10_000,
        parser_timeout_seconds=3,
        lease_seconds=4,
        visibility_timeout_seconds=5,
        retry_base_seconds=1,
        retry_max_seconds=1,
        max_receive_count=2,
    )
    provision(settings)
    provision(settings)  # Must be repeatable.
    yield settings
    dynamodb_client(settings).delete_table(TableName=settings.jobs_table)
    sqs = sqs_client(settings)
    for name in (settings.processing_queue, settings.dead_letter_queue):
        sqs.delete_queue(QueueUrl=sqs.get_queue_url(QueueName=name)["QueueUrl"])
    build_store(settings).purge(source_key="uploads/", result_prefix="results/")
    for bucket in (settings.documents_bucket, settings.results_bucket):
        s3_client(settings).delete_bucket(Bucket=bucket)  # Fails unless it is empty.


@pytest.fixture
def api(settings: Settings) -> TestClient:
    app = create_app(
        settings,
        build_repository(settings),
        build_store(settings),
        build_queue(settings),
        build_rate_limiter(settings),
    )
    return TestClient(app, headers={"X-API-Key": KEYS["client-alpha"]})


@pytest.fixture
def poller(settings: Settings) -> Poller:
    return Poller(sqs_client(settings), build_processor(settings), build_queue(settings), settings)
