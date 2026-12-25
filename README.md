# KnowledgeFlow

[![CI](https://github.com/leoalavi/KnowledgeFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/leoalavi/KnowledgeFlow/actions/workflows/ci.yml)

KnowledgeFlow turns uploaded documents into clean, traceable text chunks that AI applications can use. It is an asynchronous, event-driven service built for AWS serverless infrastructure, and it runs completely on a laptop.

> **Status: Phase 1 (local MVP) works and is tested. Nothing has been deployed to AWS.** Terraform, Lambda packaging and cloud monitoring do not exist yet. See [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md).

## The problem

Every application that answers questions from documents needs the same unglamorous groundwork: accept files safely, extract text, split it sensibly, remember which page each piece came from, and cope with broken files and crashed workers. Built inside the application, that work slows down requests and is hard to reuse.

KnowledgeFlow does this work behind a small API. A client creates a job, uploads the file directly to object storage, and later collects a versioned JSON document.

### Relationship to Sylla and Syllabus Sync

[Syllabus Sync](https://github.com/leoalavi/syllabus-sync) is an educational platform, and Sylla is its AI study assistant. Sylla is the first intended consumer, but it is **not connected yet**.

| KnowledgeFlow | The consumer (for example Sylla) |
| --- | --- |
| Ingestion, validation, extraction, chunking | Embeddings, vector search, retrieval |
| Page numbers, offsets, checksums | Citations shown to users |
| Job status, retries, deletion | Conversations, agents, study workflows |

KnowledgeFlow has no chatbot, no embeddings and no vector database, by design.

## Architecture

```mermaid
flowchart LR
    C[Client] -->|1 create job| API[API<br/>FastAPI]
    API -->|conditional writes| DB[(DynamoDB<br/>jobs)]
    API -.->|2 presigned POST form| C
    C -->|3 upload file| S3D[(S3<br/>documents)]
    S3D -->|4 ObjectCreated event| Q[[SQS queue]]
    Q --> W[Worker]
    W -->|lease and state| DB
    W -->|5 read one version| S3D
    W -->|6 result JSON| S3R[(S3<br/>results)]
    Q -.->|repeated failure| DLQ[[Dead-letter queue]]
    C -->|7 status, download link| API
```

Files never pass through the API. [ARCHITECTURE.md](ARCHITECTURE.md) covers the state machine, failure handling and data model.

## Quick start

You need [OrbStack](docs/operations/orbstack.md) (or another Docker-compatible runtime), [uv](https://docs.astral.sh/uv/) and `make`. You do not need an AWS account.

```bash
make setup
make up
make demo
```

`make demo` submits two synthetic documents through the public API and prints the chunks:

```text
lecture-queues.pdf: 3 chunks
  [0] p. 1-1     425 chars  Queues and back pressure A queue separates the moment work a...
  [1] p. 1-2     469 chars  oldest message is therefore a better health signal than the ...
  [2] p. 2-3     401 chars  message twice must leave the system in the same state as pro...

study-notes.txt: 1 chunks
  [0] no pages   476 chars  Study notes: reading a system diagram Start with the data, n...
```

Interactive API documentation is at <http://localhost:8080/docs>. The local demo key is `local-dev-key-alpha`. `make down` stops the containers and discards all local data.

## API

Authenticate with the `X-API-Key` header.

| Request | Purpose |
| --- | --- |
| `POST /v1/jobs` | Create a job and get an upload form. Supports `Idempotency-Key`. |
| `POST /v1/jobs/{id}/upload-url` | Get a new upload form if the first one expired |
| `GET /v1/jobs/{id}` | Job status |
| `GET /v1/jobs?limit=&cursor=` | List jobs, newest first |
| `GET /v1/jobs/{id}/result` | Short-lived download link for the result |
| `POST /v1/jobs/{id}/retry` | Retry a failed or abandoned job |
| `DELETE /v1/jobs/{id}` | Permanently delete the document and its results |
| `GET /health/live`, `/health/ready` | Health checks |

The published contracts are [openapi.json](docs/contracts/openapi.json) and [result.v1.schema.json](docs/contracts/result.v1.schema.json). [Integrating a consumer](docs/integration.md) explains how to use them.

## Technology

| Choice | Reason |
| --- | --- |
| Python 3.14, FastAPI, Pydantic | Typed contracts, and OpenAPI generated from the code |
| S3, SQS, DynamoDB | No servers to run, pay per use, and a natural fit for events |
| pypdf | Pure Python, so it is easy to package for Lambda |
| DynamoDB Local and moto | Free local emulation without an account ([ADR 0004](docs/adr/0004-local-aws-emulation.md)) |
| uv, Ruff, mypy (strict), pytest | Locked dependencies and fast feedback |

Significant decisions are recorded in [docs/adr](docs/adr).

## Reliability and security in brief

- The queue delivers at least once, so processing is idempotent. KnowledgeFlow does not claim exactly-once execution.
- A worker holds a time-limited lease. Its token is checked when results are published, so a stalled worker cannot overwrite newer work.
- Clients can only address their own jobs, because the client identifier is part of the database key.
- Upload forms are short-lived and signed for one key, one content type and one exact size.
- Logs contain identifiers, codes and timings, but no filenames or document text.

[SECURITY.md](SECURITY.md) contains the threat model and the known gaps.

## Tests

```bash
make test               # unit tests, no containers
make test-integration   # DynamoDB Local and the S3/SQS emulator
make check              # lint, types and all tests
```

The integration tests create uniquely named resources and refuse any endpoint that is not on localhost.

## Known limitations

- PDF and plain text only. Scanned PDFs are rejected with a clear error, because there is no OCR.
- Tables and multi-column layouts lose their structure during extraction.
- A job stays `PENDING_UPLOAD` after the upload until a worker picks it up ([ADR 0003](docs/adr/0003-job-state-and-leases.md)).
- Rate limiting and quotas are not implemented yet.
- The local emulator does not enforce upload policies or IAM. These need to be verified on AWS.
- No performance or cost figures are published, because none have been measured.

## Documentation

[Architecture](ARCHITECTURE.md) · [Security](SECURITY.md) · [Development status](DEVELOPMENT_STATUS.md) · [Learning guide](LEARNING.md) · [Contributing](CONTRIBUTING.md) · [OrbStack](docs/operations/orbstack.md) · [TablePro](docs/operations/tablepro.md) · [Configuration](docs/operations/configuration.md)

## Author

Leo Alavi
