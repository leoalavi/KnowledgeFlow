"""Create an API key: python -m knowledgeflow.ops.api_keys my-client --scope jobs:read

The key is printed once, for the client. Only the configuration entry with its hash is kept.
"""

import argparse
import secrets
import sys
from datetime import timedelta
from hashlib import sha256

from knowledgeflow.config import ApiKey, Scope
from knowledgeflow.domain.models import utc_now


def create_key(client_id: str, scopes: list[Scope], days: int | None) -> tuple[str, ApiKey]:
    key = f"kf_{secrets.token_urlsafe(32)}"
    entry = ApiKey(
        client_id=client_id,
        sha256=sha256(key.encode()).hexdigest(),
        scopes=frozenset(scopes or Scope),
        expires_at=utc_now() + timedelta(days=days) if days else None,
    )
    return key, entry


def main() -> None:
    parser = argparse.ArgumentParser(description="Create an API key.")
    parser.add_argument("client_id")
    parser.add_argument("--scope", action="append", type=Scope, default=[], choices=list(Scope))
    parser.add_argument("--days", type=int, help="days until the key expires")
    arguments = parser.parse_args()
    key, entry = create_key(arguments.client_id, arguments.scope, arguments.days)
    sys.stdout.write(
        f"Key, give it to the client and do not store it:\n{key}\n\n"
        f"Entry for KF_API_KEYS:\n{entry.model_dump_json(exclude_none=True)}\n"
    )


if __name__ == "__main__":
    main()
