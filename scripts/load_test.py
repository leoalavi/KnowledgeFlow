"""Measure throughput and latency of the local stack with synthetic documents.

    make load-test

The numbers describe this machine and the local emulators. They say nothing about AWS.
"""

import argparse
import platform
import random
import time

from knowledgeflow.local.report import summarise
from scripts.temporary_stack import (
    compose,
    stack,
    submit_all,
    synthetic_pdf,
    synthetic_text,
    wait_until_finished,
)


def measure(workers: int, documents: list[tuple[str, bytes]]) -> None:
    with stack(workers) as api:
        started = time.monotonic()
        submit_all(api, documents)
        submitted = time.monotonic() - started
        jobs = wait_until_finished(api, len(documents), timeout=180)
        elapsed = time.monotonic() - started
        logs = compose("logs", "--no-color", "--no-log-prefix", "api", "worker").splitlines()
    failed = sum(job["status"] == "FAILED" for job in jobs.values())
    print(f"\n== {workers} worker(s), {len(documents)} documents, {failed} failed")
    print(f"submitted in {submitted:.1f} s, finished in {elapsed:.1f} s")
    print(f"throughput {len(documents) / elapsed * 60:.0f} documents per minute")
    print("\n".join(summarise(logs)))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--documents", type=int, default=90)
    parser.add_argument("--workers", type=int, nargs="+", default=[1, 4])
    arguments = parser.parse_args()
    rng = random.Random(7)  # noqa: S311 - reproducible test data
    kinds = [
        ("text/plain", synthetic_text(rng, 1_000).encode()),
        ("application/pdf", synthetic_pdf(rng, 10)),
        ("application/pdf", synthetic_pdf(rng, 60)),
    ]
    documents = [kinds[index % len(kinds)] for index in range(arguments.documents)]
    print(f"{platform.platform()}, sizes in bytes: {[len(data) for _, data in kinds]}")
    for workers in arguments.workers:
        measure(workers, documents)


if __name__ == "__main__":
    main()
