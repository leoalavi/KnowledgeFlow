import json
import logging
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID, uuid7

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from pydantic import ValidationError

from knowledgeflow.config import Environment, Settings
from knowledgeflow.domain.errors import FailureCode
from knowledgeflow.domain.models import ALLOWED_TRANSITIONS, JobFailure, JobStatus, utc_now
from knowledgeflow.observability import JsonFormatter
from tests.unit.conftest import ALPHA, BETA, System, make_settings

BODY = {"filename": "a.txt", "content_type": "text/plain", "size_bytes": 4}


def fail_job(system: System, job_id: UUID, *, retryable: bool) -> None:
    failure = JobFailure(code=FailureCode.PROCESSING_ERROR, message="x", retryable=retryable)
    job = system.job(job_id)
    system.repository.jobs[ALPHA, job_id] = job.model_copy(
        update={"status": JobStatus.FAILED, "failure": failure}
    )


class TestAuthentication:
    @pytest.mark.parametrize("headers", [{}, {"X-API-Key": ""}, {"X-API-Key": "wrong"}])
    def test_requires_a_valid_key(self, system: System, headers: dict[str, str]) -> None:
        response = system.api.get("/v1/jobs", headers=headers)
        assert response.status_code == 401
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["code"] == "UNAUTHENTICATED"

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", ""),
            ("GET", "/result"),
            ("POST", "/upload-url"),
            ("POST", "/retry"),
            ("DELETE", ""),
        ],
    )
    def test_other_clients_jobs_look_missing(self, system: System, method: str, path: str) -> None:
        job_id = system.submit(b"text")
        system.process(job_id)
        before = system.job(job_id)
        response = system.api.request(
            method, f"/v1/jobs/{job_id}{path}", headers=system.headers(BETA)
        )
        assert response.status_code == 404
        assert system.job(job_id) == before
        assert system.store.results

    def test_listing_is_limited_to_the_client(self, system: System) -> None:
        system.submit(b"text")
        response = system.api.get("/v1/jobs", headers=system.headers(BETA))
        assert response.json()["items"] == []


class TestCreate:
    def test_returns_job_and_upload_form(self, system: System) -> None:
        response = system.api.post("/v1/jobs", headers=system.headers(), json=BODY)
        assert response.status_code == 201
        body = response.json()
        assert body["job"]["status"] == "PENDING_UPLOAD"
        assert body["job"]["job_id"] in body["upload"]["fields"]["key"]
        assert "a.txt" not in body["upload"]["fields"]["key"]
        assert "lease_token" not in body["job"]

    @pytest.mark.parametrize(
        "change",
        [
            {"content_type": "application/zip"},
            {"size_bytes": 0},
            {"size_bytes": 25 * 1024 * 1024 + 1},
            {"filename": "../etc/passwd"},
            {"filename": ""},
            {"chunking": {"max_chars": 10}},
            {"chunking": {"max_chars": 200, "overlap_chars": 150}},
            {"unknown": 1},
        ],
    )
    def test_rejects_invalid_requests(self, system: System, change: dict[str, object]) -> None:
        response = system.api.post("/v1/jobs", headers=system.headers(), json=BODY | change)
        assert response.status_code == 422
        assert response.json()["code"] == "INVALID_REQUEST"
        assert system.repository.jobs == {}

    def test_idempotency_key_returns_the_same_job(self, system: System) -> None:
        headers = system.headers(**{"Idempotency-Key": "submission-1"})
        first = system.api.post("/v1/jobs", headers=headers, json=BODY)
        second = system.api.post("/v1/jobs", headers=headers, json=BODY)
        assert (first.status_code, second.status_code) == (201, 200)
        assert first.json()["job"] == second.json()["job"]
        assert second.json()["upload"] is not None
        assert len(system.repository.jobs) == 1

    def test_idempotency_key_cannot_be_reused_for_another_request(self, system: System) -> None:
        headers = system.headers(**{"Idempotency-Key": "submission-1"})
        system.api.post("/v1/jobs", headers=headers, json=BODY)
        other = system.api.post("/v1/jobs", headers=headers, json=BODY | {"size_bytes": 5})
        assert other.status_code == 409
        assert other.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    def test_idempotency_keys_are_separate_per_client(self, system: System) -> None:
        key = {"Idempotency-Key": "submission-1"}
        first = system.api.post("/v1/jobs", headers=system.headers(ALPHA, **key), json=BODY)
        second = system.api.post("/v1/jobs", headers=system.headers(BETA, **key), json=BODY)
        assert first.json()["job"]["job_id"] != second.json()["job"]["job_id"]


