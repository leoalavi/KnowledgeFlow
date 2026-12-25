# 1. Event-driven processing on serverless services

**Status:** accepted, December 2026

## Context

Extraction takes anywhere from milliseconds to minutes, and load will be irregular. The project should cost nothing when idle.

## Decision

S3 notifies SQS directly when an upload completes, and workers consume the queue. State is in DynamoDB. The target is Lambda. The code is written against ports, so it does not depend on Lambda.

## Consequences

- Clients never wait for processing, and bursts are absorbed by the queue.
- Delivery is at least once, so idempotency is a requirement rather than an improvement.
- Clients have to poll. Webhooks can be added if a consumer needs them.
- Rejected: ECS Fargate, RDS and Redis, which cost money while idle and solve no problem that exists here.
- Rejected: EventBridge or Step Functions between S3 and SQS. There is one consumer and one step.
