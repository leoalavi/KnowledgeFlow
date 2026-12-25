# 4. DynamoDB Local and moto for local development

**Status:** the S3 and SQS part is replaced by [ADR 0006](0006-persistent-local-emulators.md). DynamoDB Local is still used.

## Context

Local development must be free, work without an account, and run natively on Apple silicon.

## Decision

- **DynamoDB Local**, published by AWS, for the database. Its expression engine and conditional writes are what the correctness of this project depends on.
- **moto in server mode** for S3 and SQS, including S3 notifications to SQS.

Both images are multi-architecture and pinned to a version.

## Alternatives

- **LocalStack.** Broader, but the container now requires an auth token to start.
- **Separate S3 and SQS emulators** (S3Mock, ElasticMQ). They would need custom code to connect uploads to the queue, which is a part worth testing.

## Consequences

The emulators differ from AWS, so these points still need to be verified there:

- moto does not enforce POST policies, signatures, IAM or public access blocks.
- moto delivers notifications immediately. AWS can take a minute or longer.
- DynamoDB Local does not throttle, does not reproduce transaction conflicts, and ignores provisioned throughput.
- State is kept in memory, so stopping the containers erases it.
