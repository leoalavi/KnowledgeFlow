# 7. PDF parsing in a restricted child process

**Status:** accepted, December 2026

## Context

A PDF is a program in disguise. A hostile file can make a parser loop, use gigabytes of memory or crash. Python cannot stop a thread, so a check between pages does not help when one page never ends.

## Decision

Every PDF is parsed in a new Python process ([isolation.py](../../src/knowledgeflow/processing/isolation.py)):

| Risk | Limit |
| --- | --- |
| Endless parsing | Killed at the deadline. A CPU limit also ends it if the worker itself has died. |
| Memory | `RLIMIT_AS`, 1 GiB by default |
| Huge output | `RLIMIT_FSIZE` on the file that receives the result |
| Starting programs | `RLIMIT_NPROC` is 0 |
| Theft of credentials | The environment is rebuilt from nothing. No AWS or application variables. |
| Content in logs or dumps | Error output is discarded and core dumps are off |

A timeout is retryable, because the machine may have been busy. A crash or an exhausted limit is a permanent failure. If the child cannot start at all, the fault is ours, and the message is retried.

Plain text stays in the worker. Decoding is linear in a size that was already checked.

## Consequences

- Starting a process adds a fixed cost to every PDF. The [measured times](../performance.md) include it.
- macOS does not enforce `RLIMIT_AS`. The worker runs in a Linux container, which does, and the memory test runs there and in CI.
- This limits resources and secrets. It is not a full sandbox: the child can still read files and open network connections as the same user. The container has a read-only filesystem and no capabilities. On AWS, the function's role and network settings are the next layer.
- It needs only `/tmp` and `fork`, so it works in Lambda. This was checked once in the AWS Lambda Python 3.14 image, locally.
