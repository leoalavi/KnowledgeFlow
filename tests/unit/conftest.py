from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from knowledgeflow.api.app import create_app
from knowledgeflow.config import ApiKey, Environment, Settings
from knowledgeflow.domain.keys import upload_key
from knowledgeflow.domain.models import Job
from knowledgeflow.services.processor import DocumentProcessor, Outcome
from tests.fakes import FakeQueue, FakeRateLimiter, FakeRepository, FakeStore

ALPHA, BETA = "client-alpha", "client-beta"
KEYS = {ALPHA: "alpha-test-key", BETA: "beta-test-key"}


@dataclass
class System:
    """The whole application on in-memory ports."""

    settings: Settings
    repository: FakeRepository = field(default_factory=FakeRepository)
    store: FakeStore = field(default_factory=FakeStore)
    queue: FakeQueue = field(default_factory=FakeQueue)
    limiter: FakeRateLimiter = field(default_factory=FakeRateLimiter)

    def __post_init__(self) -> None:
        self.api = TestClient(
            create_app(self.settings, self.repository, self.store, self.queue, self.limiter)
        )
        self.processor = DocumentProcessor(self.repository, self.store, self.settings)

    def headers(self, client: str = ALPHA, **extra: str) -> dict[str, str]:
        return {"X-API-Key": KEYS[client], **extra}

    def submit(
        self,
        data: bytes,
        content_type: str = "text/plain",
        client: str = ALPHA,
        upload: bytes | None = None,
        **body: Any,
    ) -> UUID:
        """Create a job for ``data`` and upload it (or ``upload``, to simulate tampering)."""
        response = self.api.post(
            "/v1/jobs",
            headers=self.headers(client),
            json={
                "filename": "notes.txt",
                "content_type": content_type,
                "size_bytes": len(data) or 1,
                **body,
            },
        )
        assert response.status_code == 201, response.text
        job_id = UUID(response.json()["job"]["job_id"])
        self.store.sources[upload_key(client, job_id)] = data if upload is None else upload
        return job_id

    def process(
        self, job_id: UUID, client: str = ALPHA, receive_count: int = 1, version: str = "v1"
    ) -> Outcome:
        return self.processor.process(
            client, job_id, version_id=version, receive_count=receive_count
        )

    def job(self, job_id: UUID, client: str = ALPHA) -> Job:
        return self.repository.jobs[client, job_id]


RESOURCES: dict[str, Any] = {
    "environment": Environment.AWS,
    "jobs_table": "jobs",
    "documents_bucket": "documents",
    "results_bucket": "results",
    "processing_queue": "processing",
    "dead_letter_queue": "dead-letters",
}


def api_key(client: str, key: str, **options: Any) -> ApiKey:
    return ApiKey(client_id=client, sha256=sha256(key.encode()).hexdigest(), **options)


def make_settings(**overrides: Any) -> Settings:
    keys = [api_key(client, key) for client, key in KEYS.items()]
    return Settings(**(RESOURCES | {"api_keys": keys} | overrides))


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    import os  # noqa: PLC0415

    for name in [n for n in os.environ if n.startswith("KF_")]:
        monkeypatch.delenv(name)
    # Unit tests must never look for, or use, real AWS credentials.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")


@pytest.fixture
def make_system() -> Callable[..., System]:
    return lambda **overrides: System(make_settings(**overrides))


@pytest.fixture
def system(make_system: Callable[..., System]) -> System:
    return make_system()
