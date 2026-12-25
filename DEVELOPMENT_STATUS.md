# Development status

Last updated: 25 December 2026

| Phase | State |
| --- | --- |
| 1. Local MVP | **Complete and tested locally** |
| 2. Reliability and security | Partly done, because safe processing needed it |
| 3. AWS infrastructure | Not started |
| 4. Sylla integration | Not started, needs explicit approval |
| 5. Extensions | Not planned |

Nothing has been deployed. No AWS account has been used and no costs have been incurred.

## Done

- Job API: create, upload form, status, list, result, retry, delete, health
- PDF and TXT extraction, normalisation and chunking with page provenance
- Versioned result contract with a published JSON Schema
- DynamoDB, S3 and SQS adapters, and a local worker
- OrbStack environment, TablePro guide, synthetic samples, end-to-end demo

Brought forward from Phase 2:

- Idempotent creation, duplicate-safe processing, leases with fencing
- Retry classification and a dead-letter queue
- API key authentication, separation of clients, upload restrictions
- Structured logs with correlation identifiers
- CI workflow with tests and a dependency audit

## Verified results

Run on 25 December 2026, macOS on Apple silicon, Python 3.14.7, OrbStack with Docker 29.10.2.

| Command | Result |
| --- | --- |
| `make lint` | passed |
| `make types` (strict) | passed, 32 files |
| `make test` | 95 passed |
| `make test-integration` | 13 passed |
| `make audit` | runtime: no known vulnerabilities. Development tools: one accepted finding, see [SECURITY.md](SECURITY.md) |
| `make up && make demo` | both sample documents processed |

The integration tests found one real defect during development: deleting a job removed its filename from the database, but the model still required one, so the request failed after the deletion was recorded. It is fixed and covered by a test.

## Not verified

- Behaviour on real AWS: POST policy enforcement, IAM, notification delays, throttling
- The TablePro steps. They follow its documentation, and have not been clicked through.
- Performance and cost. Nothing has been measured.
- Extraction quality on real-world PDFs. Only synthetic documents were used.

## Known issues

- One hostile PDF page can exceed the processing deadline and block a worker ([SECURITY.md](SECURITY.md), known gaps).
- After a temporary error, a job waits for the visibility timeout (4 minutes by default) before the next attempt.
- A result object can be orphaned if a worker crashes at one specific moment.

## Next

1. Run PDF parsing in a subprocess with hard time and memory limits.
2. Rate limits and quotas for each client.
3. Metrics: latency, queue age, failures, retries.
4. A small, reproducible load test, with the results recorded here.
5. Then Phase 3: Terraform, cost estimate and teardown guide. `terraform apply` needs explicit approval.
