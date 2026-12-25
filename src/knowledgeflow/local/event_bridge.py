"""Local stand-in for the link between S3 and SQS.

AWS S3 sends notifications to SQS by itself. The local S3 server can only call a webhook, so
this small service rewrites its events in the AWS format and puts them on the queue. Nothing
like it exists in AWS.
"""

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

from knowledgeflow.adapters.clients import sqs_client
from knowledgeflow.config import Environment, get_settings
from knowledgeflow.observability import configure_logging, log_event

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient

logger = logging.getLogger(__name__)

PORT = 3020
_MAX_BODY = 256 * 1024


def to_aws_record(record: dict[str, Any], region: str) -> dict[str, Any]:
    source = record["s3"]
    return {
        "eventVersion": "2.1",
        "eventSource": "aws:s3",
        "awsRegion": region,
        "eventTime": record["eventTime"],
        "eventName": record["eventName"].removeprefix("s3:"),
        "s3": {
            "s3SchemaVersion": "1.0",
            "bucket": {"name": source["bucket"]["name"], "arn": source["bucket"]["arn"]},
            "object": {
                name: source["object"][name]
                for name in ("key", "size", "eTag", "versionId", "sequencer")
                if name in source["object"]
            },
        },
    }


def queue_for_bucket(bucket: str) -> str:
    """Naming convention of the local environment: x-documents notifies x-processing."""
    return f"{bucket.removesuffix('-documents')}-processing"


class _Handler(BaseHTTPRequestHandler):
    client: SQSClient
    region: str

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= _MAX_BODY:
                return self._reply(400)
            for record in json.loads(self.rfile.read(length))["Records"]:
                converted = to_aws_record(record, self.region)
                queue = queue_for_bucket(converted["s3"]["bucket"]["name"])
                url = self.client.get_queue_url(QueueName=queue)["QueueUrl"]
                body = json.dumps({"Records": [converted]})
                self.client.send_message(QueueUrl=url, MessageBody=body)
        except Exception:
            # An error status makes the S3 server keep the event and send it again.
            logger.exception("event_forwarding_failed")
            return self._reply(500)
        return self._reply(200)

    def do_GET(self) -> None:
        self._reply(200)

    do_HEAD = do_GET

    def _reply(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        """Silence the default access log."""


def main() -> None:
    settings = get_settings()
    if settings.environment is not Environment.LOCAL:
        raise RuntimeError("The event bridge is only for local development")
    configure_logging(settings.log_level)
    _Handler.client = sqs_client(settings)
    _Handler.region = settings.aws_region
    log_event(logger, "event_bridge_started")
    ThreadingHTTPServer(("", PORT), _Handler).serve_forever()


if __name__ == "__main__":
    main()
