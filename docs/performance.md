# Measured results

These numbers describe one laptop with local emulators on 25 December 2026. **They are not AWS measurements** and do not predict AWS latency, throughput or cost.

Environment: macOS 27.3.1 on Apple silicon, OrbStack, Python 3.14 containers. Client, services and workers shared one machine.

## Load

`make load-test`: 90 synthetic documents, submitted by 8 parallel clients. A third each of text (6 KB), 10-page PDF (15 KB) and 60-page PDF (85 KB).

| | 1 worker | 4 workers |
| --- | --- | --- |
| Failed documents | 0 | 0 |
| Time until all were finished | 19.8 s | 7.7 s |
| Throughput | 273 documents per minute | 704 documents per minute |
| Processing time, p50 / p95 | 230 / 344 ms | 277 / 404 ms |
| Queue wait, p50 / p95 | 8.8 / 15.0 s | 1.8 / 3.3 s |
| Creation to completion, p50 / p95 | 9.4 / 16.9 s | 2.7 / 5.6 s |
| API request, p50 / p95 | 94 / 136 ms | 137 / 188 ms |

One run for each column. What it shows:

- In this burst, waiting in the queue takes far longer than processing. Adding workers helps.
- Four workers gave 2.6 times the throughput, not four times. All containers compete for the same processor, and the time includes the submission of the documents.

## Recovery

`make crash-test`: 60 PDFs of 150 pages and 3 workers. Workers are killed without warning six times, and the database is restarted while most jobs are waiting. The lease is shortened to 12 seconds.

| Result | Value |
| --- | --- |
| Completed | 60 of 60 |
| Completed after more than one attempt | 6 |
| Result objects per job | exactly 1 |
| Finished after | 30 s |

The test fails if a job is lost, published twice or leaves an extra result object. It is reproducible in its input, not in its timing: the number of repeated attempts varies.

Earlier runs of this test exposed two defects, both fixed: the API answered 500 instead of 503 while the database was restarting, and a worker that died before publishing left an unused result object.

## Not measured

Real PDFs, documents near the 25 MB limit, long-running load, cold starts, and cost per document. The last two need AWS.
