# 9. Metrics as structured log lines

**Status:** accepted, December 2026

## Context

Lambda functions need custom metrics without an agent and without slow API calls. Local development should show the same numbers.

## Decision

Log lines use the **CloudWatch Embedded Metric Format**. CloudWatch extracts metrics from them. Locally, `make metrics` summarises the same lines.

Every combination of dimension values is billed as its own metric. Only `Service` and `FailureCode` are dimensions. Job and client identifiers are ordinary log fields, and a test enforces this.

## OpenTelemetry

Not added. There is one queue between two components, and a correlation identifier already connects them. Tracing would need a collector or a layer, which has a cost and no present use. Reconsider when a request crosses more services.

## Consequences

- No extra dependency, and no network calls for metrics.
- Queue length, message age and Lambda duration come from AWS itself and are not duplicated.
- Not verified on AWS yet: whether CloudWatch accepts the lines. The format is tested against the specification's structure only.
