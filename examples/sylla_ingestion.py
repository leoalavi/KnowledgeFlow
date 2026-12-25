"""How a downstream application such as Sylla would use KnowledgeFlow.

Standalone: it uses only the public HTTP API and synthetic documents. KnowledgeFlow's part ends
where the chunks are handed over. Embeddings, retrieval and answers belong to the consumer.

    make up && make demo
    uv run python examples/sylla_ingestion.py --output chunks.jsonl my-document.pdf
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx2

API_URL = os.environ.get("KNOWLEDGEFLOW_URL", "http://localhost:8080")
API_KEY = os.environ.get("KNOWLEDGEFLOW_API_KEY", "local-dev-key-alpha")
DOCUMENTS = Path(__file__).parent / "documents"
CONTENT_TYPES = {".pdf": "application/pdf", ".txt": "text/plain"}
CHUNKING = {"max_chars": 500, "overlap_chars": 80}
TIMEOUT_SECONDS = 60
TRY_AGAIN = {429, 503}


def call(api: httpx2.Client, method: str, path: str, **options: Any) -> dict[str, Any]:
    """Send a request, and wait as long as the server asks when it is busy."""
    for _ in range(5):
        response = api.request(method, path, **options)
        if response.status_code not in TRY_AGAIN:
            break
        time.sleep(int(response.headers.get("Retry-After", "1")))
    body: dict[str, Any] = response.raise_for_status().json()
    return body


def ingest(api: httpx2.Client, path: Path) -> dict[str, Any]:
    """Submit a document, wait for it to be processed, and return the result document."""
    data = path.read_bytes()
    request = {
        "filename": path.name,
        "content_type": CONTENT_TYPES[path.suffix.lower()],
        "size_bytes": len(data),
        "chunking": CHUNKING,
    }
    # The same file with the same options gives the same key, so repeating a submission after a
    # lost answer returns the first job instead of creating a second one.
    key = sha256(json.dumps(request, sort_keys=True).encode() + data).hexdigest()
    created = call(api, "POST", "/v1/jobs", json=request, headers={"Idempotency-Key": key})
    job, upload = created["job"], created["upload"]
    if upload:  # Absent when the document was already uploaded and picked up.
        # The file goes straight to object storage, and the API key is not sent there.
        form = {"data": upload["fields"], "files": {"file": data}}
        httpx2.post(upload["url"], timeout=30, **form).raise_for_status()

    deadline = time.monotonic() + TIMEOUT_SECONDS
    delay = 0.25
    while job["status"] not in ("COMPLETED", "FAILED", "DELETED"):
        if time.monotonic() > deadline:
            raise TimeoutError(f"job {job['job_id']} is still {job['status']}")
        time.sleep(delay)
        delay = min(delay * 1.5, 5)
        job = call(api, "GET", f"/v1/jobs/{job['job_id']}")
    if job["status"] != "COMPLETED":
        raise RuntimeError(f"no result: {job['status']} {job['failure']}")

    link = call(api, "GET", f"/v1/jobs/{job['job_id']}/result")
    result: dict[str, Any] = httpx2.get(link["download_url"]).raise_for_status().json()
    if not result["schema_version"].startswith("1."):
        raise RuntimeError(f"unsupported result version {result['schema_version']}")
    return result


def records_for_rag(result: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """What a retrieval pipeline needs: text to embed, a stable key, and a citation."""
    document = result["document"]
    for chunk in result["chunks"]:
        first, last = chunk["page_start"], chunk["page_end"]
        page_range = f"{first}" if first == last else f"{first}-{last}"
        pages = f", p. {page_range}" if first else ""  # Plain text has no pages.
        yield {
            "id": chunk["chunk_id"],
            "document_id": document["document_id"],
            "text": chunk["text"],
            "sha256": chunk["sha256"],
            "citation": f"{document['filename']}{pages}",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Turn documents into chunks for a RAG pipeline.")
    parser.add_argument("documents", nargs="*", type=Path, help="default: the synthetic samples")
    parser.add_argument("--output", type=Path, help="write the records as JSON Lines")
    arguments = parser.parse_args()
    records = []
    with httpx2.Client(base_url=API_URL, headers={"X-API-Key": API_KEY}, timeout=10) as api:
        for path in arguments.documents or sorted(DOCUMENTS.iterdir()):
            chunks = list(records_for_rag(ingest(api, path)))
            records += chunks
            print(f"\n{path.name}: {len(chunks)} chunks")
            for chunk in chunks:
                preview = " ".join(chunk["text"].split())[:50]
                print(f"  {chunk['citation']:<28} {len(chunk['text']):>4} chars  {preview}...")
    if arguments.output:
        lines = (json.dumps(record, ensure_ascii=False) + "\n" for record in records)
        arguments.output.write_text("".join(lines), encoding="utf-8")
        print(f"\nwrote {len(records)} records to {arguments.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