class TestLifecycle:
    def test_pages_through_jobs_newest_first(self, system: System) -> None:
        created = [str(system.submit(b"text")) for _ in range(5)]
        seen: list[str] = []
        cursor = None
        while True:
            params = {"limit": "2"} | ({"cursor": cursor} if cursor else {})
            page = system.api.get("/v1/jobs", headers=system.headers(), params=params).json()
            seen += [item["job_id"] for item in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert seen == created[::-1]

    def test_result_is_available_only_after_completion(self, system: System) -> None:
        job_id = system.submit(b"text")
        url = f"/v1/jobs/{job_id}/result"
        assert system.api.get(url, headers=system.headers()).status_code == 409
        system.process(job_id)
        response = system.api.get(url, headers=system.headers())
        assert response.status_code == 200
        assert response.json()["schema_version"] == "1.0"

    def test_upload_url_is_refused_after_processing(self, system: System) -> None:
        job_id = system.submit(b"text")
        url = f"/v1/jobs/{job_id}/upload-url"
        assert system.api.post(url, headers=system.headers()).status_code == 200
        system.process(job_id)
        assert system.api.post(url, headers=system.headers()).status_code == 409

    def test_retry_of_a_failed_job(self, system: System) -> None:
        job_id = system.submit(b"text")
        fail_job(system, job_id, retryable=True)
        response = system.api.post(f"/v1/jobs/{job_id}/retry", headers=system.headers())
        assert response.status_code == 202
        assert response.json()["status"] == "QUEUED"
        assert [sent[1] for sent in system.queue.sent] == [job_id]
        system.process(job_id)
        assert system.job(job_id).status is JobStatus.COMPLETED

    def test_retry_is_refused_when_pointless(self, system: System) -> None:
        job_id = system.submit(b"text")
        url = f"/v1/jobs/{job_id}/retry"
        assert system.api.post(url, headers=system.headers()).status_code == 409
        fail_job(system, job_id, retryable=False)
        assert system.api.post(url, headers=system.headers()).status_code == 409
        assert system.queue.sent == []

    def test_job_can_be_recovered_when_the_retry_message_was_never_sent(
        self, system: System
    ) -> None:
        job_id = system.submit(b"text")
        fail_job(system, job_id, retryable=True)
        url = f"/v1/jobs/{job_id}/retry"
        system.queue.unavailable = True
        assert system.api.post(url, headers=system.headers()).status_code == 500
        system.queue.unavailable = False
        assert system.api.post(url, headers=system.headers()).status_code == 409
        job = system.job(job_id)
        system.repository.jobs[ALPHA, job_id] = job.model_copy(
            update={"updated_at": utc_now() - timedelta(hours=1)}
        )
        assert system.api.post(url, headers=system.headers()).status_code == 202

    def test_delete_removes_everything_and_can_be_repeated(self, system: System) -> None:
        job_id = system.submit(b"text")
        system.process(job_id)
        for _ in range(2):
            response = system.api.delete(f"/v1/jobs/{job_id}", headers=system.headers())
            assert response.status_code == 204
        assert (system.store.sources, system.store.results) == ({}, {})
        job = system.api.get(f"/v1/jobs/{job_id}", headers=system.headers()).json()
        assert (job["status"], job["filename"]) == ("DELETED", None)

    def test_deleting_an_unknown_job_is_not_found(self, system: System) -> None:
        response = system.api.delete(f"/v1/jobs/{uuid7()}", headers=system.headers())
        assert response.status_code == 404


class TestOperations:
    def test_readiness_reports_the_failing_dependency(self, system: System) -> None:
        assert system.api.get("/health/ready").status_code == 200
        system.queue.unavailable = True
        response = system.api.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["checks"] == {
            "database": "ok",
            "storage": "ok",
            "queue": "unavailable",
        }

    def test_correlation_id_is_kept_with_the_job(self, system: System) -> None:
        headers = system.headers(**{"X-Correlation-ID": "request-12345"})
        response = system.api.post("/v1/jobs", headers=headers, json=BODY)
        assert response.headers["X-Correlation-ID"] == "request-12345"
        assert response.json()["job"]["correlation_id"] == "request-12345"

    def test_unsafe_correlation_id_is_replaced(self, system: System) -> None:
        response = system.api.get("/health/live", headers={"X-Correlation-ID": "a b<script>"})
        UUID(response.headers["X-Correlation-ID"])

    def test_unexpected_errors_reveal_nothing(self, system: System) -> None:
        system.repository.unavailable = True
        response = system.api.get(f"/v1/jobs/{uuid7()}", headers=system.headers())
        assert response.status_code == 500
        assert "database" not in response.text

    @pytest.mark.parametrize(
        "error",
        [
            EndpointConnectionError(endpoint_url="http://db"),
            ClientError({"Error": {"Code": "ThrottlingException"}}, "Query"),
            ClientError(
                {
                    "Error": {"Code": "TransactionCanceledException"},
                    "CancellationReasons": [{"Code": "TransactionConflict"}, {"Code": "None"}],
                },  # type: ignore[typeddict-unknown-key]
                "TransactWriteItems",
            ),
            ClientError(
                {"Error": {"Code": "X"}, "ResponseMetadata": {"HTTPStatusCode": 500}},  # type: ignore[typeddict-item]
                "Query",
            ),
        ],
    )
    def test_an_outage_tells_the_client_to_try_again(
        self, system: System, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        def fail(*_: object, **__: object) -> None:
            raise error

        monkeypatch.setattr(system.repository, "list_jobs", fail)
        response = system.api.get("/v1/jobs", headers=system.headers())
        assert (response.status_code, response.json()["code"]) == (503, "TEMPORARILY_UNAVAILABLE")
        assert response.headers["Retry-After"] == "5"

    def test_logs_contain_no_document_content_or_filenames(
        self, make_system: Callable[..., System], caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG, logger="knowledgeflow")
        system = make_system()
        job_id = system.submit(b"confidential body", filename="private-name.txt")
        system.process(job_id)
        broken = system.submit(b"%PDF-1.7 confidential", "application/pdf")
        system.process(broken)
        output = "\n".join(JsonFormatter().format(record) for record in caplog.records)
        assert "job_completed" in output
        assert "job_failed" in output
        for secret in ("confidential", "private-name", "alpha-test-key", "storage.test"):
            assert secret not in output

    def test_log_records_are_json_without_exception_text(self) -> None:
        try:
            raise ValueError("quoted document text")
        except ValueError as exc:
            info = (type(exc), exc, exc.__traceback__)
        record = logging.LogRecord("t", logging.ERROR, "f", 1, "failed", None, info)
        entry = json.loads(JsonFormatter().format(record))
        assert entry["exception_type"] == "ValueError"
        assert "quoted" not in json.dumps(entry)


class TestSettings:
    def test_local_environment_requires_emulator_endpoints(self) -> None:
        with pytest.raises(ValidationError, match="never reach a real AWS account"):
            Settings(environment=Environment.LOCAL)

    def test_aws_environment_refuses_endpoint_overrides(self) -> None:
        with pytest.raises(ValidationError, match="only permitted in the local"):
            make_settings(s3_endpoint_url="http://evil.test")

    def test_lease_must_outlive_the_processing_deadline(self) -> None:
        with pytest.raises(ValidationError, match="timeout < lease"):
            make_settings(lease_seconds=60)


def test_terminal_states_cannot_return_to_processing() -> None:
    for status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.DELETED):
        assert JobStatus.PROCESSING not in ALLOWED_TRANSITIONS[status]
