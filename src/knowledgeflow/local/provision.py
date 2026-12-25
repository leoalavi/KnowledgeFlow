"""Create the local tables, buckets and queues. Refuses to run outside the local environment."""

import json
import logging

from botocore.exceptions import ClientError

from knowledgeflow.adapters.clients import dynamodb_client, s3_client, sqs_client
from knowledgeflow.config import Environment, Settings, get_settings
from knowledgeflow.observability import configure_logging, log_event

logger = logging.getLogger(__name__)

# The local S3 server calls event_bridge.py. In AWS this is the ARN of the processing queue.
_WEBHOOK_ARN = "arn:rustfs:sqs::primary:webhook"


def provision(settings: Settings) -> None:
    """Idempotent. In AWS, Terraform owns these resources."""
    if settings.environment is not Environment.LOCAL:
        raise RuntimeError("Local provisioning must never run against AWS")
    _create_table(settings)
    _create_queues(settings)
    _create_buckets(settings)


def _create_table(settings: Settings) -> None:
    client = dynamodb_client(settings)
    try:
        client.create_table(
            TableName=settings.jobs_table,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
    except client.exceptions.ResourceInUseException:
        return
    client.get_waiter("table_exists").wait(TableName=settings.jobs_table)
    client.update_time_to_live(
        TableName=settings.jobs_table,
        TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"},
    )


def _create_queues(settings: Settings) -> None:
    client = sqs_client(settings)

    def create(name: str, attributes: dict[str, str]) -> str:
        # Set the attributes separately: creating an existing queue with new values is an error.
        url = client.create_queue(QueueName=name)["QueueUrl"]
        client.set_queue_attributes(QueueUrl=url, Attributes=attributes)  # type: ignore[arg-type]
        response = client.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])
        return response["Attributes"]["QueueArn"]

    dead_letter_arn = create(
        settings.dead_letter_queue, {"MessageRetentionPeriod": str(14 * 24 * 3600)}
    )
    redrive = {
        "deadLetterTargetArn": dead_letter_arn,
        "maxReceiveCount": settings.max_receive_count,
    }
    create(
        settings.processing_queue,
        {
            "VisibilityTimeout": str(settings.visibility_timeout_seconds),
            "RedrivePolicy": json.dumps(redrive),
        },
    )


def _create_buckets(settings: Settings) -> None:
    client = s3_client(settings)
    for bucket in (settings.documents_bucket, settings.results_bucket):
        try:
            client.head_bucket(Bucket=bucket)
        except ClientError:
            client.create_bucket(
                Bucket=bucket,
                CreateBucketConfiguration={"LocationConstraint": settings.aws_region},  # type: ignore[typeddict-item]
            )
        client.put_public_access_block(
            Bucket=bucket,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
    client.put_bucket_versioning(
        Bucket=settings.documents_bucket, VersioningConfiguration={"Status": "Enabled"}
    )
    client.put_bucket_notification_configuration(
        Bucket=settings.documents_bucket,
        NotificationConfiguration={
            "QueueConfigurations": [
                {
                    "QueueArn": _WEBHOOK_ARN,
                    "Events": ["s3:ObjectCreated:*"],
                    "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "uploads/"}]}},
                }
            ]
        },
    )


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    provision(settings)
    log_event(logger, "local_resources_ready")


if __name__ == "__main__":
    main()
