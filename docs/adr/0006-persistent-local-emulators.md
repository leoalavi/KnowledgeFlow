# 6. RustFS and ElasticMQ replace moto

**Status:** accepted, December 2026. Replaces the S3 and SQS part of [ADR 0004](0004-local-aws-emulation.md).

## Context

moto keeps everything in memory, so stopping the containers erased uploads and queued messages. It also accepts uploads that break the signed policy, which left an important security control untested.

## Decision

- **RustFS** for S3. It stores data in a volume and enforces POST policies, signatures and private buckets.
- **ElasticMQ** for SQS. It stores messages in a file and supports redrive policies.
- **A small event bridge** (`local/event_bridge.py`). RustFS can call a webhook but cannot send to SQS, so the bridge rewrites its events in the AWS format and queues them.
- **DynamoDB Local** stays, and now writes to a volume.

`make down` keeps the data. Only `make reset` deletes it.

## Consequences

- The five ways to break an upload policy (too large, too small, other type, other key, forged signature) are tested against a server that refuses them.
- The bridge is code that does not exist in AWS. A unit test checks that its output is what the worker parses, but the real S3 to SQS link must be verified on AWS.
- IAM is still not emulated. Local tests cannot show that a role has too many or too few permissions.
- MinIO was not chosen because its repository is archived. LocalStack needs an auth token.
