# Architecture

This describes what is implemented. Parts that depend on AWS deployment are marked *(planned)*.

## Code structure

```text
api/          HTTP contracts, authentication, limits, error mapping
worker/       Message parsing and transport-independent handler
services/     Use cases: jobs.py (API side) and processor.py (worker side)
processing/   Extraction, isolation, normalisation, chunking, result contract
domain/       Job model, state machine, object keys, error codes
ports.py      Interfaces to the database, object store, queue and rate limiter
adapters/     DynamoDB, S3 and SQS implementations of the ports
bootstrap.py  Wires adapters to services
aws/          Lambda entry points
local/        Local only: SQS poller, event bridge, provisioning, metrics report
ops/          Operator commands: dead-letter queue and API keys
```

Dependencies point inwards: `services` and `processing` never import boto3. That keeps the failure logic testable with in-memory fakes, and lets the same handler run in the local poller and in Lambda.

### Local and AWS

| Concern | Local | AWS |
| --- | --- | --- |
| API | uvicorn | `aws/api.py` behind API Gateway |
| Worker | `local/poller.py` | `aws/worker.py`, called by an event source mapping |
| S3 to SQS | `local/event_bridge.py` | Native S3 notification |
| Table, buckets, queues | `local/provision.py` | Terraform *(planned)* |
| Credentials | Fixed values that work only with the emulators | Role of the function |
| Settings | `KF_ENVIRONMENT=local`, endpoints required | `KF_ENVIRONMENT=aws`, endpoints forbidden, every resource name required |

Nothing under `local/` is used in AWS. The settings refuse a mixture of both.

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
    W->>W: Parse PDF in a child process, normalise, chunk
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
    QUEUED --> QUEUED: client retries a lost message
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
| `CLIENT#<client>` | `RATE#<name>#<window start>` | Requests or documents counted in one time window |

| Access pattern | Operation |
| --- | --- |
| Get or change a job | `GetItem`, `UpdateItem` on the full key |
| List a client's jobs, newest first | `Query` on PK, `begins_with(SK, "JOB#")`, descending |
| Create with an idempotency key | `TransactWriteItems` on both items |
| Count a request | `UpdateItem` that adds 1 if the counter is below the limit |

UUIDv7 begins with a timestamp, so sorting by key sorts by creation time. `expires_at` is the TTL attribute. It is set on idempotency records (24 hours), counters (one hour after their window), jobs never uploaded (7 days) and deleted jobs (30 days).

One partition holds all of a client's jobs. A single very busy client could reach the limit of one partition. That is acceptable for the expected load, and would need sharding otherwise.

## Failure handling

| Situation | Result |
| --- | --- |
| The same message arrives twice | The claim fails because the job is finished. The message is dropped. |
| A second copy arrives during processing | It is hidden until just after the first worker's lease ends, as a backup in case that worker dies. |
| A worker crashes | The lease expires, the message reappears, and another worker takes over. |
| A stalled worker finishes late | Its token no longer matches. Its result is discarded. |
| S3 or DynamoDB is temporarily unavailable | The job returns to `QUEUED`. The message comes back after an exponential delay with jitter, 5 to 300 seconds. The API answers 503. |
| Errors continue until the last delivery | The job is `FAILED` and retryable. The message moves to the dead-letter queue. |
| The PDF hangs the parser or uses too much memory | The child process is killed. The worker continues. |
| The answer to a successful "complete" is lost | The repeated write is refused. The worker reads the job, sees its own result there, and keeps it. |
| The document itself is bad | `FAILED` at once with a specific code. No pointless retries. |
| The retry message cannot be sent | The job stays `QUEUED` and can be retried again after 15 minutes. |
| The job is deleted during processing | Publishing fails its condition, and the worker removes its own output. |
| An upload arrives after deletion | The worker purges it. |
| An upload form is used again | The first claimed version stays the source. The worker deletes every other version when its event arrives. |
| Two requests with the same `Idempotency-Key` collide | One creates the job. The other gets that job, or a 503 if DynamoDB reports a conflict, and can be repeated safely. |

Three durations must stay in this order, and the settings refuse to load otherwise:

`parser timeout (120 s) < lease (180 s) < visibility timeout (240 s)`

The parser is killed at its timeout, so a worker gives up well before its lease ends.

**Dead letters.** `make dead-letters` lists them and `make replay` retries their jobs. Replay asks for a normal retry instead of moving the raw message, because the worker ignores messages for failed jobs. A job can be attempted ten times in total, so a replay cannot loop for ever. Unreadable messages stay for a person to look at.

**Consistency.** The API reads jobs with strong consistency. S3 events usually arrive in seconds but may take a minute or longer. A result object can exist briefly before the job says `COMPLETED`, but never the other way round.

**Leftover objects.** A worker can die after storing a result and before publishing it. The next successful attempt removes the object. If no attempt succeeds, it stays until the job is deleted. A lifecycle rule can cover that case *(planned)*.

## Observability

Logs are JSON, one event per line. The API stores a correlation identifier with the job, and the worker logs under the same identifier. Exceptions are logged as type and code location, never with their message.

| Metric | Source |
| --- | --- |
| `Requests`, `RequestMs`, `ClientErrors`, `ServerErrors`, `RateLimited` | API |
| `JobsCreated`, `JobRetries` | API |
| `QueueWaitMs`, `ProcessingMs`, `EndToEndMs`, `DocumentBytes`, `Chunks` | Worker |
| `JobsCompleted`, `JobsFailed` (by failure code), `TransientErrors`, `ResultsDiscarded`, `ExtraUploadsRemoved`, `MessagesIgnored`, `InvalidMessages` | Worker |
| Queue length and age, dead letters, function duration | AWS provides these. Locally, `make metrics` shows queue lengths. |

## AWS limits that shape the design

Checked against the AWS documentation in December 2026.

| Limit | Value | Consequence |
| --- | --- | --- |
| Lambda request or response | 6 MB | Files and results use presigned S3 links |
| Lambda timeout | 30 minutes | Far above the 120 s deadline |
| Lambda `/tmp` | 512 MB to 10,240 MB | Holds the parser output, about 41 MB at most |
| Lambda memory | Shared by the worker and the parser process | Must exceed `KF_PARSER_MEMORY_BYTES` with room for the worker |
| SQS message | 1 MiB | Messages carry identifiers only |
| SQS visibility timeout | 12 hours at most | AWS recommends at least six times the function timeout for Lambda, so the value must be raised there. Errors do not wait for it, because the worker sets its own delay. |
| S3 notifications | At least once | Processing has to be idempotent |

**Backpressure.** The local worker takes one message at a time, and the queue absorbs the rest. On AWS, the event source mapping's maximum concurrency will set the limit *(planned)*.

**Larger documents.** If documents outgrow Lambda's memory or time, the same handler could run in a container on ECS Fargate, reading from a second queue. This is an option, not a plan.
