"""Parsing of queue messages: S3 event notifications and explicit retry requests."""

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote_plus
from uuid import UUID

from knowledgeflow.domain.keys import parse_upload_key


class InvalidMessageError(Exception):
    """The message can never be processed. It should end up in the dead-letter queue."""


@dataclass(frozen=True)
class ProcessingRequest:
    client_id: str
    job_id: UUID
    version_id: str | None = None


def parse_message(body: str) -> list[ProcessingRequest]:
    try:
        payload = json.loads(body)
        if payload.get("Event") == "s3:TestEvent":
            return []  # Sent once by S3 when the notification is configured.
        if payload.get("type") == "job.retry":
            return [ProcessingRequest(payload["client_id"], UUID(payload["job_id"]))]
        return [_parse_record(record) for record in payload["Records"]]
    except InvalidMessageError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise InvalidMessageError(f"Unrecognised message ({type(exc).__name__})") from None


def _parse_record(record: dict[str, Any]) -> ProcessingRequest:
    if not record["eventName"].startswith("ObjectCreated:"):
        raise InvalidMessageError("Unexpected S3 event type")
    s3_object = record["s3"]["object"]
    parsed = parse_upload_key(unquote_plus(s3_object["key"]))  # S3 URL-encodes keys in events.
    if parsed is None:
        raise InvalidMessageError("Object key does not follow the upload layout")
    client_id, job_id = parsed
    return ProcessingRequest(client_id, job_id, s3_object.get("versionId"))
