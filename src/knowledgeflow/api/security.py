"""API key authentication and scope checks.

Keys are long random strings, so a fast hash is appropriate. A slow password hash only helps
with guessable secrets.
"""

import hmac
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from knowledgeflow.config import ApiKey, Scope
from knowledgeflow.domain.errors import AuthenticationError, PermissionDeniedError


@dataclass(frozen=True)
class Principal:
    client_id: str
    scopes: frozenset[Scope]

    def require(self, scope: Scope) -> None:
        if scope not in self.scopes:
            raise PermissionDeniedError(f"This API key does not have the scope {scope}.")


class ApiKeyAuthenticator:
    def __init__(self, keys: Sequence[ApiKey]) -> None:
        self._keys = tuple(keys)

    def authenticate(self, api_key: str | None, now: datetime) -> Principal:
        presented = sha256((api_key or "").encode()).hexdigest()
        matched: ApiKey | None = None
        for key in self._keys:  # No early exit, so timing does not depend on the position.
            if hmac.compare_digest(presented, key.sha256):
                matched = key
        expired = (
            matched is not None and matched.expires_at is not None and matched.expires_at <= now
        )
        if not api_key or matched is None or expired:
            # One message for every case: do not reveal that a key exists but has expired.
            raise AuthenticationError("A valid API key is required in the X-API-Key header.")
        return Principal(matched.client_id, matched.scopes)
