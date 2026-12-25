# 3. Leases, fencing and one honest state

**Status:** accepted, December 2026

## Context

SQS can deliver a message twice, and a worker can pause for longer than its visibility timeout. Two workers can then process the same job at once.

## Decision

- To claim a job, a worker writes a random lease token and an expiry time in one conditional update.
- To finish, the update requires the same token. This is the fence.
- Each attempt writes to its own result key. The job record points to the winning one.
- The first claim stores the S3 version, and later attempts reuse it.
- `QUEUED` is used only when a job is waiting *again*, after a temporary error or a retry.

## Consequences

- Work may be done twice, but only one result is ever published.
- Uploads go from S3 to SQS without passing through our code, so nothing can record the moment between upload and processing. Such a job still says `PENDING_UPLOAD`. An extra "upload finished" call would make the status prettier, but clients could forget it or send it falsely.
- Leases are not extended, so processing must finish within one lease. The parser is killed at its deadline, and the settings refuse a lease that is not longer.
- A refused "complete" update does not prove that the lease was lost. If the answer to a successful write disappears, the SDK repeats the write and the repeated one is refused. The worker therefore reads the job again before it deletes its own result.
