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

There is a trap in the other direction too. The database can save "completed" and then lose the connection before answering. The SDK repeats the write, the condition is no longer true, and the answer is "refused". A worker that believed this would delete the result it had just published. *Refused* does not mean *not done*, so the worker reads the job again first.

## 4. DynamoDB data modelling

Start with the questions, not the entities. This API asks two: "this job of this client" and "this client's newest jobs". One key design answers both: partition by client, sort by a time-ordered identifier.

- A **conditional write** is a compare-and-set. It replaces the read-then-write that causes race conditions.
- A **transaction** creates the job and its idempotency record together or not at all.
- **TTL** deletes old items, but not immediately. Code that depends on expiry must check the time itself, as [dynamodb.py](src/knowledgeflow/adapters/dynamodb.py) does.

## 5. Failure recovery and monitoring

Decide first whether a failure is **permanent** (broken PDF: fail at once) or **temporary** (database unavailable: try again). Retrying permanent errors wastes money, and giving up on temporary ones loses work.

The dead-letter queue collects messages that failed repeatedly. It is an alarm, not a bin: someone should look at it.

One correlation identifier is stored with the job, so the API request and the later background work can be found together in the logs. The age of the oldest message is usually a better alarm than the length of the queue, because it shows how long clients are waiting.

**Backoff with jitter.** After a temporary error, the message is hidden for a delay that doubles each time. The random part matters: without it, a hundred messages that failed together would return together and overload the database again.

**Metrics.** [observability.py](src/knowledgeflow/observability.py) writes metrics as log lines that CloudWatch understands. Every combination of dimension values costs money, so a job identifier must never be a dimension.

## 6. Isolating untrusted input

Python cannot stop a thread, and a check between pages does not help when one page never ends. Only the operating system can stop such code, and it does so per process. So each PDF is parsed in a child process with limits on time, memory and output, started without credentials. See [isolation.py](src/knowledgeflow/processing/isolation.py) and [ADR 0007](docs/adr/0007-isolated-pdf-parsing.md).

Notice how the errors are sorted: a timeout may be a busy machine (retry), a crash is the document's fault (do not retry), and a parser that cannot start is our fault (keep the message).

## 7. Limits and fairness

A rate limit must hold across all instances, so the counter lives in the database. Adding 1 and checking the limit happen in one conditional write. Reading first and writing afterwards would let parallel requests slip through. A test sends 40 at once and expects exactly 10 to pass.

## 8. Terraform and IAM (Phase 3)

Not implemented. You will build this yourself with [AWS_LEARNING_ROADMAP.md](AWS_LEARNING_ROADMAP.md). The ideas to prepare:

- Terraform compares the desired configuration with its recorded *state* and with reality, then shows a plan. The state can contain secrets, and needs locking and restricted access.
- An IAM role answers "what may this code do?". The API should be able to sign uploads but not read documents. The worker should read documents but not create jobs. A presigned URL can never do more than the role that signed it.

## Trade-offs worth discussing

| Decision | Gained | Given up |
| --- | --- | --- |
| S3 → SQS without a step in between | Fewer parts, no lost uploads | No status for "uploaded, waiting" |
| Polling instead of webhooks | Simple, nothing to deliver | Delay and extra requests |
| Characters instead of tokens | Independent of any model | Consumers must allow a margin |
| No secondary index | Cheaper writes | No search by status |
| Emulators for tests | Free and fast | IAM stays unverified |
| A new process for each PDF | Hard limits, no credentials | Start-up time for every PDF |
| Fixed-window rate limit | One cheap write | Up to twice the limit around a boundary |
| Client is the tenant | Simple, strong separation | Consumers must separate their own users |
| New result key for each attempt | Safe with concurrent workers | Leftovers need cleaning up |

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
11. A database update is refused because its condition failed. Why might it still have succeeded?
12. Why does the dead-letter replay ask for a retry instead of moving the message back?
13. What does the child process protect against, and what does it not protect against?
14. Why is a client identifier a bad metric dimension?

## Exercises

Do these without looking for a finished solution. Write the test first.

**Phase 1**

1. Add an `X-Processing-Time-Ms` header to API responses, and test it.
2. Draw what happens if two workers claim the same job at the same moment. Then change `claim` so that its condition is always true, run the tests, and explain which ones fail.
3. Add Markdown (`text/markdown`) as a format, keeping headings intact. Which files should *not* need to change?
4. Add a `status` filter to `GET /v1/jobs`. First with a filter expression, then explain why pages become uneven, then design the index that fixes it.
5. In TablePro, read the item of one job before and after each step of its life. Explain every attribute that changes.

**Phase 2**

6. Remove `_is_published` from `processor.py`. Which test fails, and what would a client have seen?
7. Extend the lease with a heartbeat for long documents. What should happen when an extension is refused?
8. Replace the fixed window with a token bucket, still using one conditional write.
9. Write a PDF that makes the parser slow. Watch it being stopped with `make logs`, and explain every log line.
10. Change `backoff` to a constant and run `make crash-test` a few times. What changes, and why is that hard to see with 60 documents?

**Phase 3**

The exercises are in [AWS_LEARNING_ROADMAP.md](AWS_LEARNING_ROADMAP.md).

## Certification

DVA-C03 replaced DVA-C02. The last day to take DVA-C02 was 30 November 2026. The mapping to the current exam is in the [roadmap](AWS_LEARNING_ROADMAP.md#mapping-to-the-exam).

Preparation for Microsoft AI-103 is only touched indirectly: chunking and provenance are the first half of a retrieval pipeline.
