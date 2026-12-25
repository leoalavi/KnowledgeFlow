"""FastAPI application factory."""

import logging
import re
import time
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from knowledgeflow import __version__, observability
from knowledgeflow.api.schemas import (
    CreateJobRequest,
    CreateJobResponse,
    HealthResponse,
    JobListResponse,
    JobResponse,
    Problem,
    ResultResponse,
    UploadResponse,
)
from knowledgeflow.api.security import ApiKeyAuthenticator
from knowledgeflow.bootstrap import build_queue, build_repository, build_store
from knowledgeflow.config import Settings, get_settings
from knowledgeflow.domain.errors import ServiceError
from knowledgeflow.observability import configure_logging, log_event
from knowledgeflow.ports import JobRepository, ObjectStore, ProcessingQueue
from knowledgeflow.processing.result import SCHEMA_VERSION
from knowledgeflow.services.jobs import JobService, NewJob

logger = logging.getLogger(__name__)

_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_PROBLEMS: dict[int | str, dict[str, Any]] = {
    status: {"model": Problem} for status in (401, 404, 409, 422)
}
_api_key = APIKeyHeader(name="X-API-Key", auto_error=False)


def create_app(
    settings: Settings,
    repository: JobRepository,
    store: ObjectStore,
    queue: ProcessingQueue,
) -> FastAPI:
    service = JobService(repository, store, queue, settings)
    authenticator = ApiKeyAuthenticator(settings.api_key_hashes)
    app = FastAPI(title="KnowledgeFlow API", version=__version__)

    def current_client(api_key: Annotated[str | None, Depends(_api_key)]) -> str:
        return authenticator.authenticate(api_key)

    Client = Annotated[str, Depends(current_client)]

    _add_request_handling(app)
    _add_health_routes(app, repository, store, queue)

    @app.post("/v1/jobs", status_code=201, tags=["jobs"], responses=_PROBLEMS)
    def create_job(
        body: CreateJobRequest,
        client_id: Client,
        response: Response,
        idempotency_key: Annotated[str | None, Header(min_length=8, max_length=255)] = None,
    ) -> CreateJobResponse:
        """Create a processing job and get a short-lived, restricted upload form."""
        created = service.create(
            client_id,
            NewJob(body.filename, body.content_type, body.size_bytes, body.chunking),
            idempotency_key=idempotency_key,
            correlation_id=observability.correlation_id.get() or str(uuid4()),
        )
        if created.replayed:
            response.status_code = 200
        return CreateJobResponse(
            job=JobResponse.from_job(created.job),
            upload=UploadResponse.from_grant(created.upload) if created.upload else None,
        )

    @app.get("/v1/jobs", tags=["jobs"], responses=_PROBLEMS)
    def list_jobs(
        client_id: Client,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[UUID | None, Query(description="next_cursor of the last page")] = None,
    ) -> JobListResponse:
        """List the client's jobs, newest first."""
        page = service.list_jobs(client_id, limit=limit, after=cursor)
        return JobListResponse(
            items=[JobResponse.from_job(job) for job in page.jobs],
            next_cursor=str(page.next_job_id) if page.next_job_id else None,
        )

    @app.get("/v1/jobs/{job_id}", tags=["jobs"], responses=_PROBLEMS)
    def get_job(job_id: UUID, client_id: Client) -> JobResponse:
        """Get the status of a job."""
        return JobResponse.from_job(service.get(client_id, job_id))

    @app.post("/v1/jobs/{job_id}/upload-url", tags=["jobs"], responses=_PROBLEMS)
    def renew_upload_url(job_id: UUID, client_id: Client) -> UploadResponse:
        """Get a new upload form for a job that is still waiting for its document."""
        return UploadResponse.from_grant(service.renew_upload(client_id, job_id))

    @app.get("/v1/jobs/{job_id}/result", tags=["jobs"], responses=_PROBLEMS)
    def get_result(job_id: UUID, client_id: Client) -> ResultResponse:
        """Get a short-lived download URL for the result document."""
        link = service.result_link(client_id, job_id)
        return ResultResponse(
            schema_version=SCHEMA_VERSION, download_url=link.url, expires_at=link.expires_at
        )

    @app.post("/v1/jobs/{job_id}/retry", status_code=202, tags=["jobs"], responses=_PROBLEMS)
    def retry_job(job_id: UUID, client_id: Client) -> JobResponse:
        """Queue a failed or abandoned job again."""
        return JobResponse.from_job(service.retry(client_id, job_id))

    @app.delete("/v1/jobs/{job_id}", status_code=204, tags=["jobs"], responses=_PROBLEMS)
    def delete_job(job_id: UUID, client_id: Client) -> None:
        """Permanently delete the document and its results. Safe to repeat."""
        service.delete(client_id, job_id)

    return app


def _add_request_handling(app: FastAPI) -> None:
    @app.middleware("http")
    async def correlate(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Client-supplied values reach the logs, so anything unexpected is replaced.
        supplied = request.headers.get("X-Correlation-ID", "")
        identifier = supplied if _CORRELATION_ID.match(supplied) else str(uuid4())
        observability.correlation_id.set(identifier)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("unhandled_error")
            response = _problem(500, "INTERNAL_ERROR", "An unexpected error occurred.")
        response.headers["X-Correlation-ID"] = identifier
        route = request.scope.get("route")
        log_event(
            logger,
            "http_request",
            method=request.method,
            route=getattr(route, "path", "unmatched"),
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response

    @app.exception_handler(ServiceError)
    async def on_service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return _problem(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def on_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Name the fields and rules, but do not echo the submitted values.
        detail = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        return _problem(422, "INVALID_REQUEST", detail)


def _add_health_routes(
    app: FastAPI, repository: JobRepository, store: ObjectStore, queue: ProcessingQueue
) -> None:
    @app.get("/health/live", tags=["health"])
    def live() -> HealthResponse:
        """The process is running."""
        return HealthResponse(status="ok")

    @app.get("/health/ready", tags=["health"], responses={503: {"model": HealthResponse}})
    def ready(response: Response) -> HealthResponse:
        """The database, the object store and the queue are reachable."""
        checks: dict[str, Literal["ok", "unavailable"]] = {}
        for name, dependency in (("database", repository), ("storage", store), ("queue", queue)):
            try:
                dependency.check()
                checks[name] = "ok"
            except Exception:
                logger.exception("readiness_check_failed", extra={"context": {"check": name}})
                checks[name] = "unavailable"
        healthy = all(state == "ok" for state in checks.values())
        response.status_code = 200 if healthy else 503
        return HealthResponse(status="ok" if healthy else "unavailable", checks=checks)


def _problem(status: int, code: str, detail: str) -> JSONResponse:
    problem = Problem(
        title=HTTPStatus(status).phrase,
        status=status,
        detail=detail,
        code=code,
        correlation_id=observability.correlation_id.get(),
    )
    return JSONResponse(
        problem.model_dump(), status_code=status, media_type="application/problem+json"
    )


def app_from_environment() -> FastAPI:
    """Factory for ``uvicorn --factory``."""
    settings = get_settings()
    configure_logging(settings.log_level)
    return create_app(
        settings, build_repository(settings), build_store(settings), build_queue(settings)
    )
