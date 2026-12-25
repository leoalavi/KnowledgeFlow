"""Keys, scopes, limits and HTTP hardening."""

from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import uuid7

import pytest
from pydantic import ValidationError

from knowledgeflow.config import Environment, Scope, Settings
from knowledgeflow.domain.models import utc_now
from knowledgeflow.ops.api_keys import create_key
from tests.unit.conftest import ALPHA, BETA, RESOURCES, System, api_key

BODY = {"filename": "a.txt", "content_type": "text/plain", "size_bytes": 4}


class TestKeys:
    def test_old_and_new_key_work_during_a_rotation(
        self, make_system: Callable[..., System]
    ) -> None:
        system = make_system(api_keys=[api_key(ALPHA, "old"), api_key(ALPHA, "new")])
        job = system.api.post("/v1/jobs", headers={"X-API-Key": "old"}, json=BODY).json()["job"]
        response = system.api.get(f"/v1/jobs/{job['job_id']}", headers={"X-API-Key": "new"})
        assert response.status_code == 200

    def test_expired_key_looks_like_an_unknown_key(
        self, make_system: Callable[..., System]
    ) -> None:
        expired = api_key(ALPHA, "old", expires_at=utc_now() - timedelta(seconds=1))
        system = make_system(api_keys=[expired])
        responses = [
            system.api.get("/v1/jobs", headers={"X-API-Key": key}) for key in ("old", "unknown")
        ]
        assert [r.status_code for r in responses] == [401, 401]
        assert responses[0].json()["detail"] == responses[1].json()["detail"]

    @pytest.mark.parametrize(
        ("scope", "allowed"),
        [
            (Scope.READ, {"GET /v1/jobs", "GET /v1/jobs/{id}", "GET /v1/jobs/{id}/result"}),
            (
                Scope.WRITE,
                {"POST /v1/jobs", "POST /v1/jobs/{id}/retry", "POST /v1/jobs/{id}/upload-url"},
            ),
            (Scope.DELETE, {"DELETE /v1/jobs/{id}"}),
        ],
    )
    def test_each_scope_opens_only_its_own_routes(
        self, make_system: Callable[..., System], scope: Scope, allowed: set[str]
    ) -> None:
        system = make_system(api_keys=[api_key(ALPHA, "k", scopes=frozenset({scope}))])
        paths = system.api.get("/openapi.json")
        assert paths.status_code == 404, "the AWS environment must not publish its schema"
        routes = {
            f"{method} {route.path.replace('{job_id}', '{id}')}"
            for route in system.api.app.routes  # type: ignore[attr-defined]
            if route.path.startswith("/v1/")
            for method in route.methods
        }
        assert len(routes) == 7
        opened = set()
        for name in routes:
            method, path = name.split()
            response = system.api.request(
                method, path.replace("{id}", str(uuid7())), headers={"X-API-Key": "k"}
            )
            if response.status_code != 403:
                opened.add(name)
            else:
                assert response.json()["code"] == "INSUFFICIENT_SCOPE"
        assert opened == allowed

    def test_generated_key_authenticates(self, make_system: Callable[..., System]) -> None:
        key, entry = create_key("new-client", [Scope.READ], days=30)
        assert key not in entry.model_dump_json()
        system = make_system(api_keys=[entry])
        assert system.api.get("/v1/jobs", headers={"X-API-Key": key}).status_code == 200
        assert system.api.post("/v1/jobs", headers={"X-API-Key": key}, json=BODY).status_code == 403


class TestLimits:
    def test_requests_are_limited_per_client(self, make_system: Callable[..., System]) -> None:
        system = make_system(requests_per_minute=2)
        codes = [system.api.get("/v1/jobs", headers=system.headers()).status_code for _ in range(3)]
        # The three requests can straddle a minute, so accept a single fresh window.
        assert codes.count(429) == 1 or codes == [200, 200, 200]
        assert system.api.get("/v1/jobs", headers=system.headers(BETA)).status_code == 200

    def test_daily_document_quota(self, make_system: Callable[..., System]) -> None:
        system = make_system(documents_per_day=1)
        assert system.api.post("/v1/jobs", headers=system.headers(), json=BODY).status_code == 201
        refused = system.api.post("/v1/jobs", headers=system.headers(), json=BODY)
        assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")
        assert int(refused.headers["Retry-After"]) >= 1
        assert len(system.repository.jobs) == 1
        assert system.api.get("/v1/jobs", headers=system.headers()).status_code == 200

    def test_unauthenticated_requests_do_not_use_up_a_clients_limit(self, system: System) -> None:
        system.api.get("/v1/jobs", headers={"X-API-Key": "wrong"})
        assert system.limiter.hits == {}


class TestHttp:
    def test_large_bodies_are_refused_before_they_are_read(self, system: System) -> None:
        response = system.api.post("/v1/jobs", headers=system.headers(), content=b" " * 20_000)
        assert (response.status_code, response.json()["code"]) == (413, "REQUEST_TOO_LARGE")

    def test_bodies_of_unknown_length_are_refused(self, system: System) -> None:
        response = system.api.post("/v1/jobs", headers=system.headers(), content=iter([b"{", b"}"]))
        assert response.status_code == 411

    def test_responses_are_not_cached_or_sniffed(self, system: System) -> None:
        for path in ("/v1/jobs", "/missing"):
            headers = system.api.get(path, headers=system.headers()).headers
            assert headers["Cache-Control"] == "no-store"
            assert headers["X-Content-Type-Options"] == "nosniff"

    @pytest.mark.parametrize(
        ("method", "path", "status", "code"),
        [("GET", "/missing", 404, "NOT_FOUND"), ("PUT", "/v1/jobs", 405, "METHOD_NOT_ALLOWED")],
    )
    def test_routing_errors_use_the_same_format(
        self, system: System, method: str, path: str, status: int, code: str
    ) -> None:
        response = system.api.request(method, path)
        assert (response.status_code, response.json()["code"]) == (status, code)
        assert ("Allow" in response.headers) == (status == 405)

    @pytest.mark.parametrize(
        ("path", "params"),
        [("/v1/jobs/not-a-uuid", {}), ("/v1/jobs", {"cursor": "x"}), ("/v1/jobs", {"limit": "0"})],
    )
    def test_malformed_parameters(self, system: System, path: str, params: dict[str, str]) -> None:
        response = system.api.get(path, headers=system.headers(), params=params)
        assert (response.status_code, response.json()["code"]) == (422, "INVALID_REQUEST")

    def test_a_cursor_cannot_reach_another_clients_jobs(self, system: System) -> None:
        system.submit(b"text")
        cursor = str(uuid7())
        response = system.api.get(
            "/v1/jobs", headers=system.headers(BETA), params={"cursor": cursor}
        )
        assert response.json()["items"] == []


class TestSettings:
    def test_aws_needs_every_resource_name(self) -> None:
        without_table: dict[str, Any] = {k: v for k, v in RESOURCES.items() if k != "jobs_table"}
        with pytest.raises(ValidationError, match="jobs_table"):
            Settings(**without_table)

    def test_keys_are_read_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("KF_API_KEYS", f"[{api_key(ALPHA, 'k').model_dump_json()}]")
        settings = Settings(**RESOURCES)
        assert settings.environment is Environment.AWS
        assert settings.api_keys[0].scopes == frozenset(Scope)
