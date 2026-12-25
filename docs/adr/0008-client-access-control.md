# 8. API keys with scopes, and limits per client

**Status:** accepted for service-to-service use, December 2026

## Context

The callers are a few known services, not people. They need identification, separation, rotation and a limit on how much they can use.

## Decision

- **The client is the tenant.** Its identifier is part of every database key. KnowledgeFlow does not know the end users of a client. Deciding which student may see which document is the consumer's task.
- **Several keys per client**, each with scopes (`jobs:read`, `jobs:write`, `jobs:delete`) and an optional expiry. Rotation is: add the new key, switch the client, remove the old key.
- **Only hashes are configured.** `make api-key` creates a key and prints it once.
- **Fixed-window counters in DynamoDB**: requests per minute and new documents per day. One conditional write per request, shared by all instances, removed by TTL.

## Consequences

- Around the boundary of two windows a client can briefly reach twice its limit. That is acceptable for protecting capacity.
- Each authenticated request costs one database write.
- Requests without a valid key are not counted, because there is no client to count them for. Protection from anonymous floods belongs in front of the application, in API Gateway.
- Repeating a request with the same `Idempotency-Key` counts towards the daily quota.
- A static key is weaker than short-lived credentials. Before a production connection, evaluate IAM authorisation or JWTs in API Gateway. Only `api/security.py` would change.
