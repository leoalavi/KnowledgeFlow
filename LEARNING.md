# Learning guide

How KnowledgeFlow works, why it is built this way, and exercises to check real understanding. Each topic points to the code.

## 1. HTTP API and cloud services

A request reaches [app.py](src/knowledgeflow/api/app.py), which validates it, identifies the client and calls [jobs.py](src/knowledgeflow/services/jobs.py). That code talks to AWS through boto3, and boto3 itself only sends signed HTTPS requests. An emulator works because it answers the same requests at another address.

The API never handles the file. It signs a *policy* ("this key, this type, exactly this size, for 15 minutes") with its own credentials. S3 checks the signature later without asking the API. This avoids Lambda's 6 MB payload limit.

## 2. Asynchronous processing

The upload is finished when S3 has stored the file. Everything after that happens in the background:

- The client does not wait.
- A burst makes the queue longer, not the API slower.
- A crashed worker loses time, not data.

The price is that clients must check for the result, and that failures need a place to be recorded.

## 3. Why messages arrive more than once

A worker finishes, then crashes before deleting the message. SQS cannot distinguish this from a worker that crashed before starting. It can only risk losing the message or deliver it again, and it delivers again. Standard queues can also occasionally deliver duplicates on their own.

So the *effect* has to happen once, even if the work happens twice. In [processor.py](src/knowledgeflow/services/processor.py):

1. **Claim.** A conditional write lets one worker in.
2. **Lease.** The claim expires, so a dead worker does not block the job for ever.
3. **Fence.** Publishing requires the current lease token.

The third step is easy to forget. Without it, a worker that paused for five minutes would wake up and overwrite its successor's result.

## 4. DynamoDB data modelling

Start with the questions, not the entities. This API asks two: "this job of this client" and "this client's newest jobs". One key design answers both: partition by client, sort by a time-ordered identifier.

- A **conditional write** is a compare-and-set. It replaces the read-then-write that causes race conditions.
- A **transaction** creates the job and its idempotency record together or not at all.
- **TTL** deletes old items, but not immediately. Code that depends on expiry must check the time itself, as [dynamodb.py](src/knowledgeflow/adapters/dynamodb.py) does.

## 5. Failure recovery and monitoring

Decide first whether a failure is **permanent** (broken PDF: fail at once) or **temporary** (database unavailable: try again). Retrying permanent errors wastes money, and giving up on temporary ones loses work.

The dead-letter queue collects messages that failed repeatedly. It is an alarm, not a bin: someone should look at it.

One correlation identifier is stored with the job, so the API request and the later background work can be found together in the logs. The age of the oldest message is usually a better alarm than the length of the queue, because it shows how long clients are waiting.

## 6. Terraform and IAM (Phase 3)

Not implemented yet. The ideas to prepare:

- Terraform compares the desired configuration with its recorded *state* and with reality, then shows a plan. The state can contain secrets, and needs locking and restricted access.
- An IAM role answers "what may this code do?". The API should be able to sign uploads but not read documents. The worker should read documents but not create jobs. A presigned URL can never do more than the role that signed it.

## Trade-offs worth discussing

| Decision | Gained | Given up |
| --- | --- | --- |
| S3 → SQS without a step in between | Fewer parts, no lost uploads | No status for "uploaded, waiting" |
| Polling instead of webhooks | Simple, nothing to deliver | Delay and extra requests |
| Characters instead of tokens | Independent of any model | Consumers must allow a margin |
| No secondary index | Cheaper writes | No search by status |
| Emulators for tests | Free and fast | IAM and policies stay unverified |
| New result key for each attempt | Safe with concurrent workers | Possible orphaned objects |

## Interview questions

Answer aloud first, then check the code.

1. A worker completes a job but crashes before deleting the message. What happens next?
2. Why is a lease alone not enough? What does the token add?
3. Why must the visibility timeout be longer than the lease?
4. What happens if the API updates the job but cannot send the retry message? How would the outbox pattern change this?
5. Why a presigned POST and not a presigned PUT?
6. Why does another client's job return 404 and not 403?
7. Why does deletion write to the database *before* it removes the files?
8. A client uploads two different files with the same form. Which one is processed, and why is it the same one after a retry?
9. When would you choose a FIFO queue, and would it remove the need for idempotency?
10. How would you find every log entry for one failed document?

## Exercises

Do these without looking for a finished solution. Write the test first.

**Phase 1**

1. Add an `X-Processing-Time-Ms` header to API responses, and test it.
2. Draw what happens if two workers claim the same job at the same moment. Then change `claim` so that its condition is always true, run the tests, and explain which ones fail.
3. Add Markdown (`text/markdown`) as a format, keeping headings intact. Which files should *not* need to change?
4. Add a `status` filter to `GET /v1/jobs`. First with a filter expression, then explain why pages become uneven, then design the index that fixes it.
5. In TablePro, read the item of one job before and after each step of its life. Explain every attribute that changes.

**Phase 2**

6. Extend the lease with a heartbeat for long documents. What should happen when an extension is refused?
7. Run PDF extraction in a subprocess that is killed after a time limit.
8. Write a command that moves messages from the dead-letter queue back to the main queue. How do you avoid an endless loop?

**Phase 3**

9. Write the worker's IAM policy by hand before looking at a generated one. Remove one permission at a time, and predict the error.
10. Estimate the cost of 10,000 documents of 2 MB each. Which assumption changes the result most?

## AWS Certified Developer – Associate (DVA-C02)

Mapped to the content domains and tasks of the [official exam guide](https://docs.aws.amazon.com/aws-certification/latest/developer-associate-02/developer-associate-02.html), checked in December 2026. Check it again before booking.

| Domain and task | Covered here | Not covered yet |
| --- | --- | --- |
| **1. Development (32%)** | | |
| Develop code for applications hosted on AWS | Queues, idempotency, retries, loose coupling | Step Functions, EventBridge |
| Develop code for AWS Lambda | Handler independent of the transport | Packaging, layers, concurrency (Phase 3) |
| Use data stores | Key design, conditions, transactions, TTL, consistency | Secondary indexes, caching |
| **2. Security (26%)** | | |
| Authentication and authorisation | API keys, ownership, presigned URLs | IAM, Cognito, STS (Phase 3) |
| Encryption | Concepts only | KMS, bucket encryption (Phase 3) |
| Sensitive data in application code | Hashed keys, log hygiene | Secrets Manager (Phase 3) |
| **3. Deployment (24%)** | | |
| Prepare application artifacts | Container image, locked dependencies | Lambda packages |
| Test in development environments | Emulators, integration tests | Deployed test stages |
| Automate deployment testing | GitHub Actions for tests | Test events, API stages |
| Deploy with CI/CD services | Not covered | CodePipeline, CodeDeploy, SAM. The exam expects the AWS tools, so study them separately. |
| **4. Troubleshooting and optimisation (18%)** | | |
| Root cause analysis | Structured logs, dead-letter queue | CloudWatch Logs Insights |
| Instrument for observability | Correlation identifiers, health checks | Metrics, X-Ray, alarms |
| Optimise applications | Not covered | Memory tuning, concurrency, caching |

Preparation for Microsoft AI-103 is only touched indirectly: chunking and provenance are the first half of a retrieval pipeline.
