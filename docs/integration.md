# Integrating a consumer

[examples/sylla_ingestion.py](../examples/sylla_ingestion.py) is a complete, runnable client. This page explains the contract behind it. Nothing in the Sylla repository has been changed.

## Steps

1. `POST /v1/jobs` with the filename, content type and **exact** size in bytes. Send an `Idempotency-Key`, so a repeated request returns the same job. If `upload` is `null`, the file has already arrived.
2. Send a multipart POST to `upload.url`. Include every entry of `upload.fields`, then the file as the last field, named `file`. Do not send your API key to this address.
3. Poll `GET /v1/jobs/{id}` until the status is `COMPLETED` or `FAILED`. Start at about one second and slow down.
4. `GET /v1/jobs/{id}/result`, then download `download_url` before it expires. Do not store the link.

On `429` and `503`, wait for the number of seconds in `Retry-After` and repeat the request.

The example can also write the chunks as JSON Lines, ready for an embedding step. Each record has a stable identifier, the text and a citation such as `lecture.pdf, p. 1-2`:

```bash
uv run python examples/sylla_ingestion.py --output chunks.jsonl
```

## Using the result

The format is defined by [result.v1.schema.json](contracts/result.v1.schema.json).

| Field | Use |
| --- | --- |
| `schema_version` | Accept any `1.x`, and ignore unknown fields |
| `chunks[].text` | Text to embed |
| `chunks[].chunk_id` | Stable key for the vector store. Storing the same chunk twice then has no effect. |
| `chunks[].page_start`, `page_end` | Page citations. `null` for plain text. |
| `chunks[].sha256` | Skip embedding text that has not changed |
| `document.document_id` | Group and delete everything that belongs to one document |

Extracted text is untrusted. A document can contain instructions aimed at a language model, so the consumer must present chunks to the model as data, not as instructions.

## Failures

`failure.retryable` says whether `POST /v1/jobs/{id}/retry` can help. If it is `false`, the document itself is the problem and the user needs to supply another file.

| Code | Meaning |
| --- | --- |
| `NO_EXTRACTABLE_TEXT` | Probably a scan. OCR is not supported. |
| `ENCRYPTED_DOCUMENT` | The PDF needs a password |
| `MALFORMED_DOCUMENT`, `EMPTY_DOCUMENT` | The file cannot be read, or is empty |
| `CONTENT_TYPE_MISMATCH`, `UNSUPPORTED_ENCODING` | Not the declared type, or not UTF-8 text |
| `SIZE_MISMATCH`, `FILE_TOO_LARGE`, `LIMIT_EXCEEDED` | A size, page, text or memory limit was broken |
| `SOURCE_NOT_FOUND` | The uploaded file no longer exists |
| `PROCESSING_TIMEOUT`, `PROCESSING_ERROR` | Possibly temporary. Retry. A job can be attempted ten times in total. |

## Before production

A real connection needs explicit approval, a dedicated client identity, and stronger service-to-service authentication than a static key.

KnowledgeFlow separates clients, not the users of a client. The consumer must store which user owns which `job_id`, and check it on every request.
