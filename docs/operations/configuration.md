# Configuration

Settings are environment variables with the prefix `KF_`, defined in [config.py](../../src/knowledgeflow/config.py). [.env.example](../../.env.example) contains a working local setup.

| Variable | Default | Meaning |
| --- | --- | --- |
| `KF_ENVIRONMENT` | `local` | `local` requires emulator endpoints. `aws` forbids them. |
| `KF_AWS_REGION` | `ap-southeast-2` | |
| `KF_LOG_LEVEL` | `INFO` | |
| `KF_DYNAMODB_ENDPOINT_URL`, `KF_S3_ENDPOINT_URL`, `KF_SQS_ENDPOINT_URL` | none | Emulator addresses, local only |
| `KF_S3_PUBLIC_ENDPOINT_URL` | none | Address used in presigned links, when clients reach S3 under another name |
| `KF_JOBS_TABLE`, `KF_DOCUMENTS_BUCKET`, `KF_RESULTS_BUCKET`, `KF_PROCESSING_QUEUE`, `KF_DEAD_LETTER_QUEUE` | `knowledgeflow-local-*` | Resource names |
| `KF_API_KEY_HASHES` | `{}` | JSON object: client identifier to SHA-256 of its key |
| `KF_MAX_DOCUMENT_BYTES` | 25 MiB | |
| `KF_MAX_PAGES` | 2000 | |
| `KF_MAX_EXTRACTED_CHARS` | 10,000,000 | |
| `KF_MAX_CHUNKS` | 50,000 | Limits the result size when chunks are very small |
| `KF_UPLOAD_URL_TTL_SECONDS` | 900 | |
| `KF_RESULT_URL_TTL_SECONDS` | 300 | |
| `KF_PROCESSING_DEADLINE_SECONDS` | 120 | Must be less than the lease |
| `KF_LEASE_SECONDS` | 180 | Must be less than the visibility timeout |
| `KF_VISIBILITY_TIMEOUT_SECONDS` | 240 | |
| `KF_MAX_RECEIVE_COUNT` | 4 | Deliveries before the dead-letter queue |
| `KF_STALE_QUEUED_SECONDS` | 900 | When a job stuck in `QUEUED` can be retried |

Create an API key and its hash:

```bash
python3 -c "import secrets, hashlib; k = secrets.token_urlsafe(32); print(k, hashlib.sha256(k.encode()).hexdigest())"
```
