"""Single-table DynamoDB persistence.

    PK               SK                 Purpose
    CLIENT#<id>      JOB#<uuid7>        Job. UUIDv7 sorts by time, so newest-first needs no index.
    CLIENT#<id>      IDEMPOTENCY#<sha>  Maps an Idempotency-Key to its job. Expires through TTL.
    CLIENT#<id>      RATE#<name>#<start>  Request counter for one time window. Expires through TTL.

The partition key comes from the authenticated client, so another client's job cannot be
addressed at all, even with a known job identifier.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, Any
from uuid import UUID

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from knowledgeflow.config import Settings
from knowledgeflow.domain.models import Job, JobFailure, JobStatus, format_timestamp, sources_of
from knowledgeflow.ports import Allowance, IdempotencyRecord, JobPage

if TYPE_CHECKING:
    from mypy_boto3_dynamodb import DynamoDBClient

_serialise = TypeSerializer().serialize
_deserialise = TypeDeserializer().deserialize


def _pk(client_id: str) -> str:
    return f"CLIENT#{client_id}"


def _job_sk(job_id: UUID) -> str:
    return f"JOB#{job_id}"


def _marshal(values: dict[str, Any]) -> dict[str, Any]:
    return {name: _serialise(value) for name, value in values.items()}


def _to_job(item: dict[str, Any]) -> Job:
    return Job.model_validate({name: _deserialise(value) for name, value in item.items()})


class DynamoRateLimiter:
    """Fixed-window counters, shared by every API instance.

    A client can briefly reach twice the limit around the boundary of two windows. That is
    acceptable for protecting capacity, and it costs a single write per request.
    """

    def __init__(self, client: DynamoDBClient, settings: Settings) -> None:
        self._client = client
        self._table = settings.jobs_table

    def hit(
        self, client_id: str, name: str, *, limit: int, window_seconds: int, now: datetime
    ) -> Allowance:
        seconds = int(now.timestamp())
        start = seconds - seconds % window_seconds
        end = start + window_seconds
        try:
            self._client.update_item(
                TableName=self._table,
                Key=_marshal({"PK": _pk(client_id), "SK": f"RATE#{name}#{start}"}),
                UpdateExpression="SET entity = :entity, expires_at = :expires ADD hits :one",
                ConditionExpression="attribute_not_exists(hits) OR hits < :limit",
                ExpressionAttributeValues=_marshal(
                    {":entity": "rate", ":expires": end + 3600, ":one": 1, ":limit": limit}
                ),
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            return Allowance(allowed=False, retry_after=max(end - seconds, 1))
        return Allowance(allowed=True)


class DynamoJobRepository:
    def __init__(self, client: DynamoDBClient, settings: Settings) -> None:
        self._client = client
        self._table = settings.jobs_table
        self._idempotency_ttl = timedelta(seconds=settings.idempotency_ttl_seconds)
        self._pending_ttl = timedelta(seconds=settings.pending_upload_ttl_seconds)
        self._tombstone_ttl = timedelta(seconds=settings.tombstone_ttl_seconds)

    def create(
        self, job: Job, *, idempotency_key: str | None, request_hash: str
    ) -> IdempotencyRecord | None:
        item = {
            "PK": _pk(job.client_id),
            "SK": _job_sk(job.job_id),
            "entity": "job",
            "expires_at": int((job.created_at + self._pending_ttl).timestamp()),
            **job.model_dump(mode="json", exclude_none=True),
        }
        absent = "attribute_not_exists(PK)"
        if idempotency_key is None:
            self._client.put_item(
                TableName=self._table, Item=_marshal(item), ConditionExpression=absent
            )
            return None

        record_key = {
            "PK": _pk(job.client_id),
            "SK": f"IDEMPOTENCY#{sha256(idempotency_key.encode()).hexdigest()}",
        }
        record = {
            **record_key,
            "entity": "idempotency",
            "job_id": str(job.job_id),
            "request_hash": request_hash,
            "expires_at": int((job.created_at + self._idempotency_ttl).timestamp()),
        }
        now = int(job.created_at.timestamp())
        try:
            # Both items or neither: a crash can never leave a key pointing at a missing job.
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table,
                            "Item": _marshal(record),
                            # TTL deletion is lazy, so expired records must be ignored explicitly.
                            "ConditionExpression": f"{absent} OR expires_at < :now",
                            "ExpressionAttributeValues": _marshal({":now": now}),
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table,
                            "Item": _marshal(item),
                            "ConditionExpression": absent,
                        }
                    },
                ]
            )
        except self._client.exceptions.TransactionCanceledException:
            existing = self._client.get_item(
                TableName=self._table, Key=_marshal(record_key), ConsistentRead=True
            ).get("Item")
            if existing is None:
                raise
            found = {name: _deserialise(value) for name, value in existing.items()}
            return IdempotencyRecord(UUID(found["job_id"]), found["request_hash"])
        return None

    def get(self, client_id: str, job_id: UUID) -> Job | None:
        item = self._client.get_item(
            TableName=self._table, Key=self._key(client_id, job_id), ConsistentRead=True
        ).get("Item")
        return _to_job(item) if item else None

    def list_jobs(self, client_id: str, *, limit: int, after: UUID | None) -> JobPage:
        query: dict[str, Any] = {}
        if after is not None:
            query["ExclusiveStartKey"] = self._key(client_id, after)
        response = self._client.query(
            TableName=self._table,
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=_marshal({":pk": _pk(client_id), ":prefix": "JOB#"}),
            ScanIndexForward=False,
            Limit=limit,
            **query,
        )
        jobs = [_to_job(item) for item in response["Items"]]
        return JobPage(jobs, jobs[-1].job_id if jobs and "LastEvaluatedKey" in response else None)

    def claim(
        self,
        client_id: str,
        job_id: UUID,
        *,
        lease_token: str,
        now: datetime,
        lease_expires_at: datetime,
        source_version_id: str | None,
    ) -> Job | None:
        # The version chosen by the first claim is kept, so re-uploading to the same key can
        # never change what a retry processes.
        version = ""
        values: dict[str, Any] = {
            ":processing": JobStatus.PROCESSING,
            ":token": lease_token,
            ":expires": format_timestamp(lease_expires_at),
            ":one": 1,
        }
        if source_version_id is not None:
            version = ", source_version_id = if_not_exists(source_version_id, :version)"
            values[":version"] = source_version_id
        idle = sources_of(JobStatus.PROCESSING) - {JobStatus.PROCESSING}
        return self._update(
            client_id,
            job_id,
            now=now,
            update="SET #status = :processing, lease_token = :token, lease_expires_at = :expires"
            f"{version}, updated_at = :now ADD attempt :one REMOVE expires_at, failure",
            condition=f"{self._status_in(idle, values)} "
            "OR (#status = :processing AND lease_expires_at < :now)",
            values=values,
        )

    def complete(
        self, job: Job, *, now: datetime, result_key: str, chunk_count: int, page_count: int | None
    ) -> bool:
        values: dict[str, Any] = {
            ":to": JobStatus.COMPLETED,
            ":key": result_key,
            ":chunks": chunk_count,
            ":pages": page_count,
        }
        return self._leave_processing(
            job, now, "result_key = :key, chunk_count = :chunks, page_count = :pages", values
        )

    def fail(self, job: Job, *, now: datetime, failure: JobFailure) -> bool:
        values = {":to": JobStatus.FAILED, ":failure": failure.model_dump(mode="json")}
        return self._leave_processing(job, now, "failure = :failure", values)

    def release(self, job: Job, *, now: datetime) -> bool:
        return self._leave_processing(job, now, "", {":to": JobStatus.QUEUED})

    def requeue(self, job: Job, *, now: datetime) -> Job | None:
        # Compare-and-set on what the caller saw, so of two concurrent retries only one wins.
        return self._update(
            job.client_id,
            job.job_id,
            now=now,
            update="SET #status = :to, updated_at = :now "
            "REMOVE failure, lease_token, lease_expires_at",
            condition="#status = :seen AND updated_at = :seen_at",
            values={
                ":to": JobStatus.QUEUED,
                ":seen": job.status,
                ":seen_at": format_timestamp(job.updated_at),
            },
        )

    def mark_deleted(self, client_id: str, job_id: UUID, *, now: datetime) -> bool:
        values: dict[str, Any] = {
            ":to": JobStatus.DELETED,
            ":ttl": int((now + self._tombstone_ttl).timestamp()),
        }
        updated = self._update(
            client_id,
            job_id,
            now=now,
            update="SET #status = :to, updated_at = :now, expires_at = :ttl "
            "REMOVE filename, lease_token, lease_expires_at, result_key, failure",
            condition=self._status_in(sources_of(JobStatus.DELETED), values),
            values=values,
        )
        return updated is not None

    def check(self) -> None:
        self._client.describe_table(TableName=self._table)

    def _leave_processing(
        self, job: Job, now: datetime, assignments: str, values: dict[str, Any]
    ) -> bool:
        """Only the current lease holder may finish an attempt (the token acts as a fence)."""
        extra = f", {assignments}" if assignments else ""
        updated = self._update(
            job.client_id,
            job.job_id,
            now=now,
            update=f"SET #status = :to, updated_at = :now{extra} "
            "REMOVE lease_token, lease_expires_at",
            condition="#status = :processing AND lease_token = :token",
            values={**values, ":processing": JobStatus.PROCESSING, ":token": job.lease_token},
        )
        return updated is not None

    def _update(
        self,
        client_id: str,
        job_id: UUID,
        *,
        now: datetime,
        update: str,
        condition: str,
        values: dict[str, Any],
    ) -> Job | None:
        try:
            response = self._client.update_item(
                TableName=self._table,
                Key=self._key(client_id, job_id),
                UpdateExpression=update,
                ConditionExpression=condition,
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=_marshal({**values, ":now": format_timestamp(now)}),
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return _to_job(response["Attributes"])

    @staticmethod
    def _status_in(statuses: Iterable[JobStatus], values: dict[str, Any]) -> str:
        names = []
        for status in sorted(statuses):
            name = f":from_{status.lower()}"
            values[name] = status
            names.append(name)
        return f"#status IN ({', '.join(names)})"

    @staticmethod
    def _key(client_id: str, job_id: UUID) -> dict[str, Any]:
        return _marshal({"PK": _pk(client_id), "SK": _job_sk(job_id)})
