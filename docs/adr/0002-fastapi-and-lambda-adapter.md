# 2. FastAPI for the HTTP API

**Status:** accepted, December 2026. Cold start time still has to be measured on AWS.

## Context

The API is small, but needs validation, OpenAPI output and good local development. It must later run behind API Gateway.

## Decision

Use FastAPI, created by a factory (`create_app`) that receives its dependencies. For Lambda, use **Mangum**, a small library that translates API Gateway events to ASGI. The entry point `aws/api.py` is one line. Mangum is an optional dependency (`aws` extra), so the local image does not contain it.

## Alternatives

- **Powertools for AWS Lambda event handler.** Smaller and quicker to start, but it ties routing to Lambda and makes running locally less natural. This is the fallback if cold starts are a problem.
- **AWS Lambda Web Adapter.** Runs any web server, but adds a second process to the function.

## Consequences

- The same application runs locally, in tests and on Lambda. Both entry points were run once in the AWS Lambda Python 3.14 image, locally.
- FastAPI adds import time to cold starts. This has not been measured on AWS. If it is too slow, only `aws/api.py` and the routing change.
- The worker does not import FastAPI, so its package can stay smaller.
