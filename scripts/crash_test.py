"""Kill workers and restart the database during processing, then check that nothing was lost.

make crash-test
"""

import random
import subprocess
import sys
import time

import httpx2

from knowledgeflow.adapters.clients import s3_client
from knowledgeflow.config import Settings
from scripts.temporary_stack import (
    PORTS,
    PROJECT,
    compose,
    stack,
    submit_all,
    synthetic_pdf,
    wait_until_finished,
)

DOCUMENTS = 60
WORKERS = 3
KILLS = 6
# Short, so that an abandoned job is taken over within seconds instead of minutes.
TIMEOUTS = {
    "KF_PARSER_TIMEOUT_SECONDS": "10",
    "KF_LEASE_SECONDS": "12",
    "KF_VISIBILITY_TIMEOUT_SECONDS": "15",
}


def stored_results() -> dict[str, int]:
    """Count the result objects of each job directly in the local bucket."""
    url = f"http://localhost:{PORTS['KF_PORT_S3']}"
    settings = Settings(dynamodb_endpoint_url=url, s3_endpoint_url=url, sqs_endpoint_url=url)
    counts: dict[str, int] = {}
    pages = s3_client(settings).get_paginator("list_objects_v2")
    for page in pages.paginate(Bucket=settings.results_bucket):
        for entry in page.get("Contents", []):
            job_id = entry["Key"].split("/")[2]
            counts[job_id] = counts.get(job_id, 0) + 1
    return counts


def kill_worker(index: int) -> None:
    command = ["docker", "kill", "--signal", "KILL", f"{PROJECT}-worker-{index}"]
    subprocess.run(command, check=True, capture_output=True)  # noqa: S603


def main() -> int:
    rng = random.Random(11)  # noqa: S311 - reproducible test data
    document = ("application/pdf", synthetic_pdf(rng, 150))
    with stack(WORKERS, **TIMEOUTS) as api:
        started = time.monotonic()
        submit_all(api, [document] * DOCUMENTS)
        for kill in range(KILLS):
            time.sleep(rng.uniform(0.5, 1.5))
            kill_worker(kill % WORKERS + 1)
            compose("start", "worker", **TIMEOUTS)
            if kill == 1:  # Early, while most of the work is still waiting.
                finished_before_restart = compose("logs", "worker").count("job_completed")
                compose("restart", "--timeout", "1", "dynamodb", **TIMEOUTS)
        jobs = wait_until_finished(api, DOCUMENTS, timeout=150)
        elapsed = time.monotonic() - started
        results = stored_results()
        logs = compose("logs", "--no-color", "--no-log-prefix", "worker")
        link = api.get(f"/v1/jobs/{next(iter(jobs))}/result").raise_for_status().json()
        schema = httpx2.get(link["download_url"]).raise_for_status().json()["schema_version"]

    completed = sum(job["status"] == "COMPLETED" for job in jobs.values())
    published = logs.count('"message": "job_completed"')
    repeated = sum(
        '"message": "job_completed"' in line and '"attempt": 1,' not in line
        for line in logs.splitlines()
    )
    print(f"{DOCUMENTS} documents, {WORKERS} workers, {KILLS} kills, 1 database restart")
    print(f"already completed when the database restarted: {finished_before_restart}")
    print(f"completed {completed}, failed {len(jobs) - completed}, in {elapsed:.0f} s")
    print(f"completed after more than one attempt: {repeated}")
    print(f"result objects per job: {sorted(set(results.values()))}, for {len(results)} jobs")
    print(f"completions published: {published}, result schema {schema}")
    lost = completed != DOCUMENTS or set(results) != set(jobs)
    return int(lost or published > DOCUMENTS or set(results.values()) != {1})


if __name__ == "__main__":
    sys.exit(main())
