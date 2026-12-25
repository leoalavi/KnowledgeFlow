"""A separate copy of the local stack for measurements, on its own ports and volumes.

It is removed afterwards. The normal stack and its data are never touched.
"""

import io
import os
import random
import subprocess
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).parent.parent
PROJECT = "knowledgeflow-measure"
API_KEY = "local-dev-key-alpha"
PORTS = {
    "KF_PORT_API": "18080",
    "KF_PORT_DYNAMODB": "18000",
    "KF_PORT_S3": "15566",
    "KF_PORT_SQS": "19324",
}
WORDS = ["queue", "lease", "worker", "message", "retry", "chunk", "page", "index", "storage"]


def compose(*arguments: str, **variables: str) -> str:
    command = ["docker", "compose", "--project-name", PROJECT, "--env-file", ".env.example"]
    finished = subprocess.run(  # noqa: S603
        [*command, *arguments],
        cwd=ROOT,
        env=os.environ | PORTS | {"KF_REQUESTS_PER_MINUTE": "1000000"} | variables,
        capture_output=True,
        text=True,
        check=False,
    )
    if finished.returncode != 0:
        raise RuntimeError(finished.stderr[-2000:])
    return finished.stdout


@contextmanager
def stack(workers: int, **variables: str) -> Iterator[httpx2.Client]:
    try:
        compose(
            "up", "--build", "--detach", "--wait", "--scale", f"worker={workers}", "api", "worker",
            **variables,
        )  # fmt: skip
        headers = {"X-API-Key": API_KEY}
        with httpx2.Client(
            base_url=f"http://localhost:{PORTS['KF_PORT_API']}", headers=headers, timeout=30
        ) as api:
            yield api
    finally:
        compose("down", "--volumes")


def synthetic_text(rng: random.Random, words: int) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(words))


def synthetic_pdf(rng: random.Random, pages: int) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer)
    for _ in range(pages):
        for line in range(45):
            canvas.drawString(60, 780 - 16 * line, synthetic_text(rng, 12))
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def submit(api: httpx2.Client, content_type: str, data: bytes) -> str:
    body = {"filename": "synthetic", "content_type": content_type, "size_bytes": len(data)}
    created = api.post("/v1/jobs", json=body).raise_for_status().json()
    form = created["upload"]
    httpx2.post(
        form["url"], data=form["fields"], files={"file": data}, timeout=30
    ).raise_for_status()
    job_id: str = created["job"]["job_id"]
    return job_id


def submit_all(api: httpx2.Client, documents: list[tuple[str, bytes]]) -> list[str]:
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(lambda document: submit(api, *document), documents))


def all_jobs(api: httpx2.Client) -> dict[str, dict[str, Any]]:
    jobs: dict[str, dict[str, Any]] = {}
    cursor = None
    while True:
        params = {"limit": "100"} | ({"cursor": cursor} if cursor else {})
        page = api.get("/v1/jobs", params=params).raise_for_status().json()
        jobs |= {job["job_id"]: job for job in page["items"]}
        cursor = page["next_cursor"]
        if cursor is None:
            return jobs


def wait_until_finished(api: httpx2.Client, count: int, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            jobs = all_jobs(api)
        except httpx2.HTTPStatusError as exc:
            if exc.response.status_code != 503:  # noqa: PLR2004 - an outage, see crash_test.py
                raise
            time.sleep(1)
            continue
        if sum(job["status"] in ("COMPLETED", "FAILED") for job in jobs.values()) >= count:
            return jobs
        time.sleep(0.5)
    raise TimeoutError(f"unfinished after {timeout} s")
