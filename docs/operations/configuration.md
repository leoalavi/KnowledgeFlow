# Configuration

Settings are environment variables with the prefix `KF_`, defined in [config.py](../../src/knowledgeflow/config.py). [.env.example](../../.env.example) contains a working local setup.

| Variable | Default | Meaning |
| --- | --- | --- |
| `KF_ENVIRONMENT` | `local` | `local` requires emulator endpoints. `aws` forbids them. |
| `KF_AWS_REGION` | `ap-southeast-2` | |
| `KF_LOG_LEVEL` | `INFO` | Metrics are log lines at level `INFO`, so a higher level also switches the metrics off |
| `KF_DYNAMODB_ENDPOINT_URL`, `KF_S3_ENDPOINT_URL`, `KF_SQS_ENDPOINT_URL` | none | Emulator addresses, local only |
| `KF_S3_PUBLIC_ENDPOINT_URL` | none | Address used in presigned links, when clients reach S3 under another name |
| `KF_JOBS_TABLE`, `KF_DOCUMENTS_BUCKET`, `KF_RESULTS_BUCKET`, `KF_PROCESSING_QUEUE`, `KF_DEAD_LETTER_QUEUE` | `knowledgeflow-local-*` | Resource names. Required when the environment is `aws`. |
| `KF_API_KEYS` | `[]` | JSON list, see below |
| `KF_REQUESTS_PER_MINUTE` | 300 | Per client |
| `KF_DOCUMENTS_PER_DAY` | 1000 | New jobs per client, UTC days |
| `KF_MAX_DOCUMENT_BYTES` | 25 MiB | |
| `KF_MAX_PAGES` | 2000 | |
| `KF_MAX_EXTRACTED_CHARS` | 10,000,000 | |
| `KF_MAX_CHUNKS` | 50,000 | Limits the result size when chunks are very small |
| `KF_UPLOAD_URL_TTL_SECONDS` | 900 | |
| `KF_RESULT_URL_TTL_SECONDS` | 300 | |
| `KF_PARSER_TIMEOUT_SECONDS` | 120 | The parser process is killed. Must be less than the lease. |
| `KF_PARSER_MEMORY_BYTES` | 1 GiB | Address space of the parser process, enforced on Linux |
| `KF_LEASE_SECONDS` | 180 | Must be less than the visibility timeout |
| `KF_VISIBILITY_TIMEOUT_SECONDS` | 240 | |
| `KF_MAX_RECEIVE_COUNT` | 4 | Deliveries before the dead-letter queue |
| `KF_MAX_ATTEMPTS` | 10 | Attempts per job, including client retries |
| `KF_RETRY_BASE_SECONDS`, `KF_RETRY_MAX_SECONDS` | 5, 300 | Delay after a temporary error, doubled each time |
| `KF_STALE_QUEUED_SECONDS` | 900 | When a job stuck in `QUEUED` can be retried |

## API keys

```bash
make api-key CLIENT=my-client
```

This prints a key once, and an entry for the list in `KF_API_KEYS`. For fewer rights or an expiry date:

```bash
uv run python -m knowledgeflow.ops.api_keys my-client --scope jobs:read --days 90
```

| Field | Meaning |
| --- | --- |
| `client_id` | Owner of the jobs. Several keys can share it. |
| `sha256` | Hash of the key |
| `scopes` | Any of `jobs:read`, `jobs:write`, `jobs:delete`. All if omitted. |
| `expires_at` | Optional, with a time zone |

To rotate a key, add the new entry, restart the API, move the client to the new key, then remove the old entry.

The size of the list matters on AWS: all environment variables of a function together are limited to 4 KB.
