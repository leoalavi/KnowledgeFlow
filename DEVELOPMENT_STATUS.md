# Development status

Last updated: 25 December 2026

| Phase | State |
| --- | --- |
| 1. Local MVP | **Complete, tested locally** |
| 2. Reliability and security | **Complete, tested locally** |
| 3. AWS infrastructure | Prepared, not started. See [AWS_LEARNING_ROADMAP.md](AWS_LEARNING_ROADMAP.md). |
| 4. Sylla integration | Standalone example only. The real connection needs explicit approval. |
| 5. Extensions | Not planned |

Nothing has been deployed. No AWS account has been used and no costs have been incurred.

## Done

**Phase 1:** job API, PDF and TXT extraction, chunks with page provenance, versioned result contract, OrbStack environment, demo.

**Phase 2**

- PDF parsing in a separate process with limits on time, memory and output, and without credentials
- API keys with scopes, expiry and rotation. Request and document limits per client.
- Upload policies tested against a storage server that enforces them
- Leases with fencing, exponential backoff with jitter, a total attempt limit, recovery from killed workers
- Dead-letter queue with commands to list and replay
- Structured logs, correlation identifiers, metrics in CloudWatch format, local summary
- Local data that survives `make down`
- Load test and crash test in a separate, temporary stack

**Preparation for AWS**

- Lambda entry points for the API and the worker, with partial batch responses
- Local-only code in its own package, and settings that refuse to mix local and AWS values
- Learning roadmap with tasks and acceptance criteria. It contains no Terraform and no IAM policies on purpose.

## Verified results

Run on 25 December 2026, macOS on Apple silicon, OrbStack.

| Command | Result |
| --- | --- |
| `make lint`, `make types` (strict) | passed |
| `make test` on macOS | 139 passed, 1 skipped (macOS does not enforce the memory limit) |
| `make test` in a clean Linux container | 140 passed |
| `make test-integration` | 22 passed |
| `make audit` | runtime: no known vulnerabilities. Development tools: one accepted finding, see [SECURITY.md](SECURITY.md). |
| `make up demo` | both sample documents processed |
| `make load-test` | 0 of 180 documents failed. Figures in [performance.md](docs/performance.md). |
| `make crash-test` | 60 of 60 completed after 6 killed workers and a database restart |
| `make down`, then `make up` | jobs and results still there |
| TablePro 0.92.1 with its DynamoDB driver | connected, listed the table, ran both queries of the [guide](docs/operations/tablepro.md) |
| Both Lambda handlers in the AWS Python 3.14 image, run locally | documents processed, only the malformed message returned to the queue |
| Hostile PDFs sent to the parser once by hand: compressed 1 GB stream, 3 million operators, deep nesting, page loop | each ended within 2 seconds, without harm to the caller |

The CI workflow last passed on GitHub for commit `ff2bf84` on 25 December 2026. It runs lint, strict types, the unit and integration tests, the dependency audit and the end-to-end demo. Later changes were checked locally only.

## Not verified

- **Anything on real AWS:** IAM, native S3 notifications, API Gateway, Lambda scaling and cold starts, whether CloudWatch accepts the metrics
- **Transaction conflicts in DynamoDB.** DynamoDB Local does not produce them. The API answers 503 in a unit test that simulates one.
- **Real-world PDFs.** Only synthetic documents were used, so extraction quality is unknown.
- **Cost per document.** This needs AWS measurements.

## Known limitations

- The parser process has limits but is not a full sandbox ([ADR 0007](docs/adr/0007-isolated-pdf-parsing.md)).
- API keys are static secrets ([ADR 0008](docs/adr/0008-client-access-control.md)).
- A job stays `PENDING_UPLOAD` until a worker picks it up ([ADR 0003](docs/adr/0003-job-state-and-leases.md)).
- An unused result object can remain if a worker is killed and no later attempt succeeds. Deleting the job removes it.
- No OCR. Tables and columns lose their structure.

## Next

Start milestone 0 of the [roadmap](AWS_LEARNING_ROADMAP.md). `terraform apply` needs explicit approval.
