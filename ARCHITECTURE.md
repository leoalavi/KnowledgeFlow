# Architecture

This describes what is implemented. Parts that depend on AWS deployment are marked *(planned)*.

## Code structure

```text
api/          HTTP contracts, authentication, error mapping
worker/       Message parsing, transport-independent handler, local SQS poller
services/     Use cases: jobs.py (API side) and processor.py (worker side)
processing/   Pure functions: extraction, normalisation, chunking, result contract
domain/       Job model, state machine, object keys, error codes
ports.py      Interfaces to the database, object store and queue
adapters/     DynamoDB, S3 and SQS implementations of the ports
bootstrap.py  Wires adapters to services
```

Dependencies point inwards: `services` and `processing` never import boto3. That keeps the failure logic testable with in-memory fakes, and lets the same handler run in a poller today and in Lambda later.

## Processing flow

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant D as DynamoDB
    participant S as S3
    participant Q as SQS
    participant W as Worker
    C->>A: POST /v1/jobs (name, type, exact size)
    A->>D: Put job PENDING_UPLOAD (+ idempotency record)
    A-->>C: job and presigned POST form
    C->>S: Upload file
    S->>Q: ObjectCreated (key, versionId)
    Q->>W: Message
    W->>D: Claim: PROCESSING + lease token + version
    W->>S: Check size, read that exact version
    W->>W: Extract, normalise, chunk
    W->>S: Write results/{client}/{job}/{attempt}/result.json
    W->>D: Complete, only if the lease token still matches
    W->>Q: Delete message
    C->>A: GET /v1/jobs/{id}/result
    A-->>C: Short-lived download link
```

## Job states

```mermaid
stateDiagram-v2
    [*] --> PENDING_UPLOAD
    PENDING_UPLOAD --> PROCESSING: worker claims
    QUEUED --> PROCESSING: worker claims
    PROCESSING --> PROCESSING: lease expired, new worker
    PROCESSING --> COMPLETED
    PROCESSING --> QUEUED: temporary error
    PROCESSING --> FAILED: permanent error or last delivery
    FAILED --> QUEUED: client retries
    PROCESSING --> QUEUED: client retries an expired lease
    COMPLETED --> DELETED
    FAILED --> DELETED
    QUEUED --> DELETED
    PENDING_UPLOAD --> DELETED
    PROCESSING --> DELETED
```

Every transition is one conditional DynamoDB update. If the condition fails, somebody else changed the job first and nothing is written.

## Data model

One table, on-demand capacity, no secondary index.

| PK | SK | Content |
| --- | --- | --- |
| `CLIENT#<client>` | `JOB#<uuidv7>` | The job |
| `CLIENT#<client>` | `IDEMPOTENCY#<sha256>` | Job created by that `Idempotency-Key`, and a hash of the request |

| Access pattern | Operation |
| --- | --- |
| Get or change a job | `GetItem`, `UpdateItem` on the full key |
| List a client's jobs, newest first | `Query` on PK, `begins_with(SK, "JOB#")`, descending |
| Create with an idempotency key | `TransactWriteItems` on both items |

UUIDv7 begins with a timestamp, so sorting by key sorts by creation time. `expires_at` is the TTL attribute. It is set on idempotency records (24 hours), jobs never uploaded (7 days) and deleted jobs (30 days).

One partition holds all of a client's jobs. A single very busy client could reach the limit of one partition. That is acceptable for the expected load, and would need sharding otherwise.

## Failure handling

| Situation | Result |
| --- | --- |
| The same message arrives twice | The claim fails because the job is finished. The message is dropped. |
| A second copy arrives during processing | It stays on the queue as a backup in case the first worker dies. |
| A worker crashes | The lease expires, the message reappears, and another worker takes over. |
| A stalled worker finishes late | Its token no longer matches. Its result is discarded. |
| S3 or DynamoDB is temporarily unavailable | The job returns to `QUEUED` and the message is redelivered. |
| Errors continue until the last delivery | The job is `FAILED` and retryable. The message moves to the dead-letter queue. |
| The document itself is bad | `FAILED` at once with a specific code. No pointless retries. |
| The retry message cannot be sent | The job stays `QUEUED` and can be retried again after 15 minutes. |
| The job is deleted during processing | Publishing fails its condition, and the worker removes its own output. |
| An upload arrives after deletion | The worker purges it. |

Three durations must stay in this order, and the settings refuse to load otherwise:

`processing deadline (120 s) < lease (180 s) < visibility timeout (240 s)`

The deadline is checked between pages, so a single extremely slow page can exceed it. The lease and fencing token keep the result correct, but they do not stop the stuck worker.

**Consistency.** The API reads jobs with strong consistency. S3 events usually arrive in seconds but may take a minute or longer. A result object can exist briefly before the job says `COMPLETED`, but never the other way round.

**Remaining gap.** If a worker crashes after writing a result and before recording it, that object is orphaned until the job is deleted. A lifecycle rule should cover this *(planned)*.

## AWS limits that shape the design

Checked against the AWS documentation in December 2026.

| Limit | Value | Consequence |
| --- | --- | --- |
| Lambda request or response | 6 MB | Files and results use presigned S3 links |
| Lambda timeout | 30 minutes | Far above the 120 s deadline |
| Lambda `/tmp` | 512 MB to 10,240 MB | Not used: documents are held in memory, 25 MB at most |
| SQS message | 1 MiB | Messages carry identifiers only |
| SQS visibility timeout | 12 hours at most | AWS recommends at least six times the function timeout for Lambda, so the local value must be raised in Phase 3 |
| S3 notifications | At least once | Processing has to be idempotent |

**Backpressure.** The local worker takes one message at a time, and the queue absorbs the rest. On AWS, the event source mapping's maximum concurrency will set the limit *(planned)*.

**Larger documents.** If documents outgrow Lambda's memory or time, the same handler could run in a container on ECS Fargate, reading from a second queue. This is an option, not a plan.
