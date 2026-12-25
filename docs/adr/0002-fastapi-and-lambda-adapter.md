# 2. FastAPI for the HTTP API

**Status:** FastAPI accepted. The Lambda adapter is a proposal, to be confirmed in Phase 3.

## Context

The API is small, but needs validation, OpenAPI output and good local development. It must later run behind API Gateway.

## Decision

Use FastAPI, created by a factory (`create_app`) that receives its dependencies. For Lambda, evaluate **Mangum** first: it is a small library that translates API Gateway events to ASGI and needs no change to the application.

## Alternatives

- **Powertools for AWS Lambda event handler.** Smaller and quicker to start, but it ties routing to Lambda and makes running locally less natural. This is the fallback if cold starts are a problem.
- **AWS Lambda Web Adapter.** Runs any web server, but adds a second process to the function.

## Consequences

- The same application runs locally, in tests and later on Lambda.
- FastAPI adds import time to cold starts. This has not been measured. Phase 3 should measure it before the adapter is accepted.
- The worker does not import FastAPI, so its package can stay smaller.
