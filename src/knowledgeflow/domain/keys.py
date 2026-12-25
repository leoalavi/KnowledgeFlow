"""Object key layout. Keys contain identifiers only, never client-supplied names."""

import re
from uuid import UUID

_UPLOAD_KEY = re.compile(
    r"^uploads/(?P<client>[a-z0-9][a-z0-9-]{1,62})/"
    r"(?P<job>[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/source$"
)


def upload_key(client_id: str, job_id: UUID) -> str:
    return f"uploads/{client_id}/{job_id}/source"


def parse_upload_key(key: str) -> tuple[str, UUID] | None:
    match = _UPLOAD_KEY.match(key)
    return (match["client"], UUID(match["job"])) if match else None


def result_prefix(client_id: str, job_id: UUID) -> str:
    return f"results/{client_id}/{job_id}/"


def result_key(client_id: str, job_id: UUID, attempt: int) -> str:
    """Scoped by attempt, so a worker that lost its lease cannot overwrite a newer result."""
    return f"{result_prefix(client_id, job_id)}{attempt:04d}/result.json"
