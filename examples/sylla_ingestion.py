"""How a downstream application such as Sylla would use KnowledgeFlow.

Standalone: it uses only the public HTTP API and synthetic documents. KnowledgeFlow's part ends
where the chunks are handed over. Embeddings, retrieval and answers belong to the consumer.

    make up && make demo
"""

import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx2

API_URL = os.environ.get("KNOWLEDGEFLOW_URL", "http://localhost:8080")
API_KEY = os.environ.get("KNOWLEDGEFLOW_API_KEY", "local-dev-key-alpha")
DOCUMENTS = Path(__file__).parent / "documents"
CONTENT_TYPES = {".pdf": "application/pdf", ".txt": "text/plain"}
TIMEOUT_SECONDS = 60


def ingest(api: httpx2.Client, path: Path) -> dict[str, Any]:
    """Submit a document, wait for it to be processed, and return the result document."""
    data = path.read_bytes()
    created = api.post(
        "/v1/jobs",
        json={
            "filename": path.name,
            "content_type": CONTENT_TYPES[path.suffix],
            "size_bytes": len(data),
            "chunking": {"max_chars": 500, "overlap_chars": 80},
        },
    )
    created.raise_for_status()
    job, upload = created.json()["job"], created.json()["upload"]

    # The file goes straight to object storage, and the API key is not sent there.
    httpx2.post(upload["url"], data=upload["fields"], files={"file": data}).raise_for_status()

    deadline = time.monotonic() + TIMEOUT_SECONDS
    while job["status"] not in ("COMPLETED", "FAILED"):
        if time.monotonic() > deadline:
            raise TimeoutError(f"job {job['job_id']} is still {job['status']}")
        time.sleep(0.25)
        job = api.get(f"/v1/jobs/{job['job_id']}").raise_for_status().json()
    if job["status"] == "FAILED":
        raise RuntimeError(f"processing failed: {job['failure']}")

    link = api.get(f"/v1/jobs/{job['job_id']}/result").raise_for_status().json()
    result: dict[str, Any] = httpx2.get(link["download_url"]).raise_for_status().json()
    return result


def hand_over_to_rag_pipeline(result: dict[str, Any]) -> None:
    """Placeholder for the consumer's own embedding and indexing step."""
    document = result["document"]
    print(f"\n{document['filename']}: {len(result['chunks'])} chunks")
    for chunk in result["chunks"]:
        pages = (
            f"p. {chunk['page_start']}-{chunk['page_end']}" if chunk["page_start"] else "no pages"
        )
        preview = " ".join(chunk["text"].split())[:60]
        print(f"  [{chunk['index']}] {pages:<9} {len(chunk['text']):>4} chars  {preview}...")


def main() -> int:
    with httpx2.Client(base_url=API_URL, headers={"X-API-Key": API_KEY}, timeout=10) as api:
        for path in sorted(DOCUMENTS.iterdir()):
            hand_over_to_rag_pipeline(ingest(api, path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
