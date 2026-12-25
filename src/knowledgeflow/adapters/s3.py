"""Document and result storage in private S3 buckets."""

from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

from knowledgeflow.config import Settings
from knowledgeflow.ports import UploadTarget

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

_NOT_FOUND = {"404", "NoSuchKey", "NoSuchVersion", "NotFound"}


class S3ObjectStore:
    def __init__(self, client: S3Client, public_client: S3Client, settings: Settings) -> None:
        self._client = client
        self._public = public_client
        self._documents = settings.documents_bucket
        self._results = settings.results_bucket
        self._upload_ttl = settings.upload_url_ttl_seconds
        self._result_ttl = settings.result_url_ttl_seconds

    def create_upload(self, key: str, *, content_type: str, size_bytes: int) -> UploadTarget:
        # A POST policy, unlike a presigned PUT URL, lets S3 itself reject a wrong size or type.
        post = self._public.generate_presigned_post(
            Bucket=self._documents,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[
                {"Content-Type": content_type},
                ["content-length-range", size_bytes, size_bytes],
            ],
            ExpiresIn=self._upload_ttl,
        )
        return UploadTarget(url=post["url"], fields=post["fields"])

    def source_size(self, key: str, version_id: str | None) -> int | None:
        try:
            head = self._client.head_object(Bucket=self._documents, Key=key, **_version(version_id))
        except ClientError as exc:
            if exc.response["Error"]["Code"] in _NOT_FOUND:
                return None
            raise
        return head["ContentLength"]

    def read_source(self, key: str, version_id: str | None) -> bytes:
        response = self._client.get_object(Bucket=self._documents, Key=key, **_version(version_id))
        with response["Body"] as body:
            return body.read()

    def delete_source_version(self, key: str, version_id: str) -> None:
        self._client.delete_object(Bucket=self._documents, Key=key, VersionId=version_id)

    def write_result(self, key: str, body: bytes) -> None:
        self._client.put_object(
            Bucket=self._results, Key=key, Body=body, ContentType="application/json"
        )

    def delete_result(self, key: str) -> None:
        self._client.delete_object(Bucket=self._results, Key=key)

    def result_url(self, key: str) -> str:
        return self._public.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._results, "Key": key},
            ExpiresIn=self._result_ttl,
        )

    def purge(self, *, source_key: str, result_prefix: str) -> None:
        """Permanently remove every version. A plain delete would only add a delete marker."""
        self._purge_versions(self._documents, source_key)
        self._purge_versions(self._results, result_prefix)

    def _purge_versions(self, bucket: str, prefix: str) -> None:
        pages = self._client.get_paginator("list_object_versions").paginate(
            Bucket=bucket, Prefix=prefix
        )
        for page in pages:
            entries = [*page.get("Versions", []), *page.get("DeleteMarkers", [])]
            if not entries:
                continue
            response = self._client.delete_objects(
                Bucket=bucket,
                Delete={
                    "Objects": [{"Key": e["Key"], "VersionId": e["VersionId"]} for e in entries],
                    "Quiet": True,
                },
            )
            # delete_objects answers 200 even when individual deletions fail.
            if response.get("Errors"):
                raise RuntimeError(f"{len(response['Errors'])} object versions were not deleted")

    def check(self) -> None:
        self._client.head_bucket(Bucket=self._documents)
        self._client.head_bucket(Bucket=self._results)


def _version(version_id: str | None) -> dict[str, Any]:
    return {"VersionId": version_id} if version_id else {}
