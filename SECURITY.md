# Security

KnowledgeFlow treats every uploaded document as hostile and every extracted text as confidential.

Please report vulnerabilities privately to the repository owner, not in a public issue.

## Threat model

| Threat | Protection | State |
| --- | --- | --- |
| One client reads another's jobs | The client identifier from the API key is part of the database key. Foreign jobs return 404. | Tested |
| API key leaks from configuration | Only SHA-256 hashes are configured. Comparison takes constant time. | Tested |
| A leaked or old key stays useful | Scopes, optional expiry, and rotation without downtime | Tested |
| Upload form is misused | Signed for one key, type and exact size, valid for 15 minutes | Tested, refused by the storage server |
| Objects are read without a link | Private buckets | Tested locally |
| The upload check is bypassed | The worker checks the size again before downloading | Tested |
| File is not what it claims | Content is inspected. Declared types are not trusted. | Tested |
| Malformed or encrypted PDF | Reported as a permanent failure with a safe message | Tested |
| Resource exhaustion by a document | Limits on bytes, pages, characters and chunks. PDFs are parsed in a process with limits on time, memory and output. | Tested, memory limit on Linux |
| A parser exploit steals credentials | The parser process receives no credentials or settings | Tested, see gaps |
| Source replaced after submission | The first claimed S3 version is used for every attempt | Tested |
| One upload form fills the storage | Only the first claimed version is kept. The worker deletes the others. | Tested |
| Replayed or duplicate events | Conditional transitions make them harmless | Tested |
| Path tricks in filenames | Filenames are never used in object keys | Tested |
| Sensitive data in logs | Structured fields only. Exception messages are dropped. | Tested |
| Data remains after deletion | Every object version is deleted, and the filename is removed from the job | Tested |
| Local code reaches real AWS | Local mode requires emulator endpoints and uses dummy credentials | Tested |
| A client floods the API | Requests per minute and documents per day, counted atomically | Tested |
| Large request bodies | Refused above 16 KiB, or without a length | Tested |
| Responses with links are cached | `Cache-Control: no-store` | Tested |
| Anonymous flooding | Throttling in API Gateway | **Not implemented** (Phase 3) |
| Excessive cloud permissions | Separate least-privilege roles for the API and the worker | **Not implemented** (Phase 3) |

## Known gaps

- **The parser process is limited, not sandboxed.** It cannot exhaust the worker or inherit its secrets, but it runs as the same user and could open network connections or read files. On AWS, a parser exploit could try to reach the function's credentials through the parent process. Least-privilege roles limit the damage.
- **API keys are static secrets.** Evaluate IAM authorisation or JWTs before a production connection ([ADR 0008](docs/adr/0008-client-access-control.md)).
- **Keys are read at start-up.** Removing one takes effect after a restart or a new deployment.
- **Encryption at rest and IAM are not configured**, because they belong to the AWS deployment.
- **`/health/ready` needs no key and calls three services.** Do not expose it publicly on AWS.
- **A presigned link works for anyone who has it** until it expires. Links must be treated as secrets.
- **Extra uploads exist for a short time.** S3 cannot limit how often a form is used within its 15 minutes, so extra versions take up storage until the worker handles their events. If the worker is down or a removal keeps failing, they stay longer. `ExtraUploadsRemoved` shows such use, and a lifecycle rule should be the second line of defence on AWS (Phase 3).
- **Documents have no maximum age.** Sources and results stay until the client deletes the job. The daily quota limits growth (by default 1000 documents of at most 25 MiB per client), but does not cap the total. Retention is a decision for Phase 3.
- **Deletion does not reach copies** that a consumer has already downloaded or embedded.

## Accepted dependency findings

Runtime dependencies are audited without exceptions. One finding is accepted for development tools:

- **GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940), Pillow 13.0.0.** No fixed release existed on 25 December 2026. Pillow is installed only through ReportLab, which generates synthetic test PDFs. It is not in the container image, and the affected `ImageMath` function is not used. Remove the exception from the `Makefile` when a fix is released.

## Security decisions

1. **Presigned POST, not PUT.** Only a POST policy lets S3 enforce the file size.
2. **404 for foreign jobs, not 403.** A 403 would confirm that the job exists.
3. **Two buckets.** Documents and results can then have different permissions. For example, the API never needs to read documents.
4. **Fast hash for API keys.** Keys must be long and random, so a slow password hash would add cost without benefit.
5. **No filename in the logs.** Names such as "medical-certificate.pdf" are personal information.

## Development data

Only the synthetic documents in `examples/documents` and generated test data are used. The keys in `.env.example` are public demo values for local use only.
