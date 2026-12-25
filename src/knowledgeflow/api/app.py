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
from starlette.exceptions import HTTPException

from knowledgeflow import __version__, observability
from knowledgeflow.adapters.clients import is_temporary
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
from knowledgeflow.api.security import ApiKeyAuthenticator, Principal
from knowledgeflow.bootstrap import (
    build_queue,
    build_rate_limiter,
    build_repository,
    build_store,
)
from knowledgeflow.config import Environment, Scope, Settings, get_settings
from knowledgeflow.domain.errors import RateLimitedError, ServiceError
from knowledgeflow.domain.models import utc_now
from knowledgeflow.observability import configure_logging, log_metrics
from knowledgeflow.ports import JobRepository, ObjectStore, ProcessingQueue, RateLimiter
from knowledgeflow.processing.result import SCHEMA_VERSION
from knowledgeflow.services.jobs import JobService, NewJob

logger = logging.getLogger(__name__)

_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_PROBLEMS: dict[int | str, dict[str, Any]] = {
    status: {"model": Problem} for status in (401, 403, 404, 409, 422, 429, 503)
}
_MAX_REQUEST_BYTES = 16 * 1024  # Requests are small JSON documents. Files go to S3.
_MINUTE, _DAY = 60, 24 * 3600
_api_key = APIKeyHeader(name="X-API-Key", auto_error=False)


def create_app(
    settings: Settings,
    repository: JobRepository,
    store: ObjectStore,
    queue: ProcessingQueue,
    rate_limiter: RateLimiter,
) -> FastAPI:
    service = JobService(repository, store, queue, settings)
    authenticator = ApiKeyAuthenticator(settings.api_keys)
    local = settings.environment is Environment.LOCAL
    app = FastAPI(
        title="KnowledgeFlow API",
        version=__version__,
        openapi_url="/openapi.json" if local else None,  # Also switches the /docs page off.
    )

    def enforce_limit(client_id: str, name: str, maximum: int, window: int) -> None:
        allowance = rate_limiter.hit(
            client_id, name, limit=maximum, window_seconds=window, now=utc_now()
        )
        if not allowance.allowed:
            raise RateLimitedError(
                f"The limit of {maximum} {name} per {'minute' if window == _MINUTE else 'day'} "
                "is reached.",
                retry_after=allowance.retry_after,
            )

    def authorised(scope: Scope) -> Callable[..., str]:
        """Authenticate, apply the rate limit and check the scope, in that order."""

        def client(api_key: Annotated[str | None, Depends(_api_key)]) -> str:
            principal: Principal = authenticator.authenticate(api_key, utc_now())
            enforce_limit(principal.client_id, "requests", settings.requests_per_minute, _MINUTE)
            principal.require(scope)
            return principal.client_id

        return client

    Reader = Annotated[str, Depends(authorised(Scope.READ))]
    Writer = Annotated[str, Depends(authorised(Scope.WRITE))]
    Deleter = Annotated[str, Depends(authorised(Scope.DELETE))]

    _add_request_handling(app)
    _add_health_routes(app, repository, store, queue)

    @app.post("/v1/jobs", status_code=201, tags=["jobs"], responses=_PROBLEMS)
    def create_job(
        body: CreateJobRequest,
        client_id: Writer,
        response: Response,
        idempotency_key: Annotated[str | None, Header(min_length=8, max_length=255)] = None,
    ) -> CreateJobResponse:
        """Create a processing job and get a short-lived, restricted upload form."""
        enforce_limit(client_id, "documents", settings.documents_per_day, _DAY)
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
        client_id: Reader,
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
    def get_job(job_id: UUID, client_id: Reader) -> JobResponse:
        """Get the status of a job."""
        return JobResponse.from_job(service.get(client_id, job_id))

    @app.post("/v1/jobs/{job_id}/upload-url", tags=["jobs"], responses=_PROBLEMS)
    def renew_upload_url(job_id: UUID, client_id: Writer) -> UploadResponse:
        """Get a new upload form for a job that is still waiting for its document."""
        return UploadResponse.from_grant(service.renew_upload(client_id, job_id))

    @app.get("/v1/jobs/{job_id}/result", tags=["jobs"], responses=_PROBLEMS)
    def get_result(job_id: UUID, client_id: Reader) -> ResultResponse:
        """Get a short-lived download URL for the result document."""
        link = service.result_link(client_id, job_id)
        return ResultResponse(
            schema_version=SCHEMA_VERSION, download_url=link.url, expires_at=link.expires_at
        )

    @app.post("/v1/jobs/{job_id}/retry", status_code=202, tags=["jobs"], responses=_PROBLEMS)
    def retry_job(job_id: UUID, client_id: Writer) -> JobResponse:
        """Queue a failed or abandoned job again."""
        return JobResponse.from_job(service.retry(client_id, job_id))

    @app.delete("/v1/jobs/{job_id}", status_code=204, tags=["jobs"], responses=_PROBLEMS)
    def delete_job(job_id: UUID, client_id: Deleter) -> None:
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
            response = _reject_body(request) or await call_next(request)
        except Exception as exc:
            if is_temporary(exc):
                logger.exception("dependency_unavailable")
                response = _problem(503, "TEMPORARILY_UNAVAILABLE", "Please try again shortly.")
                response.headers["Retry-After"] = "5"
            else:
                logger.exception("unhandled_error")
                response = _problem(500, "INTERNAL_ERROR", "An unexpected error occurred.")
        response.headers["X-Correlation-ID"] = identifier
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"  # Responses carry presigned links.
        route = request.scope.get("route")
        log_metrics(
            logger,
            "http_request",
            service="api",
            metrics={
                "Requests": 1,
                "RequestMs": round((time.perf_counter() - started) * 1000, 1),
                "ClientErrors": int(400 <= response.status_code < 500),  # noqa: PLR2004
                "ServerErrors": int(response.status_code >= 500),  # noqa: PLR2004
                "RateLimited": int(response.status_code == HTTPStatus.TOO_MANY_REQUESTS),
            },
            method=request.method,
            route=getattr(route, "path", "unmatched"),
            status=response.status_code,
        )
        return response

    @app.exception_handler(ServiceError)
    async def on_service_error(_: Request, exc: ServiceError) -> JSONResponse:
        response = _problem(exc.status, exc.code, exc.message)
        if isinstance(exc, RateLimitedError):
            response.headers["Retry-After"] = str(exc.retry_after)
        return response

    @app.exception_handler(HTTPException)
    async def on_http_error(_: Request, exc: HTTPException) -> JSONResponse:
        # Unknown paths and methods, raised by the framework itself.
        code = HTTPStatus(exc.status_code).name
        response = _problem(exc.status_code, code, "The request could not be routed.")
        response.headers.update(exc.headers or {})  # For example "Allow" with a 405.
        return response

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


def _reject_body(request: Request) -> JSONResponse | None:
    if "transfer-encoding" in request.headers:
        return _problem(411, "LENGTH_REQUIRED", "Send a Content-Length header.")
    length = request.headers.get("content-length", "0")
    if not length.isdecimal() or int(length) > _MAX_REQUEST_BYTES:
        return _problem(413, "REQUEST_TOO_LARGE", "The request body is too large.")
    return None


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
        settings,
        build_repository(settings),
        build_store(settings),
        build_queue(settings),
        build_rate_limiter(settings),
    )
